"""Bounded read-only source diagnostics. Closed failures use metadata only."""
from hashlib import sha256
from http.client import HTTPException
import re
from time import monotonic
from urllib.error import HTTPError, URLError

from source_inventory import GRAPH, segment, validate_drive


LENGTH_EXTENSIONS=frozenset(("docx","dotx","xlsx","xlsm","msg"))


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
                or len(row["versions"])!=1):
            continue
        extension=row["path"].casefold().rpartition(".")[-1]
        if "sourceAudit" in result:
            # A previous delivery may have proved size drift before the
            # extension became eligible. Never reopen that failed member.
            if (result["sourceAudit"]=="changed-size" and extension in LENGTH_EXTENSIONS
                    and progress["sync"].get("sizechecks",{}).get(extension)!="changed"):
                progress["sync"].setdefault("sizechecks",{})[extension]="changed"
                job.checkpoint(progress)
                return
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
        if evidence=="changed-size" and extension in LENGTH_EXTENSIONS:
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


def matches_path(item,row,drive):
    parent=item.get("parentReference") or {}
    return (item.get("id")==row["id"] and item.get("name")==row["path"].rsplit("/",1)[-1]
            and parent.get("driveId")==drive and parent.get("id")==row["deltaparent"]
            and isinstance(item.get("file"),dict)
            and not any(field in item for field in ("remoteItem","folder","package","deleted"))
            and type(item.get("size")) is int and item["size"]>=0 and bool(item.get("eTag")))


def transfer_length(reader,drive,key):
    """Read at most the first byte. A range response must identify the complete length."""
    url=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(key)+"/content"
    with reader.open(url,length_probe=True) as response:
        if response.headers.get("Content-Encoding","identity").lower()!="identity":
            return
        if response.status==206:
            match=re.fullmatch(r"bytes 0-0/([1-9][0-9]{0,14})",response.headers.get("Content-Range",""))
            if match and len(response.read(1))==1:
                return int(match.group(1))
        elif response.status==200 and "Content-Range" not in response.headers:
            length=response.headers.get("Content-Length","")
            if re.fullmatch(r"[1-9][0-9]{0,14}",length) and len(response.read(1))==1:
                return int(length)


def check_transfer(reader,drive,row,url):
    """A size discrepancy before assignment needs an independent path observation."""
    try:
        # If the first response itself reached the quota guard, retain only
        # the length. The next coordinator still needs a fresh path read.
        size=row.get("pendingLength") or transfer_length(reader,drive,row["id"])
        if not size:
            return "unknown"
        if size==row["versions"][0]["bytes"]:
            return "same"
        if getattr(getattr(reader,"pressure",None),"low",False):
            row["pendingLength"]=size
            return "deferred"
        current=reader.metadata(url)
    except HTTPError as error:
        if error.code in (429,503):
            raise
        error.close()
        return "unavailable"
    except (HTTPException,ValueError,TypeError,KeyError,AttributeError,OSError):
        return "unavailable"
    if (not matches_path(current,row,drive) or current["eTag"]==row["etag"]
            or current["size"]!=size):
        return "unconfirmed"
    row.update(sizeObservation="refreshed",priorETag=row["etag"],etag=current["eTag"],
               versions=[{"bytes":size}])
    return "refreshed"


def measure_candidate(reader,job,row,url,counts):
    validate_drive(reader,job.state["sourcesite"],job.state["sourcedrive"])
    pending=bool(row.get("pendingLength"))
    result=check_transfer(reader,job.state["sourcedrive"],row,url)
    if result!="deferred":
        row.pop("pendingLength",None)
    if pending:
        counts["deferred"]=max(0,counts.get("deferred",0)-1)
    else:
        counts["checked"]=counts.get("checked",0)+1
    counts[result]=counts.get(result,0)+1
    row.update(sizeChecked=True,lengthObservation=result)
    return result


def carried_pages(progress,rows,affected):
    """Recognize original delta IDs still in the open batch after early reports."""
    batch=progress.get("batch",{})
    page=progress["sync"]["page"]
    first=batch.get("firstPage",page-batch.get("seals",0))
    if not 0<=first<page:
        return {}
    candidates={}
    for row in rows:
        if ("preflightPage" in row or "priorpage" in row
                or row["path"].casefold().rsplit(".",1)[-1] not in affected):
            continue
        prefix,_,key=row.get("workid","").partition("/")
        if (key==row["id"] and re.fullmatch(r"0|[1-9][0-9]{0,9}",prefix)
                and first<=int(prefix)<page):
            candidates[key]=(row,int(prefix))
    if not candidates:
        return {}
    # Exclude stale copies and ambiguous membership even for a valid work ID.
    found={}
    for member in batch.get("documents",[]):
        key=member["id"]
        if key in candidates:
            row,origin=candidates.pop(key)
            if member is row:
                found[key]=origin
        elif key in found:
            del found[key]
    return found


