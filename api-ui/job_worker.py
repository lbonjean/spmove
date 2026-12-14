"""Private per-job control records, with a renewable Azure lease for worker delivery."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import urllib.error
from threading import Event, Thread
from uuid import UUID

from azure.core import MatchConditions
from azure.core.exceptions import HttpResponseError, ResourceModifiedError, ResourceNotFoundError, ServiceRequestError, ServiceResponseError
from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient

from trial_import import Trial, TrialError
import selection_scope
from inventory_cancel import INVENTORY, InventoryCancelled, cancellation_check
import job_control
import job_gate


@contextmanager
def clients(*, stage=None):
    # Read private import snapshots in larger ranges. Keep the first GET,
    # upload block sizes and all other queue stages at their SDK defaults.
    reads = dict(connection_data_block_size=64*1024, max_chunk_get_size=8*1024**2) if stage == "import" else {}
    with ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"]) as credential:
        account = os.environ["AzureWebJobsStorage__accountName"]
        with BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=credential, **reads) as blobs:
            yield blobs, credential


ACTIVE = job_control.ACTIVE
TERMINAL = (*job_control.FINAL, "indeterminate", "stopped")


def recheck_inventory(state):
    """Retry the old undifferentiated metadata error once, without restarting a transfer."""
    return (state.get("kind") == "library" and state.get("phase") == "failed"
            and state.get("operation") == "source-revisions"
            and state.get("error") in ("IncompleteRevisionInventory", "RevisionAuthorUnavailable", "RevisionIdentityMismatch")
            and state.get("revisionrecheck") != "list-version" and not state.get("cleaned"))


def cleanup_due(state, now):
    if state.get("phase") not in TERMINAL or state.get("cleaned") == "yes":
        return False
    if state["phase"] == "verified" or (state["phase"] == "completed" and not int(state.get("failed", "0")) and not int(state.get("conflicted", "0"))):
        return True
    ended = state.get("ended")
    return bool(ended and now >= datetime.fromisoformat(ended) + timedelta(days=7))


def cleanup(blobs, job):
    prefix = str(UUID(job)) + "/"
    for name in ("content", "manifest"):
        container = blobs.get_container_client(name)
        for item in container.list_blobs(name_starts_with=prefix):
            try:
                container.delete_blob(item.name, delete_snapshots="include")
            except ResourceNotFoundError:
                continue


def control_properties(blobs,control):
    """Recover a legacy control whose individual response headers exceed client limits."""
    if not getattr(control,"container_name",None):
        return control.get_container_properties()
    try:
        return control.get_container_properties(retry_total=0)
    except ServiceResponseError:
        for item in blobs.list_containers(name_starts_with=control.container_name,include_metadata=True):
            if item.name==control.container_name and item.etag:
                return item
        raise


def compact_metadata(state):
    if state.get("kind")!="library" or not state.get("sync"):
        return
    from copy_timing import DELIVERY_TOTALS
    diagnostics=json.loads(state.get("diagnostics") or "{}")
    # Each metadata field costs a response header on every queue delivery.
    # Keep counters private and leave all routing, UI and ownership fields live.
    for key in (*DELIVERY_TOTALS,"timing","solo","lastretry","syncpage","issue",
                "packageissue","servicehour","importwait","importidle","flowpause","verifyprogress","selection","packagefiles","packagebytes","pressurestage","parentpressure","pipelineerrors","pipelinecheck","packagepolls","importevent","stagechecks","lastimporterror",
                "pagefolders","blockedfolders","queuedpolls","denieddepth","pathdepth","special",
                "diffcheck","members","aheadpages","aheadreason","pagedocs","queuedpackages"):
        if key in state:
            diagnostics[key]=state.pop(key)
    if diagnostics:
        state["diagnostics"]=json.dumps(diagnostics,separators=(",",":"))


def history_progress(state):
    return sum(int(state.get(key) or 0) for key in ("created","updated","skipped","scannedfolders"))


def should_dispatch(blobs, metadata: dict, *, decision=None) -> bool:
    """Keep repair and admitted imports schedulable across a restart or UI rollback."""
    import pilot_check
    import retired_stage
    import sync_recovery
    try:
        state = job_control.control_state(metadata)
        phase = state.get("phase")
        child = state.get("kind") == "library-document"
        maintenance = (state.get("parserrestore") == "pending" or sync_recovery.due(state)
                       or retired_stage.due(state) or pilot_check.due(state) or recheck_inventory(state)
                       or cleanup_due(state, datetime.now(timezone.utc)))
        if not maintenance and phase not in ACTIVE:
            if child or (decision is not None and decision.get("status") not in ("stopping", "completing")):
                return False
            if phase not in (*TERMINAL, "preview", "review", "cancelled"):
                return False
        gate = job_gate.Gate(blobs, state)
        status = gate.value["status"]
        if status == "open" and selection_scope.paused(blobs, state):
            return False
        if child:
            if status == "stopping":
                from job_stop import submitted_child
                return submitted_child(blobs, state, gate.state)
            return (phase in ACTIVE and status == "open" and gate.state["phase"] in ("requested", "preparing")
                    or maintenance and phase in TERMINAL and status != "review")
        if status in ("stopping", "completing"):
            return True
        if gate.value["stop"]:
            return status == "stopped" and cleanup_due(state, datetime.now(timezone.utc))
        if status == "review":
            return bool(not gate.value["pending"] and (
                state.get("parserrestore") == "pending" or sync_recovery.due(state) or pilot_check.due(state)))
        if phase in ACTIVE:
            return status == "open"
        return bool(maintenance and not gate.value["pending"])
    except (job_control.Unavailable, KeyError, ValueError, TypeError):
        logging.warning("A job is blocked until its parent decision is verified.")
        return False


def run_job(job_id):
    with clients() as (blobs, credential):
        control = blobs.get_container_client("spmove-job-" + str(UUID(job_id)))
        try:
            lease = control.acquire_lease(lease_duration=60)
        except HttpResponseError as error:
            if error.error_code == "LeaseAlreadyPresent":
                return
            raise
        done, lost = Event(), Event()

        def renew():
            while not done.wait(20):
                try:
                    lease.renew()
                except HttpResponseError:
                    lost.set()
                    return

        thread = Thread(target=renew, daemon=True)
        thread.start()
        try:
            props = control_properties(blobs,control)
            state = job_control.control_state(props.metadata)
            if state.get("job") != str(UUID(job_id)):
                raise job_control.Unavailable
            gate = job_gate.Gate(blobs, state)
            child = gate.kind == "child"
            status = gate.value["status"]
            if status == "open" and selection_scope.paused(blobs, state):
                return
            if child and state["phase"] in ACTIVE:
                if status == "stopping":
                    from job_stop import submitted_child
                    if not submitted_child(blobs, state, gate.state):
                        return
                elif status != "open" or gate.state["phase"] not in ("requested", "preparing"):
                    return
            elif state["phase"] in ACTIVE and status not in ("open", "stopping", "completing"):
                return
            if state["phase"] in ACTIVE and state.get("controlformat") != "1":
                # The first compatible lease fences earlier consumers before
                # reading a source page or touching a destination.
                control.set_container_metadata(job_control.control_record(state), lease=lease, etag=props.etag,
                                               match_condition=MatchConditions.IfNotModified)
                props = control_properties(blobs, control)
                state = job_control.control_state(props.metadata)
            if state.get("kind") == "library":
                from library_job import LibraryJob
                trial = LibraryJob(state, blobs, credential)
            else:
                trial = Trial(state, blobs, credential)

            def guard():
                if lost.is_set():
                    raise ResourceModifiedError("Job lease lost")

            trial.guard = guard
            guard.job_gate = gate
            from copy_pressure import CoordinatorPressure, Pressure, choose, width
            from copy_timing import Delivery
            delivery = None
            pressure = Pressure()
            if state.get("sync") == "current":
                guard.pressure = pressure

            def save(phase, **values):
                nonlocal props, state
                guard()
                if phase == "preview":
                    trial.check_cancel(force=True)
                if phase in (*TERMINAL, "review", "cancelled") and not state.get("ended"):
                    values["ended"] = datetime.now(timezone.utc).isoformat()
                if isinstance(pressure,CoordinatorPressure) and pressure.signals:
                    values["parentpressure"]=dict(pressure.signals)
                scoped=isinstance(pressure,CoordinatorPressure) and (pressure.download_only or pressure.destination_only)
                if (state.get("sync")=="current" and pressure.low and not scoped
                        and not state.get("limited") and not values.get("limited")):
                    values.update(limited="quota",parallel=str(max(1,width(state)//2)))
                if delivery is not None:
                    values.update(delivery.snapshot())
                if phase == "completed" and not values.get("pipelinestages"):
                    values.update(importactive="0", importwaiting="0")
                    if gate.value["pending"] and gate.refresh()["pending"]:
                        phase = "review"
                        values.update(error="ImportConfirmationRequired", remaining="unknown")
                if gate.kind in ("single", "child") and phase in ("verified", "mismatch", "failed"):
                    gate.release(state["job"])
                closing = (not child and phase in (*TERMINAL, "review", "cancelled")
                           and (gate.value["status"] in ("open", "stopping", "completing")
                                or gate.value["status"] == "review" and state.get("parserrestore") == "pending"
                                and values.get("parserrestore") == "done" and phase in job_control.FINAL))
                if closing:
                    try:
                        gate.completing(phase, changes=values)
                    except job_control.Stopping:
                        if gate.kind != "single" or phase not in ("verified", "mismatch", "failed", "indeterminate"):
                            raise
                        from job_stop import single_result
                        phase, values = single_result(phase, values)
                        gate.completing(phase, changes=values)
                state = dict(state, phase=phase, **values)
                if state.get("kind")=="library" and state.get("sync") and phase in ("preparing","completed"):
                    from publication_rate import record
                    if not state.get("ratestart"):
                        try:
                            stamp=blobs.get_blob_client("jobs",state["job"]+"/selection.json").get_blob_properties().creation_time
                            state["ratestart"]=str(int(stamp.timestamp()))
                        except (ResourceNotFoundError,AttributeError,TypeError):
                            pass
                    record(state,int(datetime.now(timezone.utc).timestamp()))
                compact_metadata(state)
                control.set_container_metadata(job_control.control_record(state), lease=lease, etag=props.etag,
                                               match_condition=MatchConditions.IfNotModified)
                props = control_properties(blobs,control)
                # A rejected cursor has no in-flight import and must not prevent a new full pass.
                cursor_rejected = (state.get("sync") and phase == "failed" and state.get("error") in
                                   ("FullSyncRequired", "DeltaExpiredFullSyncRequired", "InvalidDeltaLink",
                                    "IncompleteDelta", "DeltaCheckpointChanged"))
                if selection_scope.selected(state) and phase == "failed" and state.get("sync"):
                    cursor_rejected = (cursor_rejected or state.get("error") in (
                        "SelectionReviewRequired", "SelectionBaselineRequired")) and selection_scope.retry_safe(trial)
                service_ended = (gate.kind == "single" and phase == "failed" and state.get("importid")
                                 and state.get("operation") == "migration-service"
                                 and state.get("error") in ("FatalError", "ImportErrors"))
                if (not gate.value["pending"] and not job_control.unresolved(state) and "audit" not in values
                        and (phase in ("verified", "mismatch", "completed", "stopped", "cancelled")
                             or cursor_rejected or service_ended)
                        and state.get("destdrive") and state.get("kind") != "library-document"):
                    from library_job import release_destination
                    release_destination(blobs, state)
                if closing:
                    gate.completed(state)
                if not child:
                    from job_overview import publish_progress
                    publish_progress(blobs, props)

            def settle():
                from job_stop import settle_parent
                gate.settling = True
                # Trial already decoded the stored file name at construction.
                trial.state.update({k: v for k, v in state.items() if k != "file"})
                settle_parent(trial, state, gate, save)

            if not child and status == "completing":
                # Completion already won. Only replay its final obligations.
                result = gate.value["result"]
                if result["promote"]:
                    from library_sync import finish
                    finish(trial, trial.progress(), save)
                else:
                    save(result["phase"], **result["changes"])
                return
            if not child and status == "stopping":
                settle()
                return
            if gate.value["stop"] and not (child and state["phase"] == "submitted"):
                if status != "stopped" or not cleanup_due(state, datetime.now(timezone.utc)):
                    return
            if status == "review" and (child or gate.value["stop"] or gate.value["pending"]):
                return

            if state.get("parserrestore") == "pending" and state["phase"] in TERMINAL:
                from parser_trial import parser
                if not job_control._claimed(blobs, state):
                    return
                parser(trial, False)
                save(state["phase"],parserrestore="done")
                return
            import sync_recovery
            if sync_recovery.due(state):
                try:
                    details = sync_recovery.probe(trial)
                except TrialError as error:
                    details = dict(pathcheck="unavailable",patherror=error.code)
                except (KeyError, ResourceNotFoundError):
                    details = dict(pathcheck="incomplete")
                save(state["phase"], **details)
                return
            import retired_stage
            if status == "final" and retired_stage.due(state):
                try:
                    result = retired_stage.recycle(trial)
                except (TrialError, ValueError, KeyError, OSError):
                    result = "review"
                save(state["phase"], retiredstage=result)
                return
            import pilot_check
            if pilot_check.due(state):
                try:
                    details = pilot_check.compare(trial)
                except ResourceModifiedError:
                    raise
                except Exception as error:
                    attempts = int(state.get("audittries", "0")) + 1
                    details = dict(audittries=str(attempts), audit="unavailable" if attempts >= 3 else "",
                                   auditerror=error.code if isinstance(error, TrialError) else type(error).__name__)
                save(state["phase"], **details)
                return
            if status == "review":
                # Retain all private evidence until a verified recovery decision.
                return
            if status == "open" and recheck_inventory(state):
                selection = trial.saved("library-tree.json")
                save("inventorying", revisionrecheck="list-version", stage="versions", error="", retries="0",
                     ended="", retryafter="", available=str(selection["available"]),
                     selected=str(selection["documents"] if "pageSize" in selection else len(selection["documents"])),
                     scanned=str(trial.progress().get("inventory", {}).get("documents", 0)))
                trial.state = dict(state)
            phase = state["phase"]
            if phase == "cancelled":
                return
            if state.get("kind") == "library" and phase in INVENTORY:
                legacy_check = cancellation_check(blobs, job_id)
                def check_cancel(force=False):
                    legacy_check(force)
                    try:
                        gate.check(force)
                    except job_control.Stopping:
                        raise InventoryCancelled from None
                trial.check_cancel = check_cancel
                try:
                    trial.check_cancel()
                except InventoryCancelled:
                    save("cancelled", retryafter="", ended=datetime.now(timezone.utc).isoformat())
                    return
            if state.get("kind") == "library" and phase in ACTIVE and state.get("retryafter"):
                if datetime.now(timezone.utc) < datetime.fromisoformat(state["retryafter"]):
                    return
            if cleanup_due(state, datetime.now(timezone.utc)):
                if state.get("kind") == "library":
                    from library_job import release_destination
                    if phase not in ("failed", "indeterminate"):
                        release_destination(blobs, state)
                    progress = trial.progress()
                    if progress.get("inline"):
                        from library_document import cleanup_retained
                        cleanup_retained(trial, progress)
                    children = [row["child"] for row in progress.get("outcomes", {}).values()
                                if row.get("child") and "import" not in row]
                    if any(blobs.get_container_client("spmove-job-" + child).get_container_properties().metadata.get("cleaned") != "yes"
                           for child in children):
                        return
                cleanup(blobs, job_id)
                save(phase, cleaned="yes")
                return
            try:
                if phase in ACTIVE and not child and phase not in ("submitted", "dispatching"):
                    gate.check(force=True)
                if state.get("kind") == "library":
                    initial_count = int(state.get("created") or 0)
                    history = phase in ACTIVE and state.get("sync") == "history"
                    if history:
                        before = history_progress(state)
                        guard.pressure = pressure
                    if phase in ACTIVE and state.get("sync") == "current":
                        delivery = Delivery(state)
                        changes = choose(state)
                        if changes:
                            save(phase,**changes)
                            trial.state.update(changes)
                    trial.pipeline_enabled = bool(state.get("sync") and os.environ.get("AzureWebJobsStorage__accountName"))
                    if (delivery is not None or history) and trial.pipeline_enabled:
                        from graph_metadata import DestinationReads, SourceReads
                        if history:
                            pressure.source_reads = SourceReads()
                        else:
                            guard.pressure = pressure = CoordinatorPressure(trial)
                        pressure.destination_reads = DestinationReads()
                        try:
                            trial.step(save)
                        finally:
                            pressure.destination_reads.close()
                            del pressure.destination_reads
                            if history:
                                pressure.source_reads.close()
                                del pressure.source_reads
                    else:
                        trial.step(save)
                    # The output binding sends one UUID only after the finally block
                    # releases the lease. The timer still recovers lost deliveries.
                    ready_notice=(vars(trial).get("prepared_notice") is True
                                  and isinstance(pressure,CoordinatorPressure) and pressure.download_only)
                    progressed = (delivery is not None and (int(state.get("created") or 0) > initial_count
                                  or getattr(trial,"pipeline_continue",False) is True))
                    if history and not state.get("pipelinestages"):
                        progressed = history_progress(state)>before or vars(trial).get("exclusion_continue") is True
                    if (progressed and getattr(trial,"continue_ready",False)
                            and state["phase"] == "preparing" and not state.get("packagephase")
                            and not state.get("retryafter") and not state.get("limited")
                            and not pressure.status and (not pressure.low or ready_notice) and not lost.is_set()):
                        gate.check(force=True)
                        return True
                elif phase in ("requested", "preparing"):
                    gate.abandon_unsent(state)
                    save("preparing")
                    trial.submit(save)
                elif phase == "submitted":
                    trial.verify(save)
                elif phase == "dispatching":
                    trial.read_back(save, recovering=True)
            except InventoryCancelled:
                save("cancelled", retryafter="", ended=datetime.now(timezone.utc).isoformat())
            except job_control.Stopping:
                if not child and gate.refresh()["status"] == "stopping":
                    settle()
            except (job_control.Conflict, job_control.Unavailable):
                raise
            except ResourceModifiedError:
                raise
            except Exception as error:
                if gate.value["status"] == "completing":
                    # A lost acknowledgement must not overwrite the winning
                    # result with an unrelated error or repeat its transfer.
                    raise
                code = error.code if isinstance(error, TrialError) else type(error).__name__
                if isinstance(error, ValueError) and str(error) in {
                    "IncompleteEnumeration", "InvalidLibraryPath", "AmbiguousLibraryContents",
                    "UnsupportedLibraryItem", "IncompleteRevisionInventory", "SourceChanged",
                    "RevisionIdentityMismatch", "RevisionAuthorUnavailable", "RevisionSizeUnavailable", "NoRevisionsReturned", "DuplicateRevisionLabel"}:
                    code = str(error)
                if isinstance(error, ValueError) and str(error) in (
                        "Source file changed during inventory", "Revision size changed or transfer was incomplete"):
                    code = "UnstableRevisionRead"
                delay = getattr(error, "retry_after", "")
                if isinstance(error, urllib.error.HTTPError) and state.get("kind") == "library":
                    code = "HTTP" + str(error.code)
                    delay = (error.headers or {}).get("Retry-After", "")
                    error.close()
                if pressure.status:
                    code = "HTTP"+str(pressure.status)
                    delay = str(pressure.delay)
                if state.get("kind") == "library" and code in ("HTTP429", "HTTP503"):
                    attempts = int(state.get("retries", "0")) + 1
                    if attempts <= 10:
                        seconds = max(int(delay) if delay.isdecimal() else 0, min(900, 30 * 2 ** attempts))
                        if getattr(trial,"pipeline_enabled",False) is True:
                            from pipeline_store import throttle
                            seconds=max(seconds,pressure.delay)
                            throttle(trial,seconds)
                        resume = datetime.now(timezone.utc) + timedelta(seconds=seconds)
                        limits = {}
                        if state.get("sync")=="current":
                            limits = dict(limited=code,parallel=str(max(1,width(state)//2)),
                                          throttles=str(int(state.get("throttles","0"))+1))
                        save(state["phase"], retries=str(attempts), retryafter=resume.isoformat(),
                             operation=trial.operation,**limits)
                        return
                if state["phase"] in ("dispatching", "submitted"):
                    attempts = int(state.get("checks", "0")) + 1
                    save("indeterminate" if attempts >= 10 else state["phase"], checks=str(attempts),
                         operation=trial.operation, error=code)
                else:
                    transient = (isinstance(error, (ServiceRequestError, ServiceResponseError, TimeoutError, ConnectionError))
                                 or isinstance(error, urllib.error.URLError) and not isinstance(error, urllib.error.HTTPError)
                                 or getattr(error, "status_code", None) in (408, 429, 500, 502, 503, 504)
                                 or code in ("UnstableRevisionRead","HTTP408","HTTP429","HTTP500","HTTP502","HTTP503","HTTP504","DirectoryUnavailable"))
                    attempts = int(state.get("retries","0")) + 1
                    if transient and attempts <= 3:
                        save(state["phase"], retries=str(attempts), operation=trial.operation, lastretry=code)
                    else:
                        save("failed", operation=trial.operation, error=str(code))
        except (job_control.Unavailable, job_control.Conflict):
            logging.warning("Job processing deferred until its parent decision can be verified.")
        finally:
            done.set()
            thread.join()
            if not lost.is_set():
                lease.release()
