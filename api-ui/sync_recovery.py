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