def refresh_candidates(job,progress,rows):
    """Recheck a bounded set of unassigned delta rows with observed size drift."""
    cursor=progress["sync"]
    affected={ext for ext,status in cursor.get("sizechecks",{}).items() if status=="changed"}
    if (not affected or job.state.get("sync")!="current" or cursor.get("mode")!="current"
            or "package" in progress):
        return set()
    active={key for group in progress.get("pipeline",[]) for key in group["ids"]}
    carried=carried_pages(progress,rows,affected)
    drive=job.state["sourcedrive"]
    prior=cursor.get("lengthChecks",{})
    # Keep a bounded pilot. Continue only on demonstrated benefit for this
    # pass, and stop spending extra reads when the observed yield falls.
    proven=prior.get("refreshed",0)>0 and prior.get("checked",0)<64*prior["refreshed"]
    deadline=monotonic()+3
    checked=0
    probes=0
    waiting=set()
    paused=bool(job.state.get("limited"))
    for row in rows:
        key=row["id"]
        origin=row.get("preflightPage",carried.get(key,cursor["page"]))
        pending=row.get("lengthObservation")=="deferred" and bool(row.get("pendingLength"))
        if (key in active or key in progress["outcomes"] or key in cursor.get("closedIds",{})
                or "priorpage" in row or not row.get("deltaparent")
                or not row.get("etag") or row.get("serial") or row.get("omission")
                or (row.get("lengthObservation") and not pending) or len(row["versions"])!=1
                or row.get("workid")!=str(origin)+"/"+key
                or row["path"].casefold().rsplit(".",1)[-1] not in affected):
            continue
        eligible=(0<row["versions"][0]["bytes"]<=4*1024*1024
                  and row["path"].casefold().rpartition(".")[-1] in LENGTH_EXTENSIONS
                  and vars(job).get("transfer_limits",{}).get("trustImport") is True)
        if row.get("sizeChecked") and not pending and not (proven and eligible and row.get("sizeObservation")=="same"):
            continue
        if (paused or checked>=(16 if proven else 8) or monotonic()>=deadline
                or vars(job).get("download_paused")):
            if (proven and eligible) or pending:
                waiting.add(key)
            continue
        checked+=1
        path="/".join(segment(part) for part in row["path"].split("/"))
        url=GRAPH+"/drives/"+segment(drive)+"/root:/"+path+"?$select=id,name,eTag,file,remoteItem,size,parentReference"
        try:
            reader=job.source()
            if (proven and eligible) or pending:
                # The drive-bound delta already supplied the original identity.
                # Only a different transferred length needs another path read.
                if getattr(getattr(reader,"pressure",None),"low",False):
                    paused=True
                    waiting.add(key)
                    continue
                if measure_candidate(reader,job,row,url,cursor["lengthChecks"])=="deferred":
                    waiting.add(key)
                continue
            item=reader.metadata(url)
        except HTTPError as error:
            if error.code not in (400,403,404,409,414):
                raise
            error.close()
            continue
        row["sizeChecked"]=True
        if not matches_path(item,row,drive):
            row["sizeObservation"]="unconfirmed"
            continue
        if item["eTag"]==row["etag"]:
            row["sizeObservation"]="same" if item["size"]==row["versions"][0]["bytes"] else "inconsistent"
            # The observation reads one byte even when the file is larger
            # than the in-memory download buffer. Keep an independent ceiling.
            if (row["sizeObservation"]=="same" and probes<4 and eligible
                    and not vars(job).get("download_paused")
                    and not getattr(getattr(reader,"pressure",None),"low",False)):
                counts=cursor.setdefault("lengthChecks",{})
                if counts.get("checked",0)<32:
                    probes+=1
                    if measure_candidate(reader,job,row,url,counts)=="deferred":
                        waiting.add(key)
            continue
        # No work identity has been dispatched. Plan with the current size,
        # keeping the usual post-download, dispatch and publication checks.
        row.update(sizeObservation="refreshed",priorETag=row["etag"],etag=item["eTag"],versions=[{"bytes":item["size"]}])
    for row in rows:
        if row["id"] in waiting:
            # A rolling window can seal other work before this check runs.
            # Preserve the assignment identity without rebasing any work ID.
            row.setdefault("preflightPage",carried.get(row["id"],cursor["page"]))
        else:
            row.pop("preflightPage",None)
    return waiting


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
