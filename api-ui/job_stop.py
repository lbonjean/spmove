"""Drain existing imports for a paused or stopped parent without scheduling fresh work."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import time
from uuid import UUID, uuid5

from azure.core import MatchConditions
from azure.core.exceptions import HttpResponseError, ResourceExistsError, ResourceNotFoundError

import job_control
import library_batches
import library_document
import library_package
import pipeline_store as store
import selection_scope
from document_import import ImportFailure


COUNTS = ("created", "updated", "skipped", "conflicted", "failed")


def _acknowledged(service: dict) -> bool:
    try:
        return bool(UUID(service["importid"]).int)
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def admitted_stage(stage: str, service: dict, parent: str, key: str) -> bool:
    allowed = {"status": ("submitted", "imported", "failed"), "verify": ("imported", "verified")}
    return (service.get("parent") == parent and service.get("job") == key
            and service.get("phase") in allowed.get(stage, ()) and _acknowledged(service))


def current_assignment(job, data: dict, progress: dict) -> bool:
    """A delayed verification must still belong to the stopped parent's current window."""
    from pipeline_steps import selection_valid
    groups = [g for g in progress.get("pipeline", []) if g["child"] == data["key"]]
    if len(groups) != 1 or not selection_valid(data["local"], groups[0]["ids"]):
        return False
    if selection_scope.selected(job.state) or "destfolder" in job.state:
        selection_scope.assignment(job,data,progress)
    local = data["local"]
    work = local["package"]
    service = work.get("import")
    if service:
        initial = local["outcomes"][work["ids"][0]]["import"]
        if (service.get("job") != data["key"] or service.get("parent") != job.job
                or any(service.get(field) != initial.get(field) for field in
                       ("site", "sourcetenant", "desttenant", "sourceclient", "destclient", "sourcedrive",
                        "destdrive", "destfolder", "destpath", "sourcesite", "destsite", "sourceitem", "sourceetag", "submitter",
                        "versionmode", "sync", "package", "trustImport"))):
            return False
    rows = {r["id"]: r for r in progress["batch"]["documents"]}
    return (not set(groups[0]["ids"]).intersection(progress["outcomes"])
            and all(rows.get(r["id"]) == r for r in local["batch"]["documents"])
            and (bool(work.get("historyStaging")) == bool(groups[0].get("upgrades")))
            and progress["sync"]["mode"] == job.state["versionmode"])


def single_result(phase: str, values: dict) -> tuple[str, dict]:
    if phase == "indeterminate":
        return "review", dict(values, remaining="unknown")
    return "stopped", dict(values, result=phase, created="1" if phase == "verified" else "0",
                           failed="0" if phase == "verified" else "1", remaining="0", retryafter="")


def _single(importer, state, gate, save):
    if state["phase"] in ("requested", "preparing") and not state.get("importid"):
        # This lease owns the only journal. No transport can precede dispatching.
        gate.abandon_unsent(state)
        if not gate.value["pending"]:
            save("stopped", remaining="1", created="0", failed="0", retryafter="")
            return
    elif state["phase"] == "submitted" and _acknowledged(state) and job_control._claimed(importer.blobs, state):
        importer.verify(save)
        return
    # A missing POST response proves neither rejection nor completion.
    save("review", remaining="unknown", error="ImportConfirmationRequired")


@dataclass
class Settlement:
    waiting: list[str] = field(default_factory=list)
    outcomes: dict = field(default_factory=dict)
    uncertain: bool = False


def _queue_step(job, data, stage):
    """Only move an acknowledged import forward, under the original package lease."""
    blob = store.record(job.blobs, job.job, data["key"])
    with store.locked(blob) as lease:
        if not lease:
            return
        _, persist = lease
        current = store.read(blob)
        if current != data:
            return
        job.guard()
        current.update(step=stage, due=time())
        if stage == "verify":
            current["verifyadmitted"] = 1
        store.expect_delivery(current)
        persist(current)
    store.send(job.credential, job.job, data["key"], stage)


