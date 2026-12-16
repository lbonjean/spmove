"""Lease-independent parent decisions in the private jobs container."""
from datetime import datetime, timezone
import json
import os
from uuid import UUID

from azure.core import MatchConditions
from azure.core.exceptions import HttpResponseError, ResourceExistsError, ResourceModifiedError, ResourceNotFoundError


import destination_location
import review_imports

CONTROL_PREFIX = "job-controls/v1/"
LOCATION_PREFIX = "control-destination-v1/"
PHASE_PREFIX = "control-v1/"
INVENTORY = ("inventory-requested", "inventorying")
ACTIVE = ("requested", "preparing", "dispatching", "submitted", *INVENTORY)
FINAL = ("completed", "verified", "mismatch", "failed")
STOPPED = ("stopped", "cancelled")
PAUSES = ("pausing", "paused")
DRAINING = ("stopping", "pausing")
STATUSES = ("open", "stopping", *PAUSES, *STOPPED, "review", "completing", "final")
ACTIONS = ("stop", "cancel", "archive", "unarchive", "pause", "resume", "release")


class Unavailable(Exception):
    """Control state or its installation binding cannot be trusted."""


class Conflict(Exception):
    """A competing decision won, or work still requires attention."""


class Stopping(Exception):
    """Yield to the parent's pause or stop decision before admitting new work."""


def enabled() -> bool:
    return os.environ.get("SPMOVE_JOB_ACTIONS") == "true"


def control_state(metadata: dict) -> dict:
    """Unwrap selection before lifecycle control. Neither old worker may admit a combined job."""
    import selection_scope
    if not isinstance(metadata.get("phase", ""), str):
        raise Unavailable
    # Earlier consumers reject this outer phase instead of copying to root.
    prefix = "control-copy-v1/"
    if metadata.get("phase", "").startswith(prefix) != ("copyflow" in metadata):
        raise Unavailable
    if "copyflow" in metadata:
        metadata = dict(metadata, phase=metadata["phase"].removeprefix(prefix))
        _copy_policy(metadata)
    wrapped = metadata.get("phase", "").startswith(LOCATION_PREFIX)
    if wrapped != bool(_location(metadata)):
        raise Unavailable
    if wrapped:
        metadata = dict(metadata, phase=metadata["phase"].removeprefix(LOCATION_PREFIX))
        if metadata["phase"].startswith(LOCATION_PREFIX) or metadata.get("controlformat") != "1":
            raise Unavailable
    metadata = selection_scope.control_state(metadata)
    phase = metadata.get("phase", "")
    version = metadata.get("controlformat")
    if phase.startswith(("selected-", "selection-")) or version not in (None, "1"):
        raise Unavailable
    if phase.startswith(PHASE_PREFIX):
        decoded = phase.removeprefix(PHASE_PREFIX)
        if version != "1" or decoded not in (*ACTIVE, "preview"):
            raise Unavailable
        return dict(metadata, phase=decoded)
    if phase.startswith("control-") or (version and phase in (*ACTIVE, "preview")):
        raise Unavailable
    return metadata


def control_record(state: dict) -> dict:
    """Old queue, timer and confirmation code recognizes only unprefixed active jobs."""
    import selection_scope
    phase = state["phase"]
    if (not isinstance(phase, str) or phase.startswith(("control-", "selected-", "selection-"))
            or state.get("controlformat") not in (None, "1")
            or selection_scope.selected(state) and not selection_scope.supported(state)):
        raise Unavailable
    if phase in (*ACTIVE, "preview"):
        phase = PHASE_PREFIX + phase
    record = selection_scope.control_record(dict(state, phase=phase, controlformat="1"))
    if _location(state):
        record = dict(record, phase=LOCATION_PREFIX + record["phase"])
    if "copyflow" in state:
        _copy_policy(state)
        record["phase"] = "control-copy-v1/" + record["phase"]
    return record


def _copy_policy(state):
    import selection_scope
    if (state.get("kind") != "library" or state.get("sync") not in ("history", "current")
            or state.get("sync") != state.get("versionmode")
            or state["copyflow"] != ("folders" if selection_scope.selected(state) else "whole")
            or (state["copyflow"] == "whole" and _location(state))):
        raise Unavailable
    return [state["copyflow"], state["sync"]]


def _location(state: dict) -> dict:
    try:
        location = destination_location.binding(state)
        if location:
            location.update(drive=state["destdrive"], site=state["destsite"])
        return location
    except (ValueError, KeyError, TypeError):
        raise Unavailable from None


