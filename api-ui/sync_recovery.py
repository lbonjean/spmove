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
            if field in ("sha256","bytes","authorId","utc","missing","unexpected","count","duplicate"):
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
