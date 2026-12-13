"""Bounded read-only source diagnostics. Closed failures use metadata only."""
from hashlib import sha256
from urllib.error import HTTPError, URLError

from source_inventory import GRAPH, segment, validate_drive


def size_evidence(reader,drive,row):
    item=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(row["id"])
    url=item+"?$select=id,eTag,file,remoteItem,name,parentReference,size"
    current=reader.metadata(url)
    parent=current.get("parentReference") or {}
    if (current.get("id")!=row["id"] or not current.get("eTag")
            or "remoteItem" in current or not isinstance(current.get("file"),dict)
            or parent.get("driveId")!=drive or type(current.get("size")) is not int):
        return "unconfirmed"
    if (current.get("name")!=row["path"].rsplit("/",1)[-1]
            or (row.get("deltaparent") and parent.get("id")!=row["deltaparent"])):
        return "location-changed"
    version=next(iter(reader.collection(item+"/versions")),None)
    if not version or not version.get("id") or type(version.get("size")) is not int:
        return "no-version"
    if current["size"]!=version["size"]:
        return "item-version-size"
    different=current["size"]!=row["versions"][0]["bytes"]
    if current["eTag"]!=row["etag"]:
        return "changed-size" if different else "changed-tag"
    return "scan-size" if different else "metadata-consistent"


def inspect_closed(job,progress):
    if job.state.get("sync")!="current":
        return
    for row in progress["batch"]["documents"]:
        result=progress["outcomes"].get(row["id"],{})
        if (result.get("outcome")!="failed" or result.get("reason")!="IncompleteRevision"
                or "sourceAudit" in result or len(row["versions"])!=1):
            continue
        try:
            reader=job.source()
            validate_drive(reader,job.state["sourcesite"],job.state["sourcedrive"])
            evidence=size_evidence(reader,job.state["sourcedrive"],row)
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            evidence="unavailable"
        except (KeyError,ValueError,TypeError,IndexError,OSError):
            evidence="unknown"
        result["sourceAudit"]=evidence
        extension=row["path"].casefold().rsplit(".",1)[-1]
        if evidence=="changed-size" and extension in ("docx","xlsx","xlsm","msg"):
            progress["sync"].setdefault("sizechecks",{})[extension]="changed"
        job.checkpoint(progress)
        return
    inspect_version_link(job,progress)


def inspect_version_link(job,progress):
    """Classify a first-page link once for a closed, unexplained download group."""
    from uuid import UUID,uuid5
    from azure.core.exceptions import AzureError
    from source_inventory import children_page
    cursor=progress["sync"]
    checked=cursor.get("versionLinkChecks",{})
    if job.state.get("sync")!="current" or len(checked)>=4:
        return
    groups={}
    for row in progress["batch"]["documents"]:
        result=progress["outcomes"].get(row["id"],{})
        state=result.get("import",{})
        group=state.get("package")
        if (result.get("outcome")!="failed" or result.get("reason")!="ValueError"
                or not group or group in checked or state.get("phase")!="preparing"
                or state.get("importid") or not row.get("workid") or len(row["versions"])!=1
                or row["versions"][0]["bytes"]<=128*1024):
            continue
        groups.setdefault(group,[]).append((row,result))
    for group,entries in groups.items():
        category="no-candidate"
        try:
            for row,result in sorted(entries,key=lambda pair:-pair[0]["versions"][0]["bytes"])[:12]:
                child=str(uuid5(UUID(job.job),row["workid"]))
                state=result["import"]
                if (state.get("parent")!=job.job or result.get("child")!=child or state.get("job")!=child
                        or state.get("sourceitem")!=row["id"] or state.get("sourcedrive")!=job.state["sourcedrive"]
                        or state.get("sourcesite")!=job.state["sourcesite"]):
                    category="unbound"
                    break
                if job.blobs.get_blob_client("jobs",child+"/inventory.json").exists():
                    continue
                source=job.source()
                drive=job.state["sourcedrive"]
                validate_drive(source,job.state["sourcesite"],drive)
                root=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(row["id"])+"/versions"
                page=source.metadata(root)
                link=page.get("@odata.nextLink")
                if not isinstance(page.get("value"),list) or not page["value"]:
                    category="empty"
                elif "@odata.nextLink" not in page:
                    category="single-page"
                elif not children_page(root,link):
                    category="invalid-link"
                else:
                    category="exact" if link.startswith(root+"?") else "literal-drive"
                break
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            category="unavailable"
        except (AzureError,KeyError,ValueError,TypeError,AttributeError,OSError):
            category="unknown"
        cursor.setdefault("versionLinkChecks",{})[group]=category
        job.checkpoint(progress)
        return


