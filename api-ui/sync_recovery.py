"""Inspect a rejected path without exposing customer names or provider responses."""
from trial_import import TrialError


def retry_path(state):
    return (state.get("phase") == "failed" and state.get("kind") == "library"
            and state.get("sync") == "current" and state.get("pathcheck") == "denied"
            and state.get("rootcheck") == "ok" and state.get("pendingimport") == "no"
            and state.get("error") == "HTTP403" and not state.get("pathretry") and not state.get("cleaned"))


def due(state):
    return (state.get("kind") == "library" and state.get("phase") == "failed"
            and state.get("sync") == "current" and state.get("stage") == "sync"
            and state.get("error") == "HTTP403" and state.get("operation") == "destination-path"
            and not state.get("pathcheck") and not state.get("cleaned"))


def probe(job):
    progress = job.progress()
    batch = progress["batch"]
    folders = batch["folders"]
    done = batch.get("processed",0)
    outcomes = progress.get("outcomes",{})
    report = dict(pathcheck="review",scannedfolders=str(progress["sync"]["folders"]+done),
                  pagefolders=str(len(folders)),pagedocs=str(len(batch["documents"])),
                  warnings=str(progress["sync"]["warnings"]+len(progress["warnings"])),
                  pendingimport="yes" if progress.get("package") or outcomes else "no")
    root = job.optional_item("")
    if not root or root["id"] != progress["folders"][""]["id"]:
        return report
    report["rootcheck"]="ok"
    if done == len(folders) or outcomes or progress.get("package"):
        return report
    pending = folders[done]["path"]
    parts = pending.split("/")
    report.update(pathdepth=str(len(parts)),special="forms" if parts[0].casefold()=="forms" else
                  "underscore" if parts[0].startswith("_") else "ordinary")
    for pos in range(1,len(parts)+1):
        path = "/".join(parts[:pos])
        if path in progress["folders"]:
            continue
        try:
            job.optional_item(path)
        except TrialError as error:
            if error.code == "HTTP403":
                report.update(pathcheck="denied",denieddepth=str(pos))
                return report
            raise
        report.update(pathcheck="readable")
        return report
    return report


def differences(progress):
    """Count failed file types and known fields without exposing filenames."""
    from collections import Counter
    counts = Counter()
    types = ("docx","xlsx","pptx","ppt","xls","doc","mht","aspx","html","pdf","txt","url",
             "one","onetoc2","onepkg","msg","eml","zip","jpg","png")
    for row in progress.get("batch",{}).get("documents",[]):
        result = progress["outcomes"].get(row.get("id"),{})
        state = result.get("import",{})
        if state.get("phase") != "mismatch" and result.get("outcome") != "failed":
            continue
        extension = row["path"].split(".")[-1].lower()
        counts[extension if extension in types else "other"] += 1
        for field in state.get("fields","").split(","):
            if field in ("sha256","bytes","missingETag","invalidSize","authorId","utc","missing","unexpected","count","duplicate"):
                counts[field] += 1
        if result.get("reason") in ("HTTP409","UnstableStagingRead","HTTP403","ImportErrors"):
            counts[result["reason"]] += 1
    return ",".join(f"{k}={v}" for k,v in sorted(counts.items()))


def retry_mismatches(job, progress):
    """Retry only closed, unpublished imports, retaining the original evidence."""
    from library_document import retain
    if "package" in progress:
        raise TrialError("PendingPackage")
    changed = False
    for row in progress["batch"]["documents"]:
        identity = row["id"]
        result = progress["outcomes"].get(identity,{})
        state = result.get("import",{})
        mismatch = (state.get("phase") == "mismatch" and
                    set(state.get("fields","").split(",")) <= {"bytes","sha256"})
        unreadable = (state.get("phase") == "failed" and state.get("package")
                      and state.get("error") in ("UnstableStagingRead","HTTP409"))
        if (not (mismatch or unreadable) or result.get("publishing") or result.get("previous")
                or result.get("outcome") not in (None,"failed")
                or row.get("retried")):
            continue
        retain(job,result)
        job.report("sync/rejected/"+state["job"]+".json", result)
        row["workid"] = row.get("workid",identity)+"/parser-retry"
        row["retried"] = True
        del progress["outcomes"][identity]
        changed = True
    if changed:
        progress["sync"].pop("issue",None)
        job.checkpoint(progress)


