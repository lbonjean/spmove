"""An explicit owner decision may retire a reservation after an ended review."""
from uuid import UUID
import zlib

from azure.core import MatchConditions
from azure.core.exceptions import ResourceNotFoundError

import job_control
import review_imports


def candidate(state, control):
    return (control["archived"] and control.get("archivePhase") == "review"
            and not control.get("release") and not control["stop"]
            and state.get("copyflow") in ("folders", "whole") and state.get("phase") == "indeterminate"
            and state.get("error") == "ChildImportUncertain"
            and not any(state.get(k) for k in ("statusseal", "dispatchseal", "readbackseal", "withheldseal",
                                               "sealedpackage", "parsercontinuation"))
            and all(state.get(k) in (None, "", "0") for k in ("unconfirmed", "withheldslots"))
            and review_imports.eligible(state, control))


def reservation(blobs, state, control):
    """Match the full current assignment to the ended packages. No SharePoint requests."""
    from document_import import ImportFailure
    from job_stop import current_assignment
    from library_job import LibraryJob, claim_key
    from pipeline_worker import bound
    import selection_scope

    if not candidate(state, control):
        return None
    try:
        path = claim_key(state)
        lock = blobs.get_blob_client("jobs", path).download_blob()
        if job_control._json(lock) != {"job": state["job"]} or not lock.properties.etag:
            return None
        job = LibraryJob(state, blobs, None)
        selection_scope.load(job)
        progress = job.progress()
        groups = progress["pipeline"]
        if (not progress.get("inline") or progress.get("package")
                or progress["sync"].get("withheldImports") or progress["sync"].get("withheldDispatches")
                or len(groups) != len(control["pending"])
                or {g["child"] for g in groups} != set(control["pending"])):
            return None
        imports = set()
        assigned = set(progress["outcomes"])
        for group in groups:
            key, ids = group["child"], group["ids"]
            data = review_imports.ended_package(blobs, state, key)
            if (not data or not ids or assigned.intersection(ids) or set(group) != {"child", "ids"}
                    or not data.get("submittedAt") or not data.get("polls")
                    or not bound(job, data, key) or not current_assignment(job, data, progress)):
                return None
            local = data["local"]
            work = local["package"]
            service = work["import"]
            identity = UUID(service["importid"])
            if (identity in imports or work["ids"] != ids or work.get("deferred")
                    or work.get("historyStaging") or service.get("replacement") or service.get("partial")
                    or service.get("serviceConfirmed") or service.get("parserrestore") == "pending"
                    or any(set(o) != {"child", "import"} or o["import"]["phase"] != "preparing"
                           or o["import"].get("importid") or o["import"].get("stagedid")
                           for o in local["outcomes"].values())):
                return None
            imports.add(identity)
            assigned.update(ids)
        return dict(path=path, etag=lock.properties.etag)
    except (ImportFailure, ResourceNotFoundError, job_control.Unavailable, ValueError, TypeError, KeyError,
            IndexError, AttributeError, OSError, EOFError, zlib.error):
        return None


def available(blobs, state, control):
    """The listing can omit empty fields bound into the saved selection. Use full headers."""
    if not candidate(state, control):
        return False
    from job_worker import control_properties
    container = blobs.get_container_client("spmove-job-" + state["job"])
    current = job_control.control_state(control_properties(blobs, container).metadata)
    return (current["job"] == state["job"] and job_control.load(blobs, current) == control
            and reservation(blobs, current, control) is not None)


def finish(blobs, state, event):
    """Drain only the exact original claim. An interrupted release may already have succeeded."""
    from library_job import claim_key
    claim = event["reservation"]
    if claim["path"] != claim_key(state) or event["job"] != state["job"]:
        raise job_control.Unavailable
    lock = blobs.get_blob_client("jobs", claim["path"])
    try:
        current = lock.download_blob()
        if job_control._json(current) != {"job": state["job"]}:
            return
        if current.properties.etag != claim["etag"]:
            raise job_control.Unavailable
        lock.delete_blob(etag=claim["etag"], match_condition=MatchConditions.IfNotModified)
    except ResourceNotFoundError:
        pass