def _read_assignment(job, progress, group, busy):
    from pipeline_worker import bound
    key = group["child"]
    blob = store.record(job.blobs, job.job, key)
    try:
        data = store.read(blob, busy=busy)
    except ResourceNotFoundError:
        data = progress.get("adopted")
        if not data or data.get("key") != key:
            return None
        # The coordinator may have journalled an older inline submission
        # immediately before its first status record could be written.
        if not (bound(job, data, key) and data["step"] == "status"
                and admitted_stage("status", data["local"]["package"]["import"], job.job, key)):
            raise ImportFailure("PackageIdentityMismatch")
        try:
            blob.upload_blob(store.encoded(data), overwrite=False)
        except ResourceExistsError:
            data = store.read(blob, busy=busy)
    if not bound(job, data, key) or not current_assignment(job, data, progress):
        raise ImportFailure("PackageIdentityMismatch")
    return data


def _another_delivery(job, data):
    """Distinguish a live sender from an abandoned intent under its own lease."""
    blob = store.record(job.blobs, job.job, data["key"])
    with store.locked(blob) as lease:
        return not lease or store.read(blob) != data


def _pipeline(job, progress, gate, result):
    import history_packages
    from pipeline_buffer import MAX_PACKAGES, readback_ready
    groups = progress.get("pipeline", [])
    if len(groups) > MAX_PACKAGES or len({g["child"] for g in groups}) != len(groups):
        raise ImportFailure("PackageIdentityMismatch")
    busy = set()
    records = [(group, _read_assignment(job, progress, group, busy)) for group in groups]
    verifying = any(data and data["step"] == "verify" for _, data in records)
    resolved = []
    seen = set(progress.get("outcomes", {}))
    confirmed = set()
    for group, data in records:
        key = group["child"]
        if seen.intersection(group["ids"]):
            raise ImportFailure("PackageIdentityMismatch")
        seen.update(group["ids"])
        if not data:
            # A checkpoint can assign members before a first queue send.
            if (key in gate.value["pending"] or key in progress.get("notified", {})
                    or job_control.unresolved(job.state)):
                result.uncertain = True
            continue
        local = data["local"]
        work = local["package"]
        service = work.get("import", {})
        phase = service.get("phase")
        step = data["step"]
        occupied = (key, step) in busy
        if _acknowledged(service):
            identity = UUID(service["importid"])
            if identity in confirmed:
                raise ImportFailure("PackageIdentityMismatch")
            confirmed.add(identity)
            for identity in work["ids"]:
                item = local["outcomes"][identity]
                if item.get("outcome") in COUNTS:
                    result.outcomes[identity] = item
        if phase in (None, "requested", "preparing") and not service.get("importid") and not data.get("submittedAt"):
            if step not in ("download", "package", "ready", "prepared", "import", "fallback"):
                result.uncertain = True
            elif gate.value["status"] == "pausing" or key in gate.value["pending"]:
                # A pause can be resumed immediately. Let every leased sender
                # reach a durable boundary before a new delivery can take over.
                if (occupied and gate.value["status"] != "pausing") or _another_delivery(job, data):
                    result.waiting.append(step)
                else:
                    resolved.append(key)
            continue
        if phase == "dispatching" and (occupied or _another_delivery(job, data)):
            result.waiting.append(step)
            continue
        if (service.get("parent") != job.job or service.get("job") != key
                or not _acknowledged(service) or step == "uncertain"):
            result.uncertain = True
            continue
        if step == "done" and phase in ("verified", "failed"):
            if not set(work["ids"]).issubset(result.outcomes):
                result.uncertain = True
            resolved.append(key)
        elif step == "staged":
            # Only the leased parent can perform a protected history swap.
            history_packages.merge(job, progress, data)
            groups.remove(group)
            job.checkpoint(progress)
            resolved.append(key)
        elif admitted_stage(step, service, job.job, key):
            result.waiting.append(step)
            if not occupied and data["due"] <= time():
                store.send(job.credential, job.job, key, step)
        elif step == "import" and phase == "submitted":
            result.waiting.append("status")
            if not occupied:
                _queue_step(job, data, "status")
        elif step == "readback" and phase in ("imported", "verified"):
            result.waiting.append(step)
            if (not verifying and not occupied and data["due"] <= time()
                    and readback_ready(data, time()) and store.deadline(job) <= time()):
                _queue_step(job, data, "verify")
                verifying = True
        else:
            result.uncertain = True
    gate.release(*resolved)


