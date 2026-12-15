"""Recheck closed, unpublished current-version imports without dispatching a second copy."""
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid5

from azure.core.exceptions import ResourceNotFoundError
from source_inventory import GRAPH, segment
import staging_names
from document_import import DocumentImport, ImportFailure


def eligible(row, result):
    if (result.get("previous") or result.get("stagecheck")
            or row["path"].casefold().endswith((".one",".onetoc2",".onetemp"))):
        return False
    state = result.get("import",{})
    return (state.get("package") and
            ((result.get("outcome") == "conflicted" and result.get("reason") == "DestinationChangedBeforePublish"
              and state.get("phase") == "verified") or
             (result.get("outcome") == "failed" and state.get("phase") == "failed" and
              ((result.get("reason") == "UnstableStagingRead" and state.get("error") == "UnstableStagingRead")
               # ImportErrors is recorded only after JobEnd with TotalErrors.
               # A package failure does not identify which members are absent.
               or (result.get("reason") == "ImportErrors" and not result.get("publishing")
                   and not state.get("error") and not state.get("destinationetag"))))))


def inspect(job, row, result, *, missing_only=False):
    state = result["import"]
    if not missing_only and (state.get("trustImport") or vars(job).get("transfer_limits",{}).get("trustImport")):
        return "review"
    identity = str(uuid5(UUID(job.job),row["workid"]))
    if (state.get("job") != identity or result.get("child") != identity or state.get("parent") != job.job
            or state.get("sourceitem") != row["id"] or state.get("sourceetag") != row["etag"]
            or state.get("versionmode") != "current" or len(row["versions"]) != 1
            or any(not state.get(k) or state[k] != job.state.get(k) for k in
                   ("sourcedrive","sourcesite","destdrive","destsite","site","submitter"))):
        return "identity"
    if job.optional_item(row["path"]) is not None:
        return "occupied"
    path = "/".join(segment(part) for part in row["path"].split("/"))
    live = job.source().metadata(GRAPH+"/drives/"+segment(state["sourcedrive"])+"/root:/"+path+
                                 "?$select=id,eTag,file,remoteItem")
    if (live.get("id") != row["id"] or live.get("eTag") != row["etag"]
            or "file" not in live or live.get("remoteItem") is not None):
        return "changed"
    child = DocumentImport(state,job.blobs,job.credential)
    intent = child.saved("intent.json")
    source = child.saved("inventory.json")
    name = row["path"].rsplit("/",1)[-1]
    expected = str(uuid5(UUID(identity),name))
    if intent["name"]!=name:
        if not staging_names.eligible(name) or intent["name"]!=staging_names.alias(identity,name):
            return "identity"
        name=intent["name"]
    if (intent["target"]["fileId"] != expected
            or intent["driveId"] != state["destdrive"] or intent["siteId"] != state["destsite"]
            or source["itemId"] != row["id"] or source["driveId"] != state["sourcedrive"]
            or source["siteId"] != state["sourcesite"] or len(source["revisions"]) != 1
            or source["revisions"][0]["bytes"] != row["versions"][0]["bytes"]):
        return "identity"
    url = (GRAPH+"/drives/"+segment(state["destdrive"])+"/items/"+segment(intent["folderId"])+
           ":/"+segment(name)+"?$select=id,eTag,sharepointIds,parentReference")
    if missing_only:
        for missing_url in (url,job.site+"/_api/web/GetFileById('"+expected+"')?$select=UniqueId"):
            try:
                job.request("missing-import",missing_url)
            except ImportFailure as error:
                if error.code!="HTTP404":
                    raise
            else:
                return "present"
        return "missing" if job.optional_item(row["path"]) is None else "occupied"
    item = job.request("recheck-stage",url)
    if (not item.get("id") or item.get("sharepointIds",{}).get("listItemUniqueId") != expected or not item.get("eTag")
            or item.get("parentReference",{}).get("id") != intent["folderId"]):
        return "identity"
    if not job.revalidate(child,item):
        return "different"
    after = job.request("recheck-stage",url)
    if (after.get("id") != item["id"] or after.get("eTag") != item["eTag"]
            or after.get("sharepointIds",{}).get("listItemUniqueId") != expected
            or after.get("parentReference",{}).get("id") != intent["folderId"]):
        return "unstable"
    if job.optional_item(row["path"]) is not None:
        return "occupied"
    state.update(phase="verified",destinationetag=item["eTag"],lastInPackage=True)
    state.pop("error",None)
    return "verified"