def _id(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 128:
        raise Unavailable
    return value.casefold()


def _binding(state: dict) -> dict:
    import selection_scope
    if state.get("kind") == "library-document" or state.get("parent"):
        raise Unavailable
    instance = _id(os.environ.get("SPMOVE_INSTANCE"))
    tenant = _id(os.environ.get("DESTINATION_TENANT_ID"))
    if _id(state.get("desttenant", tenant)) != tenant or _id(state.get("instance", instance)) != instance:
        raise Unavailable
    try:
        job = str(UUID(state["job"]))
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unavailable from None
    binding = dict(version=1, job=job, submitter=_id(state.get("submitter")), instance=instance, tenant=tenant)
    if "copyflow" in state:
        binding["copyflow"] = _copy_policy(state)
    if location := _location(state):
        binding["location"] = location
    if selection_scope.selected(state):
        if not selection_scope.supported(state):
            raise Unavailable
        binding["scope"] = {key: state[key] for key in selection_scope.MARKERS}
    return binding


def _record(blobs, job: str):
    return blobs.get_blob_client("jobs", CONTROL_PREFIX + job + ".json")


def _encoded(value: dict) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()


def _write_once(blob, value: dict) -> None:
    try:
        blob.upload_blob(_encoded(value), overwrite=False)
    except ResourceExistsError:
        if _json(blob.download_blob()) != value:
            raise Unavailable from None


def _json(download) -> dict:
    try:
        value = json.loads(download.readall())
    except (ValueError, TypeError, RecursionError):
        raise Unavailable from None
    if not isinstance(value, dict):
        raise Unavailable
    return value


def _valid_event(value: dict, event: dict) -> bool:
    return (isinstance(event, dict) and event.get("job") == value["job"]
            and event.get("action") in ACTIONS
            and event.get("actor") == _id(event["actor"])
            and (event["action"] not in ("pause", "resume", "release") or event["actor"] == value["submitter"])
            and event.get("key") == str(UUID(event["key"]))
            and datetime.fromisoformat(event["at"]).tzinfo is not None
            and type(event.get("revision")) is int and 0 < event["revision"] <= value["revision"])


def _valid_pause(value: dict) -> bool:
    if value["status"] not in PAUSES:
        return "pause" not in value
    pause = value["pause"]
    event = pause["event"]
    return (type(pause["queued"]) is bool and _valid_event(value, event) and event["action"] == "pause"
            and event["revision"] == value["revision"] - int(value["status"] == "paused")
            and value["audit"] in (None, event))


def _valid_result(value: dict) -> bool:
    if value["status"] != "completing":
        return "result" not in value
    result = value["result"]
    immutable = {"job", "parent", "kind", "instance", "phase", "controlformat", "submitter", "upn", "site",
                 "sourcetenant", "desttenant", "sourceclient", "destclient", "sourcesite", "destsite",
                 "sourcedrive", "destdrive", "destfolder", "destpath", "sync", "sourceitem", "importid",
                 "scopeformat", "scopekey", "scopedigest", "scopeitem", "inventorydigest"}
    return (isinstance(result, dict) and set(result) == {"phase", "promote", "changes"}
            and result["phase"] in (*FINAL, *STOPPED, "indeterminate", "review")
            and (not value["stop"] or result["phase"] in (*STOPPED, "review"))
            and (not value["pending"] or result["phase"] in ("failed", "review", "indeterminate"))
            and type(result["promote"]) is bool
            and (not result["promote"] or result["phase"] == "completed" and not result["changes"])
            and isinstance(result["changes"], dict)
            and not immutable.intersection(k.casefold() for k in result["changes"]))


def _valid_release(value: dict) -> bool:
    event = value.get("release")
    if event is None:
        return not (value["audit"] and value["audit"].get("action") == "release")
    claim = event["reservation"]
    return (value["status"] == "review" and not value["stop"] and value.get("copyflow")
            and value["pending"] and all(kind == "pipeline" for kind in value["pending"].values())
            and _valid_event(value, event) and event["action"] == "release"
            and set(claim) == {"path", "etag"} and isinstance(claim["path"], str)
            and type(claim["etag"]) in (str, int) and bool(claim["etag"])
            and (not value["audit"] or value["audit"]["action"] != "release" or value["audit"] == event))


def _valid_archive(value: dict) -> bool:
    if "archivePhase" not in value:
        return not value["archived"] or value["status"] in (*STOPPED, "final")
    if value["archivePhase"] == "review":
        return (value["archived"] and value["status"] == "review"
                and all(kind == "pipeline" for kind in value["pending"].values()))
    if not value["archived"] or value["pending"] or value["stop"]:
        return False
    return ((value["archivePhase"] == "preview" and value["status"] == "open" and not value.get("confirmed"))
            or (value["archivePhase"] == "completed" and value["status"] == "review"))


def _validate(binding: dict, value: dict) -> None:
    try:
        status = value["status"]
        stop, audit = value["stop"], value["audit"]
        if (type(value["version"]) is not int or any(value[k] != v for k, v in binding.items())
                or ("copyflow" in value) != ("copyflow" in binding)
                or ("scope" in value) != ("scope" in binding)
                or ("location" in value) != ("location" in binding)
                or status not in STATUSES or type(value["revision"]) is not int or value["revision"] < 0
                or type(value["archived"]) is not bool or not isinstance(value["pending"], dict)
                or not _valid_archive(value) or not _valid_release(value)
                or (status in ("final", "paused", *STOPPED) and value["pending"])
                or not _valid_pause(value) or not _valid_result(value)
                or ("confirmed" in value and value["confirmed"] not in ("history", "current"))
                or (status == "stopping" and not stop)
                or (stop is not None and (not _valid_event(value, stop) or stop["action"] not in ("stop", "cancel")
                                          or status in ("open", "final", *PAUSES)))
                or (audit is not None and (not _valid_event(value, audit)
                                           or audit["action"] in ("stop", "cancel") and audit != stop
                                           or audit["action"] == "archive" and not value["archived"]
                                           or audit["action"] == "unarchive" and value["archived"]))
                or any(str(UUID(key)) != key or kind not in ("single", "child", "inline", "pipeline", "write")
                       for key, kind in value["pending"].items())):
            raise Unavailable
    except (KeyError, AttributeError, TypeError, ValueError):
        raise Unavailable from None


def _read(blob, binding: dict) -> tuple[dict, str]:
    downloaded = blob.download_blob()
    value = _json(downloaded)
    _validate(binding, value)
    return value, downloaded.properties.etag


def _save(blob, value: dict, etag=None) -> None:
    metadata = dict(revision=str(value["revision"]), status=value["status"],
                    archived="yes" if value["archived"] else "no",
                    outstanding=str(len(value["pending"])), audit="pending" if value["audit"] else "done")
    options = dict(overwrite=False) if etag is None else dict(
        overwrite=True, etag=etag, match_condition=MatchConditions.IfNotModified)
    blob.upload_blob(_encoded(value), metadata=metadata, **options)


def load(blobs, state: dict) -> dict:
    binding = _binding(state)
    try:
        return _read(_record(blobs, binding["job"]), binding)[0]
    except ResourceNotFoundError:
        raise Unavailable from None


def _change(blobs, state: dict, update) -> dict:
    """The ETag orders all admissions. The public revision counts lifecycle decisions only."""
    binding = _binding(state)
    blob = _record(blobs, binding["job"])
    for _ in range(16):
        try:
            value, etag = _read(blob, binding)
            if not update(value):
                return value
            _validate(binding, value)
            _save(blob, value, etag)
            return value
        except ResourceModifiedError:
            continue
        except ResourceNotFoundError:
            raise Unavailable from None
    raise Conflict


def _history(blobs, job: str, key: str):
    return blobs.get_blob_client("jobs", f"job-control-history/v1/{job}/{key}.json")


def _flush(blobs, state: dict, value: dict) -> bool:
    event = value["audit"]
    if not event:
        return False
    _write_once(_history(blobs, value["job"], event["key"]), event)
    if event["action"] == "release":
        from review_release import finish
        finish(blobs, state, event)
    value["audit"] = None
    return True


def flush(blobs, state: dict) -> dict:
    """Replay an interrupted outbox write under its original idempotency key."""
    return _change(blobs, state, lambda value: _flush(blobs, state, value))


def _claim_owner(blobs, state: dict) -> str | None:
    if not state.get("destdrive"):
        return None
    if not state.get("desttenant"):
        state = dict(state, desttenant=_binding(state)["tenant"])
    from library_job import claim_key
    try:
        owner = _json(blobs.get_blob_client("jobs", claim_key(state)).download_blob())
    except ResourceNotFoundError:
        return None
    try:
        if str(UUID(owner["job"])) != owner["job"]:
            raise Unavailable
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unavailable from None
    return owner["job"]


def _claimed(blobs, state: dict) -> bool:
    return _claim_owner(blobs, state) == state["job"]


def pause_claim(blobs, state: dict, control: dict) -> bool:
    """Only a genuinely queued copy may have reached its pause before acquiring the destination."""
    if not state.get("destdrive"):
        raise Conflict
    owner = _claim_owner(blobs, state)
    if owner == state["job"]:
        return True
    if owner is None and state["phase"] == "requested" and control["pause"]["queued"]:
        return False
    raise Conflict


def unresolved(state: dict) -> bool:
    return bool(state.get("parserrestore") == "pending" or state.get("phase") in ("indeterminate", "review")
                or (state.get("phase") == "failed" and (
                    (state.get("importid") and state.get("operation") != "migration-service")
                    or state.get("pipelinestages") or state.get("packagephase")))
                or state.get("packagephase") in ("submitted", "dispatching", "imported", "indeterminate")
                or set((state.get("pipelinestages") or "").split(",")).intersection(
                    ("status", "import", "readback", "verify", "uncertain"))
                or any(state.get(field) not in (None, "", "0", 0) for field in
                       ("withheldslots", "unconfirmed", "importactive")))


def _initial_status(blobs, state: dict) -> str:
    from package_continuation import eligible, status_eligible
    phase = state.get("phase")
    if phase == "preview":
        from inventory_cancel import requested
        if requested(blobs, state["job"]):
            return "cancelled"
    if phase in (*ACTIVE, "preview"):
        return "open"
    if phase in (*FINAL, *STOPPED) and not (unresolved(state) or eligible(state) or status_eligible(state)
                                             or _claimed(blobs, state)):
        return phase if phase in STOPPED else "final"
    return "review"


def initialize(blobs, state: dict) -> dict:
    """Enroll a verified local parent. Never recreate a lost installed decision."""
    binding = _binding(state)
    blob = _record(blobs, binding["job"])
    marker = blobs.get_blob_client("jobs", f"job-control-enrolled/v1/{binding['job']}.json")
    try:
        value, _ = _read(blob, binding)
    except ResourceNotFoundError:
        if state.get("controlformat"):
            raise Unavailable from None
        try:
            marker.download_blob()
        except ResourceNotFoundError:
            value = dict(binding, revision=0, status=_initial_status(blobs, state), archived=False,
                         stop=None, pending={}, audit=None)
            try:
                _save(blob, value)
            except ResourceExistsError:
                value = load(blobs, state)
        else:
            # A concurrent initializer can have installed both records after our read.
            value = load(blobs, state)
    try:
        if _json(marker.download_blob()) != binding:
            raise Unavailable
    except ResourceNotFoundError:
        _write_once(marker, binding)
    if (value["status"] == "open" and not value["revision"] and not state.get("controlformat")
            and state.get("phase") in (*FINAL, *STOPPED, "indeterminate")):
        # A previous release could finish between inventory and cutover.
        # Only reconcile the untouched enrollment of an unprotected parent.
        def finish_legacy(current):
            if current["status"] != "open" or current["revision"] or current["pending"]:
                return False
            status = _initial_status(blobs, state)
            if status == "open":
                return False
            current.update(status=status, revision=1)
            return True
        value = _change(blobs, state, finish_legacy)
    return flush(blobs, state) if value["audit"] else value


def phase(state: dict, control: dict) -> str:
    if control["status"] == "completing" and control["stop"]:
        return "stopping"
    if control["status"] in ("stopping", *PAUSES, *STOPPED, "review"):
        return control["status"]
    return state["phase"]


def can_stop(state: dict, control: dict) -> bool:
    return (not control["archived"] and (
        control["status"] == "open" and state.get("phase") in (*ACTIVE, "preview")
        or control["status"] in PAUSES and active_copy(state)))


def active_copy(state: dict) -> bool:
    return (state.get("kind") == "library" and not state.get("parent")
            and state.get("phase") in ("requested", "preparing"))


def can_pause(state: dict, control: dict) -> bool:
    return active_copy(state) and control["status"] == "open" and not control["stop"] and not control["archived"]


def can_resume(state: dict, control: dict) -> bool:
    return (active_copy(state) and control["status"] == "paused" and not control["stop"]
            and not control["pending"] and not control["archived"] and not unresolved(state))


def _idle_archive_phase(state: dict, control: dict) -> str | None:
    """Allow hiding idle library records without settling or releasing them."""
    if (state.get("kind") != "library" or state.get("parent") or control["pending"] or control.get("stop")
            or state.get("packagephase") or state.get("pipelinestages") or state.get("importid")
            or state.get("importwaiting") not in (None, "", "0", 0)):
        return None
    if (state.get("phase") == "preview" and control["status"] == "open"
            and not control.get("confirmed") and not unresolved(state)):
        return "preview"
    if (state.get("phase") == "completed" and control["status"] == "review" and state.get("ended")
            and str(state.get("unconfirmed", "")).isdecimal() and int(state["unconfirmed"]) > 0
            and not unresolved(dict(state, unconfirmed="0", withheldslots="0"))):
        return "completed"
    return None


def can_archive(state: dict, control: dict, *, blobs=None) -> bool:
    if control["status"] in ("open", "review"):
        # A restore only makes the original warning visible, even after evidence expires.
        if control["status"] == "review" and (control["archived"] or control.get("release")):
            return True
        return _idle_archive_phase(state, control) is not None or review_imports.closed(blobs, state, control)
    if control["pending"] or unresolved(state):
        return False
    if control["status"] == "cancelled" and state.get("phase") == "preview":
        return True
    return ((control["status"] == "final" and state.get("phase") in FINAL)
            or (control["status"] in STOPPED and state.get("phase") == control["status"]))


def _protect(blobs, state: dict) -> None:
    """An incompatible Worker must yield its lease before accepting a pause or stop."""
    if state.get("controlformat") == "1":
        return
    parent = blobs.get_container_client("spmove-job-" + state["job"])
    try:
        from job_worker import control_properties
        current = control_properties(blobs, parent)
        actual = control_state(current.metadata)
        if _binding(actual) != _binding(state) or actual["phase"] != state["phase"]:
            raise Conflict
        if actual.get("controlformat") != "1":
            parent.set_container_metadata(control_record(actual), etag=current.etag,
                                          match_condition=MatchConditions.IfNotModified)
    except HttpResponseError as error:
        if error.status_code in (409, 412) or isinstance(error, ResourceModifiedError):
            raise Conflict from None
        raise


def linked_child(parent: dict, child: dict) -> bool:
    return (parent.get("kind") == "library" and child.get("kind") == "library-document"
            and child.get("parent") == parent.get("job")
            and all(child.get(field) == parent.get(field) for field in
                    ("submitter", "site", "sourcetenant", "desttenant", "sourcedrive", "destdrive",
                     "sourcesite", "destsite", "sourceclient", "destclient", "destfolder", "destpath",
                     "scopeformat", "scopekey", "scopedigest")))


def _protect_legacy_children(blobs, state: dict) -> None:
    """An old non-inline copy may have a separate, independently leased document."""
    if state.get("kind") != "library" or state.get("sync") or state["phase"] not in ("requested", "preparing"):
        return
    from job_worker import control_properties
    from library_job import read_progress
    try:
        progress, _ = read_progress(blobs, state["job"])
        if progress.get("inline"):
            return
        for item in progress.get("outcomes", {}).values():
            if not item.get("child") or item.get("import") or item.get("outcome") not in (None, "failed"):
                continue
            key = str(UUID(item["child"]))
            container = blobs.get_container_client("spmove-job-" + key)
            try:
                props = control_properties(blobs, container)
            except ResourceNotFoundError:
                continue
            child = control_state(props.metadata)
            if not linked_child(state, child) or child.get("job") != key:
                raise Unavailable
            if child["phase"] in ACTIVE and child.get("controlformat") != "1":
                container.set_container_metadata(control_record(child), etag=props.etag,
                                                 match_condition=MatchConditions.IfNotModified)
    except HttpResponseError as error:
        if error.status_code in (409, 412) or isinstance(error, ResourceModifiedError):
            raise Conflict from None
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        raise Unavailable from None


def decide(blobs, state: dict, *, action: str, actor: str, key: str, revision: int) -> dict:
    """The API supplies an authorized actor and the actual, freshly read parent."""
    if not enabled():
        raise Unavailable
    if action not in ACTIONS or type(revision) is not int or revision < 0:
        raise Conflict
    actor = _id(actor)
    try:
        key = str(UUID(key))
    except (TypeError, ValueError, AttributeError):
        raise Conflict from None
    stopping = action in ("stop", "cancel")
    if action in ("cancel", "pause", "resume", "release") and (
            state.get("kind") != "library" or _id(state.get("submitter")) != actor):
        raise PermissionError

    def apply(value):
        flushed = _flush(blobs, state, value)
        try:
            previous = _json(_history(blobs, value["job"], key).download_blob())
        except ResourceNotFoundError:
            previous = None
        if previous is not None:
            if type(previous.get("revision")) is int and previous["revision"] > value["revision"]:
                # The matching decision and outbox overtook this read.
                raise ResourceModifiedError("Concurrent job decision")
            try:
                if not _valid_event(value, previous) or previous["key"] != key:
                    raise Unavailable
            except (KeyError, AttributeError, TypeError, ValueError):
                raise Unavailable from None
            if (previous.get("action") != action or previous.get("actor") != actor
                    or previous.get("job") != value["job"]
                    or (action in ("archive", "unarchive") and value["archived"] != (action == "archive"))
                    or (action == "release" and (previous != value.get("release")
                                                 or previous["revision"] != revision + 1))
                    or (action == "pause" and value.get("pause", {}).get("event") != previous)
                    or (action == "resume" and value["revision"] != previous["revision"])):
                raise Conflict
            return flushed
        if action == "release":
            from review_release import reservation
            if revision != value["revision"]:
                raise Conflict
            claim = reservation(blobs, state, value)
            if claim is None:
                raise Conflict
            lease.renew()
        elif stopping:
            if value["stop"] or value["status"] in ("completing", "final", *STOPPED):
                return flushed
            if not can_stop(state, value) or (action == "cancel" and state.get("phase") not in INVENTORY):
                raise Conflict
        elif action == "pause":
            if not can_pause(state, value):
                raise Conflict
        elif action == "resume":
            if not can_resume(state, value):
                raise Conflict
            pause_claim(blobs, state, value)
        else:
            if not can_archive(state, value, blobs=blobs) or (value["status"] != "review" and _claimed(blobs, state)):
                raise Conflict
            if value["archived"] == (action == "archive"):
                return flushed
        if revision != value["revision"]:
            raise Conflict
        event = dict(job=value["job"], action=action, actor=actor, key=key,
                     at=datetime.now(timezone.utc).isoformat(), revision=revision + 1)
        value.update(revision=event["revision"], audit=event)
        if stopping or action == "pause":
            _protect(blobs, state)
            _protect_legacy_children(blobs, state)
        if action == "release":
            event["reservation"] = claim
            value["release"] = event
        elif stopping:
            value.pop("pause", None)
            closed = (state["phase"] == "preview" and not value.get("confirmed")
                      and not value["pending"] and not _claimed(blobs, state))
            value.update(stop=event, status="cancelled" if closed else "stopping")
        elif action == "pause":
            queued = state["phase"] == "requested" and _claim_owner(blobs, state) is None
            value.update(status="pausing", pause=dict(event=event, queued=queued))
        elif action == "resume":
            del value["pause"]
            value["status"] = "open"
        else:
            value["archived"] = action == "archive"
            if value["archived"] and (phase := _idle_archive_phase(state, value)):
                value["archivePhase"] = phase
            elif value["archived"] and value["status"] == "review":
                value["archivePhase"] = "review"
            else:
                value.pop("archivePhase", None)
        return True

    if action == "release":
        from job_worker import control_properties
        parent = blobs.get_container_client("spmove-job-" + state["job"])
        try:
            with parent.acquire_lease(lease_duration=60) as lease:
                if control_state(control_properties(blobs, parent).metadata) != state:
                    raise Conflict
                value = _change(blobs, state, apply)
        except HttpResponseError as error:
            if error.status_code in (409, 412):
                raise Conflict from None
            raise
    else:
        value = _change(blobs, state, apply)
    return flush(blobs, state) if value["audit"] else value


def confirm(blobs, state: dict) -> dict:
    def apply(value):
        if state.get("phase") != "preview" or not can_stop(state, value):
            raise Conflict
        if value.get("confirmed"):
            if value["confirmed"] != state.get("versionmode"):
                raise Conflict
            return False
        value.update(confirmed=state["versionmode"], revision=value["revision"] + 1)
        return True
    return _change(blobs, state, apply)


def resume(blobs, state: dict) -> dict:
    """Called under the owner lease after checking the exact retained package evidence."""
    def apply(value):
        if (value["stop"] or value["archived"] or value.get("release") or value["status"] not in ("review", "open")
                or any(kind != "pipeline" for kind in value["pending"].values())):
            raise Conflict
        if value["status"] == "open":
            return False
        value.update(status="open", revision=value["revision"] + 1)
        return True
    return _change(blobs, state, apply)