def _rows(job, progress):
    if job.state.get("sync"):
        return progress["batch"]["documents"]
    frozen = job.saved("library-inventory.json")
    selection_scope.inventory(job, frozen)
    if "pageSize" in frozen:
        offset = progress["copy"]["documents"]
        rows = library_batches.inventory_rows(job, frozen, "documents", offset)
    else:
        rows = frozen["documents"]
    return library_batches.selected_rows(rows, job.state["versionmode"])


def retained_packages(job, progress):
    """Include the stopped window in the existing delayed private staging cleanup."""
    from pipeline_worker import bound
    if selection_scope.selected(job.state):
        selection_scope.load(job)
    for group in progress.get("pipeline", []):
        key = group["child"]
        try:
            data = store.read(store.record(job.blobs, job.job, key))
        except ResourceNotFoundError:
            continue
        local = data["local"]
        work = local["package"]
        service = work.get("import", {})
        phase = service.get("phase")
        unsent = (phase in (None, "requested", "preparing") and not service.get("importid")
                  and not data.get("submittedAt") and data["step"] in (
                      "download", "package", "ready", "prepared", "import", "fallback"))
        settled = data["step"] == "done" and phase in ("failed", "verified") and _acknowledged(service)
        if not ((unsent or settled) and bound(job, data, key) and current_assignment(job, data, progress)):
            raise job_control.Unavailable
        yield work
        yield from local["outcomes"].values()


def submitted_child(blobs, state, parent):
    """Keep legacy polls bound to the exact outstanding document and destination."""
    from library_job import read_progress
    if state["phase"] != "submitted" or not _acknowledged(state) or not job_control._claimed(blobs, parent):
        return False
    progress, _ = read_progress(blobs, parent["job"])
    item = progress.get("outcomes", {}).get(state.get("sourceitem"), {})
    return not progress.get("inline") and item.get("child") == state["job"] and "import" not in item


def _abandon_child(job, service, gate, result):
    """Close a legacy unsent journal only after the independent worker yields its lease."""
    from job_worker import control_properties
    key = service["job"]
    container = job.blobs.get_container_client("spmove-job-" + key)
    try:
        lease = container.acquire_lease(lease_duration=60)
    except HttpResponseError as error:
        if error.error_code == "LeaseAlreadyPresent":
            result.waiting.append("import")
            return
        raise
    with lease:
        props = control_properties(job.blobs, container)
        if job_control.control_state(props.metadata) != service:
            result.waiting.append("import")
            return
        if service["phase"] == "dispatching" or service.get("importid"):
            result.uncertain = True
            return
        if gate.value["status"] == "pausing":
            if service["phase"] == "stopped":
                result.uncertain = True
                return
        elif service["phase"] != "stopped":
            closed = dict(service, phase="stopped", ended=datetime.now(timezone.utc).isoformat())
            job.guard()
            container.set_container_metadata(job_control.control_record(closed), lease=lease, etag=props.etag,
                                             match_condition=MatchConditions.IfNotModified)
        gate.release(key)


def _restore_needed(item):
    previous = item.get("previous", {})
    return item.get("outcome") != "updated" and previous.get("moving") and not previous.get("restored")


