"""Project new library outcomes into an authorized file log without blocking a transfer."""
from hashlib import sha256
from itertools import islice
import json
import logging
import os
import re
from time import monotonic, time

from azure.core import MatchConditions
from azure.core.exceptions import ResourceNotFoundError
from azure.data.tables import TableClient, UpdateMode

import failure_index
import job_control
import job_index
from job_summary import file_log_stamp, relative_path as _path
from library_job import LibraryJob, read_progress


TABLE = "SpmoveFileLog"
PAGE_SIZE = 50
BATCH_SIZE = 100
REASONS = failure_index.ISSUE_CODES | {
    "MetadataDifference", "SourceItemForbidden", "SourceRevisionUnavailable", "SourceItemNotFound",
    "StagedItemNotFound", "StagedMetadataMismatch", "StagedIdentityMismatch", "VerifiedStagingChanged",
    "StagedSectionCheckedOut", "StagedSectionFlagged", "UnstableRevisionRead", "UnstableStagingRead",
    "ImportConfirmationRequired", "UnconfirmedPublication", "StagingUnconfirmed", "ChildImportUncertain",
    "BackupMoveUncertain", "PackageImportFailed", "DestinationIdentityMismatch", "ValueError",
    "HTTP400", "HTTP401", "HTTP408", "HTTP429", "HTTP503", "HTTP500", "HTTP502", "HTTP504", "TimeoutError",
}
FIELDS = {"bytes", "utc", "authorId", "missing", "unexpected", "duplicate", "count", "sha256", "version-label",
          "version-author", "version-time", "version-size", "version-list", "invalidSize", "missingETag",
          "path-missing", "path-item", "etag", "path-guid", "identity"}
KINDS = {"created", "failed", "conflicted", "indeterminate"}


def client(credential):
    account = os.environ["AzureWebJobsStorage__accountName"]
    return TableClient(f"https://{account}.table.core.windows.net", TABLE, credential=credential,
                       retry_total=1, connection_timeout=4, read_timeout=8, logging_enable=False)


def _bytes(value):
    if type(value) is int and 0 <= value < 2**63:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value) and int(value) < 2**63:
        return str(int(value))
    return ""


def _fields(value):
    return ",".join(sorted(FIELDS.intersection(value.split(",")))) if isinstance(value, str) else ""


def entry(job, row, result):
    kind = result.get("outcome")
    note = result.get("observation") or {}
    if (kind not in KINDS or kind == "created" and not note or result.get("reason") == "PreviouslyClosed"
            or not isinstance(row.get("id"), str) or not row["id"]):
        return None
    state = result.get("import", {})
    reason = "MetadataDifference" if kind == "created" else result.get("reason")
    versions = row.get("versions") or []
    return dict(PartitionKey=job, RowKey=sha256(row["id"].encode()).hexdigest(),
                Path=_path(row.get("path")), Outcome=kind, Reason=reason if reason in REASONS else "Other",
                Fields=_fields(note.get("fields") or state.get("fields")),
                ExpectedBytes=_bytes(versions[0].get("bytes")) if versions else "",
                StagedBytes=_bytes(note.get("staged", state.get("stagedbytes"))),
                DestinationBytes=_bytes(note.get("destination")))


def _receipt_name(scope, job=""):
    return f'file-log/v1/{scope["instance"]}/{scope["tenant"]}/{job}'


def _load(blobs, key):
    raw = blobs.get_blob_client("jobs", key).download_blob().readall()
    return json.loads(raw)


def _caught_up(cursor, outcomes, summary):
    """The parent can report package counts before it merges the corresponding rows."""
    if not cursor or "failed" not in cursor:
        return True
    for name in ("failed", "conflicted", "reported"):
        expected = int(summary.get(name) or 0) - cursor.get(name, 0)
        if expected > 0:
            actual = sum(bool(o.get("observation")) if name == "reported" else o.get("outcome") == name
                         for o in outcomes.values())
            if actual < expected:
                return False
    return True


