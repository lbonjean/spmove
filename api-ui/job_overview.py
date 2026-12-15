"""Refresh private projections on creation, parent saves, decisions and timer repair."""
from json import JSONDecodeError
import logging
from threading import Lock
from time import monotonic, time

from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceNotFoundError

import job_control
import job_index
from job_listing import list_jobs


_recent = {}
_gate = Lock()


def authorize(blobs, account, policy, key, *, supervision=False):
    """Index data is never evidence of authority or the current lifecycle decision."""
    from job_worker import control_properties
    job = job_index.identifier(key)
    if not job or any(account[k] != v or policy[k] != v for k, v in job_index.installation().items()):
        raise PermissionError
    try:
        container = blobs.get_container_client("spmove-job-" + job)
        props = control_properties(blobs, container)
        state = job_control.control_state(props.metadata)
        if (state.get("job") != job or not job_index.belongs(state, policy)
                or state["submitter"].lower() != account["id"] and not (supervision and account["administrator"])):
            raise PermissionError
        decision = job_control.load(blobs, state)
    except (ResourceNotFoundError, job_control.Unavailable):
        raise PermissionError from None
    return state, decision


def _sample(job, phase):
    """Coalesce adjacent saves before reading storage, including across timer deliveries."""
    now = monotonic()
    with _gate:
        previous, stamp = _recent.get(job, (None, 0))
        if phase == previous and now - stamp < 15:
            return False
        if len(_recent) >= 1024:
            _recent.clear()
        _recent[job] = phase, now
    return True


def publish_progress(blobs, props, *, force=False):
    """A failed secondary index cannot turn a successful import into a failed transfer."""
    try:
        state = job_control.control_state(props.metadata)
        if (state.get("parent") or state.get("kind") == "library-document"
                or not state.get("submitter") or not job_index.identifier(state.get("job"))):
            return
        if not force and not _sample(state["job"], state["phase"]):
            return
        policy = job_index.installation()
        if not state.get("desttenant"):
            policy = job_index.policy_for(blobs)
        if not job_index.belongs(state, policy):
            return
        control = job_control.load(blobs, state)
        job_index.persist(blobs, props, state, control, progress=not force)
    except Exception:
        logging.warning("The dispatcher will repair a missing parent summary.")


def refresh_job(blobs, job):
    from job_worker import control_properties
    try:
        props = control_properties(blobs, blobs.get_container_client("spmove-job-" + job))
        publish_progress(blobs, props, force=True)
    except AzureError:
        logging.warning("The dispatcher will refresh the parent summary.")


def create_job(blobs, state):
    job_control.initialize(blobs, state)
    blobs.create_container("spmove-job-" + state["job"], metadata=job_control.control_record(state))
    refresh_job(blobs, state["job"])


def _unchanged(props, indexed, decision):
    if indexed is None or decision is None:
        return False
    saved = indexed.metadata
    if saved.get("archivepolicy") != "2" and (saved.get("phase") == "preview" or
            (saved.get("phase") == "completed" and saved.get("status") == "review")):
        return False
    return (saved.get("payload") and saved.get("parentetag") == str(props.etag).strip('"')
            and decision.get("audit") == "done"
            and all(decision.get(k) == saved.get(k) for k in ("revision", "status", "outstanding")))


def _drop_projection(blobs, row):
    """Remove only a derived entry whose parent no longer proves this owner."""
    try:
        blobs.get_blob_client("jobs", row.name).delete_blob(
            etag=row.etag, match_condition=MatchConditions.IfNotModified)
    except ResourceNotFoundError:
        pass


def _repair(blobs, rows, policy, entries, controls):
    """Never infer historical owners from mail or require them to still be enrolled."""
    repaired = excluded = 0
    for props in rows:
        meta = props.metadata
        if meta.get("parent") or meta.get("kind") == "library-document":
            continue
        job = job_index.identifier(meta.get("job"))
        if not job or props.name != "spmove-job-" + job:
            excluded += 1
            continue
        row = None
        try:
            state = job_control.control_state(meta)
            if not job_index.belongs(state, policy):
                excluded += 1
                continue
            name = job_index.path(policy, state["submitter"].lower(), job)
            row = entries.pop(name, None)
            if row is not None:
                try:
                    job_index.decode(row, policy)
                except job_index.Unavailable:
                    # Corrupt metadata must not mask a later decision or
                    # prevent the entire installation from refreshing.
                    _drop_projection(blobs, row)
                    row = None
            if _unchanged(props, row, controls.get(job)):
                continue
            control = job_control.initialize(blobs, state)
            if job_index.persist(blobs, props, state, control):
                repaired += 1
        except job_control.Unavailable:
            # An ambiguous job must stay out of both views and remain blocked.
            excluded += 1
            if row is not None:
                _drop_projection(blobs, row)
    for entry in entries.values():
        _drop_projection(blobs, entry)
    return dict(repaired=repaired, excluded=excluded)


def reconcile(blobs, rows, *, controls=None):
    """Use the timer's single container listing. Read derived keys before the lazy listing."""
    policy = job_index.policy_for(blobs)
    started = int(time())
    entries = {row.name: row for row in job_index.pages(blobs, job_index.prefix(policy))}
    folder = job_control.CONTROL_PREFIX
    if controls is None:
        controls = {}
    controls.update((row.name[len(folder):-5], row.metadata) for row in job_index.pages(blobs, folder)
                    if row.name.endswith(".json"))
    totals = _repair(blobs, rows, policy, entries, controls)
    job_index.mark_ready(blobs, policy, started)
    return totals


def dispatch(blobs):
    """Keep normal work dispatch independent of a failed or unavailable read model."""
    from job_worker import should_dispatch
    pending, controls = [], {}

    def consider(row):
        try:
            decision = controls.get(row.metadata.get("job"))
            if should_dispatch(blobs, row.metadata, decision=decision):
                pending.append(row.metadata["job"])
        except AzureError:
            logging.warning("A job could not be checked and will be considered at the next dispatch.")

    def parents():
        for row in blobs.list_containers(name_starts_with="spmove-job-", include_metadata=True):
            if not row.metadata:
                continue
            if row.metadata.get("kind") != "library-document" and not row.metadata.get("parent"):
                yield row
            consider(row)

    rows = parents()
    try:
        reconcile(blobs, rows, controls=controls)
    except (AzureError, job_index.Unavailable, job_control.Unavailable, JSONDecodeError, KeyError, ValueError):
        logging.warning("Job overview repair incomplete. Retaining last successful refresh time.")
        for _ in rows:
            pass
    return pending
