"""Run one private import under the library lease without a globally listed job per file."""
import time
from uuid import UUID

from azure.core.exceptions import ResourceModifiedError
from document_import import DocumentImport, ImportFailure
from copy_timing import timed
import job_gate
import selection_scope
import destination_location


def import_context(state):
    """Keep live coordinator statistics and errors out of new direct imports."""
    if not state.get("sync"):
        return state
    fields = ("site", "sourcetenant", "desttenant", "sourceclient", "destclient",
              "sourcesite", "destsite", "sourcedrive", "destdrive", "submitter", "upn",
              "authormapjob", "sync", "versionmode", "parallel", "destfolder", "destpath",
              "scopeformat","scopekey","scopedigest","filelog","copyflow")
    return {key:state[key] for key in fields if key in state}


def advance(job, progress, outcome, initial, factory=None):
    from job_worker import cleanup
    state = outcome.setdefault("import", initial)
    destination_location.check_import(job.state, state)
    outcome["child"] = state["job"]

    def save(phase, **fields):
        state.update(fields, phase=phase)
        job.checkpoint(progress)

    def importer():
        if factory:
            return factory(state)
        child = DocumentImport(state, job.blobs, job.credential)
        child.guard = getattr(job, "guard", None)
        child.timing = progress.get("sync",{}).get("solo")
        return child

    phase = state["phase"]
    if phase in ("requested", "preparing"):
        job_gate.check(job, force=True)
        if gate := job_gate.of(job):
            gate.abandon_unsent(state)
        if selection_scope.selected(job.state):
            states = [progress["outcomes"][key]["import"] for key in outcome["ids"]] if factory else [state]
            selection_scope.current_members(job,states)
            if factory and (state["job"]!=outcome["child"] or any(
                    state.get(k)!=initial.get(k) for k in (*selection_scope.MARKERS,"scopeitem","parent","versionmode"))):
                raise ImportFailure("InvalidSelection")
        save("preparing")
        try:
            importer().submit(save)
        except ResourceModifiedError:
            raise
        except Exception:
            if state["phase"] not in ("dispatching", "submitted"):
                raise
            # A POST may have succeeded. Resume only from its durable intent.
            return state
    elif phase == "dispatching":
        try:
            importer().read_back(save, recovering=True)
        except ImportFailure as error:
            if error.code in ("HTTP429", "HTTP503"):
                raise
            checks = state.get("checks", 0) + 1
            save("indeterminate" if checks >= 10 else "dispatching", checks=checks, error=error.code)
    if state["phase"] == "submitted":
        # Legacy imports and guarded replacements remain under the parent.
        # Its existing timer handles the next poll without holding the lease.
        asynchronous = getattr(job,"pipeline_enabled",False) is True
        if asynchronous and phase!="submitted":
            return state
        for pause in ((0,) if asynchronous else (0, 4, 8, 12)):
            if pause:
                delay = pause
                if factory and progress.get("sync",{}).get("mode") == "current":
                    from next_reads import read_ahead
                    started = time.monotonic()
                    read_ahead(job,progress,pause)
                    delay = max(0,pause-(time.monotonic()-started))
                if delay:
                    with timed(progress.get("sync",{}).get("timing" if factory else "solo"),"wait"):
                        time.sleep(delay)
            try:
                importer().verify(save)
            except ImportFailure as error:
                if (gate := job_gate.of(job)) and gate.settling:
                    raise
                if error.code in ("HTTP429", "HTTP503"):
                    raise
                checks = state.get("checks", 0) + 1
                save("indeterminate" if checks >= 10 else "submitted", checks=checks, error=error.code)
                break
            if state["phase"] != "submitted":
                break
    if state["phase"] in ("verified", "mismatch", "failed"):
        job_gate.release(job, state["job"])
    if state["phase"] == "verified" and not state.get("cleaned"):
        cleanup(job.blobs, state["job"])
        save("verified", cleaned="yes")
    return state


def retain(job, outcome):
    state = outcome.get("import")
    if state and not state.get("cleaned"):
        job.report("retained/" + str(UUID(state["job"])), {"child": state["job"]})


def cleanup_retained(job, progress):
    from job_worker import cleanup
    if job.state.get("phase") == "stopped" and progress.get("pipeline"):
        from job_stop import retained_packages
        for outcome in retained_packages(job, progress):
            retain(job, outcome)
    if progress.get("package"):
        retain(job, progress["package"])
    for outcome in progress.get("outcomes", {}).values():
        retain(job, outcome)
    for outcome in progress.get("previous", {}).values():
        retain(job, outcome)
    prefix = job.job + "/retained/"
    for blob in job.blobs.get_container_client("jobs").list_blobs(name_starts_with=prefix):
        cleanup(job.blobs, str(UUID(blob.name[len(prefix):])))