def _inline(job, progress, gate, result):
    """Complete only the current package, acknowledged singletons and protected moves."""
    import replacement
    job.pipeline_enabled = True  # One status poll, no prefetch during the wait.
    package = progress.get("package")
    if package:
        reviewed = _rows(job, progress) if selection_scope.selected(job.state) else None
        if reviewed is not None:
            selection_scope.inline(job,progress,reviewed)
        service = package.get("import", {})
        phase = service.get("phase")
        if phase in (None, "requested", "preparing") and not service.get("importid"):
            gate.release(package["child"])
        elif (service.get("parent") != job.job or service.get("job") != package["child"]
              or not _acknowledged(service) or phase not in ("submitted", "verified", "failed")):
            result.uncertain = True
            return
        elif not library_package.advance(job, progress, reviewed=reviewed):
            if service.get("phase") == "submitted":
                result.waiting.append("status")
            else:
                result.uncertain = True
            return
    rows = None
    for identity, item in progress.get("outcomes", {}).items():
        previous = item.get("previous", {})
        outcome = item.get("outcome")
        if outcome == "indeterminate":
            result.uncertain = True
            continue
        key = item.get("child")
        service = item.get("import")
        legacy = key and not service and not progress.get("inline")
        if legacy and selection_scope.selected(job.state):
            raise ImportFailure("InvalidSelection")
        if (outcome in COUNTS and not _restore_needed(item)
                and (service or {}).get("phase") not in ("dispatching", "submitted", "indeterminate")
                and not (legacy and outcome == "failed")):
            continue
        if not key:
            if previous.get("moving") or item.get("publishing"):
                result.uncertain = True
            continue
        if legacy:
            service = job_control.control_state(job.blobs.get_container_client(
                "spmove-job-" + str(UUID(key))).get_container_properties().metadata)
        if not service or service.get("job") != key or not job_control.linked_child(job.state, service):
            result.uncertain = True
            continue
        phase = service.get("phase")
        if (not legacy and phase in ("requested", "preparing") and not service.get("importid")
                and not item.get("publishing") and not previous.get("moving")):
            gate.abandon_unsent(service)
            continue
        if rows is None:
            rows = {r["id"]: r for r in _rows(job, progress)}
        row = rows[identity]
        selection_scope.child(job, service, row=row)
        if (key != str(uuid5(UUID(job.job), row.get("workid", identity)))
                or service.get("sourceitem") != identity or service.get("sourceetag") != row["etag"]
                or service.get("versionmode") != job.state.get("versionmode")):
            raise ImportFailure("PackageIdentityMismatch")
        if legacy and phase in ("requested", "preparing", "dispatching", "stopped"):
            _abandon_child(job, service, gate, result)
            continue
        if phase == "submitted" and _acknowledged(service):
            if not legacy:
                library_document.advance(job, progress, item, service)
                phase = service["phase"]
            if phase == "submitted":
                result.waiting.append("status")
                continue
        if phase in ("failed", "mismatch"):
            item.update(outcome="failed", reason=service.get("error") or phase)
        elif phase == "verified" and not (outcome in COUNTS and _restore_needed(item)):
            job.process_document(row, progress)
        elif phase != "verified":
            result.uncertain = True
            continue
        if _restore_needed(item):
            replacement.restore(job, progress, row)
        job.checkpoint(progress)
        if item.get("outcome") not in COUNTS or _restore_needed(item):
            result.uncertain = True
        else:
            gate.release(key)


def summary(state: dict, progress: dict, result: Settlement) -> dict:
    """Recompute from committed pages and disjoint current outcomes on every delivery."""
    cursor = progress.get("sync") or progress.get("copy") or {}
    outcomes = dict(progress.get("outcomes", {}), **result.outcomes)
    counts = {name: int(cursor.get(name, 0)) + sum(item.get("outcome") == name for item in outcomes.values())
              for name in COUNTS}
    written = int(cursor.get("writtenbytes", 0)) + sum(
        int(item.get("written", 0)) for item in outcomes.values() if item.get("outcome") in ("created", "updated"))
    if not cursor and not outcomes:
        counts = {name: int(state.get(name) or 0) for name in COUNTS}
        written = int(state.get("writtenbytes") or 0)
    remaining = "unknown"
    batch = progress.get("batch", {})
    if state.get("sync"):
        if "end" in batch:
            remaining = len(batch["documents"]) - sum(item.get("outcome") in COUNTS for item in outcomes.values())
        elif "end" in cursor:
            remaining = 0
    elif str(state.get("selected", "")).isdecimal():
        remaining = int(state["selected"]) - sum(counts.values())
    if isinstance(remaining, int) and remaining < 0:
        raise ImportFailure("IncompleteEnumeration")
    fields = {key: str(value) for key, value in counts.items()}
    fields.update(writtenbytes=str(written), remaining=str(remaining), retryafter="", packagephase="",
                  pipelinestages=",".join(result.waiting), importactive=str(result.waiting.count("status")),
                  importwaiting="0")
    if state.get("sync"):
        fields.update(checkpoint="retained", scanned=str(sum(counts.values())))
        if state.get("filelog") == "1" and (cursor or outcomes):
            fields["reported"] = str(int(cursor.get("reported", 0)) +
                                     sum(bool(item.get("observation")) for item in outcomes.values()))
            verified = [item for item in outcomes.values() if item.get("outcome") in ("created", "updated")]
            metadata = [item for item in verified if item.get("contentverified") == "metadata"]
            fields.update(metadataonly=str(int(cursor.get("metadataonly", 0)) + len(metadata)),
                          metadatabytes=str(int(cursor.get("metadatabytes", 0)) +
                                            sum(item["written"] for item in metadata)),
                          sampled=str(int(cursor.get("sampled", 0)) +
                                      sum(bool(item.get("sampled")) for item in verified)))
        if cursor.get("mode") in ("current", "history"):
            fields["versionmode"] = cursor["mode"]
    return fields