def refresh_changed(job, progress, row):
    """Retry a live edit once before sealing a direct page. Never replay a publication."""
    from urllib.error import HTTPError
    from library_batches import refreshed_versions
    from library_document import retain

    result = progress["outcomes"].get(row["id"],{})
    if (progress["sync"]["mode"] != "current" or row.get("refreshed")
            or result.get("outcome") != "failed"
            or result.get("reason") != "SourceChangedSincePreview"
            or result.get("publishing") or result.get("previous")
            or result.get("import",{}).get("phase") not in (None,"preparing","verified","mismatch","failed")
            or row["id"] in progress.get("package",{}).get("ids",[])):
        return False
    fresh = dict(row)
    try:
        fresh["versions"] = refreshed_versions(job.source(),job.state["sourcedrive"],fresh,"current")
    except ValueError as error:
        if str(error) != "SourceChanged":
            raise
        return False
    except HTTPError as error:
        if error.code not in (403,404,409):
            raise
        error.close()
        return False
    if row["etag"] == fresh["etag"]:
        return False
    retain(job,result)
    job.report(f"sync/changed/{progress['sync']['page']}/{row['id']}.json",dict(row=row,result=result))
    row.update(fresh,refreshed=True,workid=row.get("workid",row["id"])+"/refresh")
    progress["outcomes"][row["id"]] = {"retrying":True}
    job.checkpoint(progress)
    return True


def recover_first_page_edits(job, progress):
    """Carry unresolved pre-refresh edits forward once, leaving the sealed page intact."""
    cursor = progress["sync"]
    if (cursor["mode"] != "current" or not cursor["page"] or cursor.get("editschecked")
            or "SourceChangedSincePreview" not in cursor.get("issue","") or not cursor["failed"]
            or progress.get("package") or "batch" not in progress):
        return
    page = job.saved("sync/results/0.json")
    rows = progress["batch"]["documents"]
    present = {row["id"] for row in rows}
    for old in page["documents"]:
        key = old["id"]
        result = page["outcomes"][key]
        if (key in present or key in progress["outcomes"] or old.get("refreshed")
                or result.get("reason") != "SourceChangedSincePreview" or result.get("outcome") != "failed"
                or result.get("publishing") or result.get("previous")
                or result.get("import",{}).get("phase") not in (None,"preparing","verified","mismatch","failed")):
            continue
        if not cursor["failed"]:
            raise TrialError("InvalidFailureCount")
        rows.insert(0,dict(old,priorpage=0))
        progress["outcomes"][key] = result
        cursor["failed"] -= 1
        present.add(key)
    cursor["editschecked"] = True
    job.checkpoint(progress)


def refresh_deferred(job,progress):
    """Refresh changed rows before the serial tail, only after pre-dispatch isolation."""
    from urllib.error import HTTPError
    from source_inventory import GRAPH,segment

    if (job.state.get("sync")!="current" or progress["sync"]["mode"]!="current"
            or job.state.get("limited") or "package" in progress):
        return
    active={key for group in progress.get("pipeline",[]) for key in group["ids"]}
    batch=progress["batch"]
    drive=job.state["sourcedrive"]
    checked=0
    for row in batch["documents"]:
        key=row["id"]
        if (not row.get("serial") or not row.get("workid","").endswith("/individual")
                or row.get("refreshed") or row.get("deferredchecked") or row.get("omission")
                or key in active or key in batch.get("removed",[]) or progress["outcomes"].get(key)!={}
                or len(row["versions"])!=1 or not row.get("etag")):
            continue
        if checked>=8:
            break
        checked+=1
        path="/".join(segment(part) for part in row["path"].split("/"))
        url=GRAPH+"/drives/"+segment(drive)+"/root:/"+path
        try:
            item=job.source().metadata(url+"?$select=id,name,eTag,file,remoteItem,size,parentReference")
        except HTTPError as error:
            if error.code not in (403,404,409):
                raise
            error.close()
            item={}
        row["deferredchecked"]=True
        parent=item.get("parentReference") or {}
        if (item.get("id")!=key or item.get("name")!=row["path"].rsplit("/",1)[-1]
                or parent.get("driveId")!=drive or not parent.get("id")
                or (row.get("deltaparent") and parent["id"]!=row["deltaparent"])
                or not isinstance(item.get("file"),dict) or item.get("remoteItem") is not None
                or type(item.get("size")) is not int or item["size"]<0
                or not item.get("eTag") or item["eTag"]==row["etag"]):
            continue
        # The old assignment remains immutable. Any second edit gets the normal
        # changed-file outcome. Re-enter planning with its target absence check.
        row.update(refreshed=True,priorETag=row["etag"],etag=item["eTag"],deltaparent=parent["id"],
                   workid=row["workid"]+"/refresh",versions=[{"bytes":item["size"]}])
        del row["serial"]
        del progress["outcomes"][key]
        progress.pop("refillblocked",None)
    if checked:
        job.checkpoint(progress)