def revisit(job, progress, page=None):
    """Reuse the original child and only the existing guarded publication path."""
    cursor = progress["sync"]
    if cursor["mode"] != "current" or "package" in progress:
        return False
    rows = progress["batch"]["documents"]
    outcomes = progress["outcomes"]
    present = {row["id"] for row in rows}
    prior = page is not None
    if prior:
        saved = job.saved(f"sync/results/{page}.json")
        docs,results = saved["documents"],saved["outcomes"]
    else:
        docs,results = rows,outcomes
    changed = False
    for row in docs:
        key = row["id"]
        result = results.get(key,{})
        if (prior and (key in present or key in outcomes or key in progress["batch"].get("removed",[]))) or not eligible(row,result):
            continue
        try:
            check = inspect(job,row,result)
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            check = "unavailable"
        except ImportFailure as error:
            if error.code in ("HTTP429","HTTP503"):
                raise
            check = "unavailable"
        except (ValueError,KeyError,URLError,TimeoutError,ResourceNotFoundError):
            check = "unavailable"
        result["stagecheck"] = check
        counts = cursor.setdefault("stagechecks",{})
        counts[check] = counts.get(check,0)+1
        if check != "verified":
            continue
        old = result.pop("outcome")
        result["priorreason"] = result.pop("reason")
        result["retrying"] = old
        # The conflict may stem from a changed staging ETag. Reuse an existing
        # publication intent only after both absence and content are rechecked.
        if prior:
            if cursor[old] <= 0:
                raise ImportFailure("InvalidFailureCount")
            cursor[old] -= 1
            rows.insert(0,dict(row,priorpage=page))
            outcomes[key] = result
            present.add(key)
        changed = True
    return changed


def backfill(job,progress):
    """Inspect only previously sealed pages, once, before normal page processing."""
    cursor = progress["sync"]
    if cursor["mode"] != "current" or "package" in progress:
        return
    if "sealedbefore" not in cursor:
        cursor["sealedbefore"] = cursor["page"] if cursor["failed"] or cursor["conflicted"] else 0
    start = cursor.get("inspected",0)
    end = min(start+8,cursor["sealedbefore"])
    for index in range(start,end):
        revisit(job,progress,index)
        cursor["inspected"] = index+1
    if end > start:
        job.checkpoint(progress)


def recover_idle(job,progress):
    """Use one spare verifier for a merged, unpublished failed member.

    Leave a failed early probe eligible for the normal end-of-batch check.
    A successful probe resumes the original guarded publication, never submit.
    """
    if (job.state.get("sync")!="current" or progress["sync"]["mode"]!="current"
            or "package" in progress or not progress.get("inline")):
        return
    outcomes=progress["outcomes"]
    candidates={key for key,result in outcomes.items() if result.get("reason") in ("UnstableStagingRead","ImportErrors")
                and not result.get("earlycheck") and not result.get("publishing")}
    if not candidates:
        return
    active={key for group in progress["pipeline"] for key in group["ids"]}
    rows=progress["batch"]["documents"]
    paths={row["path"].casefold() for row in rows if row["id"] in active}
    priority={k for k in candidates if outcomes[k].get("import",{}).get("sampled")}
    if priority:
        rows=sorted(rows,key=lambda row: row["id"] not in priority)
    for row in rows:
        key=row["id"]
        if key not in candidates or key in active or row["path"].casefold() in paths:
            continue
        result=outcomes[key]
        parent=progress["folders"].get(row["path"].rpartition("/")[0],{})
        if not parent.get("id") or parent.get("blocked") or not eligible(row,result):
            continue
        # The single-row view shares the parent's actual outcome and counters.
        view=dict(progress,batch=dict(documents=[row]))
        if not revisit(job,view):
            result["earlycheck"]=result.pop("stagecheck","unavailable")
            job.checkpoint(progress)
            return
        result["earlycheck"]="verified"
        if result["priorreason"]=="ImportErrors":
            # Only the last recovered sibling needs to inspect the shared folder.
            state=result["import"]
            state["lastInPackage"]=not any(
                peer.get("reason")=="ImportErrors" and not peer.get("earlycheck")
                and peer.get("import",{}).get("package")==state["package"]
                for peer in outcomes.values())
        job.checkpoint(progress)
        job.process_document(row,progress)
        job.checkpoint(progress)
        return key