def _library(job, state, gate, save):
    pausing = gate.value["status"] == "pausing"
    selection_scope.load(job)
    progress = job.progress()
    result = Settlement()
    cursor = progress.get("sync", {})
    if cursor:
        if selection_scope.selected(job.state) and (cursor.get("mode") != job.state["versionmode"]
                or cursor.get("scopedigest") != job.state["scopedigest"]):
            raise ImportFailure("InvalidSelection")
        job.state["versionmode"] = cursor["mode"]
    if pausing:
        try:
            claimed = job_control.pause_claim(job.blobs, state, gate.value)
        except job_control.Conflict:
            save("review", error="ImportConfirmationRequired", remaining="unknown")
            return
    else:
        claimed = job_control._claimed(job.blobs, state)
    if not claimed and (progress.get("pipeline") or progress.get("package") or gate.value["pending"]
                        or pausing and (cursor or progress.get("copy") or progress.get("outcomes"))
                        or any(o.get("child") and (not o.get("outcome") or _restore_needed(o)
                                                   or o.get("outcome") == "failed" and "import" not in o)
                               for o in progress.get("outcomes", {}).values())):
        result.uncertain = True
    else:
        _pipeline(job, progress, gate, result)
        _inline(job, progress, gate, result)
    fields = summary(state, progress, result)
    if pausing:
        # Preserve the original retry deadline and synchronization checkpoint.
        # The overlay is reversible, so terminal totals stay out of active metadata.
        for field in ("retryafter", "checkpoint", "remaining"):
            fields.pop(field, None)
    if result.waiting:
        save("preparing", **fields)
        return
    if (result.uncertain or gate.refresh()["pending"] or cursor.get("withheldImports")
            or cursor.get("withheldDispatches") or state.get("withheldslots") not in (None, "", "0")
            or state.get("unconfirmed") not in (None, "", "0")
            or (not progress.get("pipeline") and not progress.get("package") and not progress.get("outcomes")
                and job_control.unresolved(dict(state, parserrestore="")))):
        save("review", error="ImportConfirmationRequired", **dict(fields, remaining="unknown"))
        return
    if pausing and gate.value["status"] != "pausing":
        # A stop overtook this pause. Recheck unsent legacy children on the next delivery.
        return
    if state.get("parserrestore") == "pending":
        if not claimed:
            save("review", error="ParserSettingUnverified", **fields)
            return
        from destination_settings import restore_parser
        restore_parser(job)
        fields["parserrestore"] = "done"
    if pausing:
        if state.get("stopchecks"):
            fields["stopchecks"] = "0"
        save(state["phase"], _paused=True, **fields)
    else:
        save("stopped", **fields)


def settle_parent(importer, state: dict, gate, save) -> None:
    """The parent lease serializes settlement and the final partial outcome."""
    if state["phase"] in (*job_control.INVENTORY, "preview"):
        save("cancelled", retryafter="")
        return
    try:
        if state.get("kind") == "library":
            _library(importer, state, gate, save)
        else:
            _single(importer, state, gate, save)
    except (ImportFailure, ResourceNotFoundError, KeyError, ValueError, TypeError, OSError) as error:
        if gate.value["status"] == "completing":
            raise
        if gate.value["status"] in job_control.PAUSES and gate.refresh()["status"] != "pausing":
            # The quiet-state write may have succeeded before its response was lost.
            return
        # Persist only a bounded category. The original journals remain intact.
        count = int(state.get("stopchecks") or 0) + 1
        retry = (isinstance(error, OSError) or getattr(error, "code", "") in
                 ("HTTP408", "HTTP429", "HTTP502", "HTTP503", "HTTP504"))
        if retry and count < 10:
            save(state["phase"], stopchecks=str(count))
        else:
            save("review", error="ImportConfirmationRequired", remaining="unknown")