def _current(blobs, state, progress, item):
    """Read the bounded active window only when the job reports an outstanding issue.

    A paused or stopped job can retain finished members in its package journals
    indefinitely. Use the same assignment checks as settlement, without taking
    a lease, creating a record, contacting SharePoint or sending notifications.
    """
    from job_stop import current_assignment
    from pipeline_buffer import MAX_PACKAGES
    import pipeline_store
    from pipeline_worker import bound

    outcomes = dict(progress.get("outcomes", {}))
    cursor = progress.get("sync")
    if _caught_up(cursor, outcomes, item):
        return outcomes, True
    groups = progress.get("pipeline", [])
    if not groups or len(groups) > MAX_PACKAGES:
        return outcomes, False
    parent = LibraryJob(dict(state, versionmode=cursor["mode"]), blobs, None)
    for group in groups:
        key = group["child"]
        try:
            data = pipeline_store.read(pipeline_store.record(blobs, parent.job, key))
        except ResourceNotFoundError:
            continue
        if data.get("step") == "fallback":
            continue
        if (not bound(parent, data, key) or not current_assignment(parent, data, progress)
                or set(outcomes).intersection(group["ids"])):
            raise ValueError("Invalid log assignment")
        outcomes.update(data["local"]["outcomes"])
        if _caught_up(cursor, outcomes, item):
            return outcomes, True
    return outcomes, False


def _outcomes(blobs, job, progress, start):
    """Read only the new parent's own evidence. A bounded scan can resume after an outage."""
    cursor = progress.get("sync")
    if cursor:
        end = cursor["page"]
        review = cursor.get("review", {})
        complete = not review.get("incomplete") and review.get("next") == end
        pages = (index for index in (review["pages"] if complete else range(start, end))
                 if start <= index < end)
        for index in islice(pages, 4):
            data = _load(blobs, f"{job}/sync/results/{index}.json")
            yield index + 1, data["documents"], data["outcomes"]
        following = next(pages, None)
        yield following if following is not None else end, [], {}
        if following is not None:
            return
        rows = progress.get("batch", {}).get("documents", [])
    elif "copy" in progress:
        index = _load(blobs, job + "/library-inventory.json")
        end, size = progress["copy"]["documents"], index["pageSize"]
        for offset in islice(range(start, end, size), 16):
            data = _load(blobs, f"{job}/results/documents/{offset}.json")
            rows = _load(blobs, f"{job}/inventory/documents/{offset}.json")["rows"]
            yield min(offset + size, end), rows, data["outcomes"]
        if end >= index["documents"]:
            return
        rows = _load(blobs, f"{job}/inventory/documents/{end}.json")["rows"]
    else:
        rows = progress.get("documents", {}).values()
    yield None, rows, progress.get("outcomes", {})


def project(blobs, table, scope, item):
    """One bounded delivery. The job cursor and its queue messages are never modified."""
    from job_worker import control_properties
    key, stamp = item["job"], file_log_stamp(item)
    if not stamp or item.get("fileLog") is not True:
        return
    props = control_properties(blobs, blobs.get_container_client("spmove-job-" + key))
    state = job_control.control_state(props.metadata)
    if (state.get("job") != key or state.get("kind") != "library" or state.get("filelog") != "1"
            or state.get("instance") != scope["instance"] or state.get("desttenant") != scope["tenant"]
            or state.get("submitter") != item["submitter"] or not job_index.belongs(state, scope)):
        return
    marker = blobs.get_blob_client("jobs", _receipt_name(scope, key))
    try:
        saved = marker.download_blob()
        memo = json.loads(saved.readall())
        options = dict(overwrite=True, etag=saved.properties.etag, match_condition=MatchConditions.IfNotModified)
    except ResourceNotFoundError:
        memo, options = dict(next=0, active={}), dict(overwrite=False)
    progress, tag = read_progress(blobs, key)
    if tag is None:
        return
    end = progress.get("sync", {}).get("page", progress.get("copy", {}).get("documents", 0))
    changes, active = {}, {}
    caught_up = True
    previous = memo["active"]
    for position, rows, outcomes in _outcomes(blobs, key, progress, memo["next"]):
        if position is None and progress.get("sync"):
            outcomes, caught_up = _current(blobs, state, progress, item)
        for row in rows:
            outcome = outcomes.get(row["id"], {})
            record = entry(key, row, outcome)
            if not record:
                continue
            row_key = record["RowKey"]
            digest = sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
            if position is None:
                active[row_key] = digest
            if previous.get(row_key) != digest or row_key in changes:
                changes[row_key] = record
        if position is not None:
            memo["next"] = position
    # A replay after a lost response overwrites the same sparse rows. The
    # auxiliary marker advances only when every transaction has succeeded.
    operations = [("upsert", row, {"mode": UpdateMode.REPLACE}) for row in changes.values()]
    for offset in range(0, len(operations), BATCH_SIZE):
        table.submit_transaction(operations[offset:offset + BATCH_SIZE])
    complete = memo["next"] >= end
    memo["active"] = active if complete else previous | active
    marker.upload_blob(json.dumps(memo, separators=(",", ":")).encode(),
                       metadata={"stamp":stamp if complete and caught_up else "pending"}, **options)