def refresh_candidates(job,progress,rows):
    """Recheck a bounded set of unassigned delta rows with observed size drift."""
    cursor=progress["sync"]
    affected={ext for ext,status in cursor.get("sizechecks",{}).items() if status=="changed"}
    if (not affected or job.state.get("sync")!="current" or cursor.get("mode")!="current"
            or vars(job).get("download_paused") or job.state.get("limited") or "package" in progress):
        return
    active={key for group in progress.get("pipeline",[]) for key in group["ids"]}
    drive=job.state["sourcedrive"]
    checked=0
    for row in rows:
        key=row["id"]
        if (key in active or key in progress["outcomes"] or not row.get("deltaparent")
                or not row.get("etag") or row.get("serial") or row.get("omission")
                or row.get("sizeChecked") or len(row["versions"])!=1
                or row.get("workid")!=str(cursor["page"])+"/"+key
                or row["path"].casefold().rsplit(".",1)[-1] not in affected):
            continue
        if checked>=8:
            break
        checked+=1
        path="/".join(segment(part) for part in row["path"].split("/"))
        url=GRAPH+"/drives/"+segment(drive)+"/root:/"+path+"?$select=id,name,eTag,file,remoteItem,size,parentReference"
        try:
            item=job.source().metadata(url)
        except HTTPError as error:
            if error.code not in (400,403,404,409,414):
                raise
            error.close()
            continue
        row["sizeChecked"]=True
        parent=item.get("parentReference") or {}
        if (item.get("id")!=key or item.get("name")!=row["path"].rsplit("/",1)[-1]
                or parent.get("driveId")!=drive or parent.get("id")!=row["deltaparent"]
                or not isinstance(item.get("file"),dict) or "remoteItem" in item
                or type(item.get("size")) is not int or item["size"]<0
                or not item.get("eTag")):
            row["sizeObservation"]="unconfirmed"
            continue
        if item["eTag"]==row["etag"]:
            row["sizeObservation"]="same" if item["size"]==row["versions"][0]["bytes"] else "inconsistent"
            continue
        # No work identity has been dispatched. Plan with the current size,
        # keeping the usual post-download, dispatch and publication checks.
        row.update(sizeObservation="refreshed",priorETag=row["etag"],etag=item["eTag"],versions=[{"bytes":item["size"]}])


def observe(reader,drive,row):
    item=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(row["id"])
    url=item+"?$select=id,eTag,file,remoteItem,size"
    before=reader.metadata(url)
    if (before.get("id")!=row["id"] or before.get("eTag")!=row["etag"]
            or before.get("remoteItem") or "file" not in before):
        return "changed"
    current=next(iter(reader.collection(item+"/versions")),None)
    if not current or not current.get("id"):
        return "no-version"
    size=before["size"]
    version=current["size"]
    if size!=row["versions"][0]["bytes"]:
        return "scan-size"
    if not (0<size<=1024*1024 and 0<version<=1024*1024):
        return "outside-budget"
    previous=None
    for _ in range(2):
        with reader.open(item+"/content") as body:
            if body.status!=200 or body.headers.get("Content-Range"):
                return "partial"
            data=body.read(1024*1024+1)
            if len(data)>1024*1024:
                return "outside-budget"
            if str(len(data))!=body.headers.get("Content-Length"):
                return "unconfirmed-length"
            digest=sha256(data).digest()
        if previous is not None and digest!=previous:
            return "unstable"
        previous=digest
    after=reader.metadata(url)
    if (after.get("id")!=row["id"] or after.get("eTag")!=row["etag"]
            or after.get("size")!=size or "file" not in after or after.get("remoteItem")):
        return "changed"
    if len(data)==size:
        return "all-match" if size==version else "item-only"
    if len(data)==version:
        return "version-only"
    return "neither-shorter" if len(data)<min(size,version) else "neither-other"


def inspect_deferred(job,progress):
    if job.state.get("sync")!="current":
        return
    results=progress["sync"].get("sizechecks",{})
    if len(results)>=4:
        return
    for row in progress["batch"]["documents"]:
        ext=row["path"].casefold().rsplit(".",1)[-1]
        if (ext not in ("docx","xlsx","xlsm","msg") or ext in results
                or not row.get("workid","").endswith("/individual")
                or not row.get("serial") or progress["outcomes"].get(row["id"])
                or len(row["versions"])!=1 or not 0<row["versions"][0]["bytes"]<=1024*1024):
            continue
        try:
            source=job.source()
            validate_drive(source,job.state["sourcesite"],job.state["sourcedrive"])
            result=observe(source,job.state["sourcedrive"],row)
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            result="unavailable"
        except (KeyError,ValueError,TypeError,IndexError,URLError,TimeoutError):
            result="unknown"
        progress["sync"].setdefault("sizechecks",{})[ext]=result
        job.checkpoint(progress)
        return