def synchronize(blobs, credential):
    """Project changed jobs independently of the queue dispatcher and the browser."""
    scope = job_index.installation()
    stamps, pending = None, []
    for summary in job_index.pages(blobs, job_index.prefix(scope)):
        stamp = summary.metadata.get("filelogstamp")
        if not stamp:
            continue
        if stamps is None:
            stamps = {row.name.rsplit("/", 1)[-1]: row.metadata.get("stamp")
                      for row in job_index.pages(blobs, _receipt_name(scope))}
        if stamps.get(summary.name.rsplit("/", 1)[-1]) != stamp:
            pending.append(summary)
    if not pending:
        return
    # Rotate first priority on each timer tick. A single slow or unavailable
    # partition must not hide another operator's log on every delivery.
    start = int(time() // 30) % len(pending)
    deadline = monotonic() + 22
    with client(credential) as table:
        for offset in range(len(pending)):
            summary = pending[(start + offset) % len(pending)]
            try:
                item = job_index.decode(summary, scope)
                if item.get("fileLog") and file_log_stamp(item) == summary.metadata["filelogstamp"]:
                    project(blobs, table, scope, item)
            except Exception:
                # The next delivery can reconstruct the row from the private
                # result. Never write provider messages or paths to telemetry.
                logging.warning("A file log projection was deferred.")
            if monotonic() >= deadline:
                return


def read_page(blobs, credential, state, data):
    """Caller must authorize the actual parent, tenant and viewer for this read."""
    key = job_index.identifier(state.get("job"))
    scope = job_index.installation()
    if (not key or data.get("job") != key or state.get("kind") != "library" or state.get("filelog") != "1"
            or state.get("parent") or state.get("instance") != scope["instance"]
            or state.get("desttenant") != scope["tenant"]):
        raise PermissionError
    start = data.get("after", "")
    if set(data) - {"job", "after"} or not isinstance(start, str) or start and not re.fullmatch("[a-f0-9]{64}", start):
        raise ValueError("Ongeldige logboekpagina.")
    pending = False
    if stamp := file_log_stamp(state):
        try:
            props = blobs.get_blob_client("jobs", _receipt_name(scope, key)).get_blob_properties()
            pending = props.metadata.get("stamp") != stamp
        except ResourceNotFoundError:
            pending = True
    with client(credential) as table:
        records = table.query_entities("PartitionKey eq @job and RowKey gt @after",
                                       parameters={"job":key, "after":start}, results_per_page=PAGE_SIZE + 1)
        values = list(islice(records, PAGE_SIZE + 1))
    output = []
    for row in values[:PAGE_SIZE]:
        if (row["PartitionKey"] != key or not re.fullmatch("[a-f0-9]{64}", row["RowKey"])
                or row["RowKey"] <= start or row.get("Outcome") not in KINDS):
            raise PermissionError
        output.append(dict(path=_path(row.get("Path")), outcome=row["Outcome"],
                           reason=row["Reason"] if row.get("Reason") in REASONS else "Other",
                           fields=_fields(row.get("Fields")), expected=_bytes(row.get("ExpectedBytes")),
                           staged=_bytes(row.get("StagedBytes")), destination=_bytes(row.get("DestinationBytes"))))
    return dict(job=key, rows=output, pending=pending, after=values[PAGE_SIZE-1]["RowKey"] if len(values)>PAGE_SIZE else None)
