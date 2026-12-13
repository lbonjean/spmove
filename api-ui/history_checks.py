"""Verify unchanged single-version neighbours in a full history pass."""
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from threading import local
from time import monotonic
from urllib.error import HTTPError

from library_inventory import compatible
import replacement
from source_inventory import GRAPH, segment, transfer_opener
from staging_names import notebook
from trial_import import TrialError


def source_matches(job, source, row):
    """Always finish a skip with a fresh source observation."""
    url = (GRAPH + "/drives/" + segment(job.state["sourcedrive"]) + "/items/"
           + segment(row["id"]) + "?$select=id,eTag")
    pressure = getattr(source, "pressure", None)
    reads = vars(pressure).get("source_reads") if pressure else None
    item = reads.metadata(source, url) if reads else source.metadata(url)
    return bool(row.get("etag") and item.get("id") == row["id"] and item.get("eTag") == row["etag"])


def candidates(progress, rows, settings):
    """Preserve order and stay within the already prepared folder prefix."""
    paths = set()
    keys = set()
    cursor = progress["sync"]
    closed = cursor.get("exclusions", {}).get("items", {})
    for row in rows[:48]:
        key, path = row["id"], row["path"]
        parent, _, name = path.rpartition("/")
        folder = progress["folders"].get(parent, {})
        revisions = row.get("versions", [])
        if (key in keys or key in progress["outcomes"] or key in closed or key in cursor.get("closedIds", {})
                or not row.get("etag") or row.get("workid") != str(cursor["page"]) + "/" + key
                or row.get("serial") or row.get("omission") or row.get("deltaparent")
                or len(revisions) != 1 or revisions[0].get("label") != "1.0"
                or type(revisions[0].get("bytes")) is not int or not 0 <= revisions[0]["bytes"] <= 100_000_000
                or path.casefold() in paths or notebook(name.casefold())
                or not folder.get("id") or folder.get("blocked") or not compatible([row], settings, "history")):
            break
        paths.add(path.casefold())
        keys.add(key)
        yield row


def skip_prefix(job, progress, rows, settings, source, deadline):
    """Only the leased owner records skips. Never parallelize a replacement or import."""
    pressure = getattr(getattr(job, "guard", None), "pressure", None)
    if (job.state.get("sync") != "history" or job.state.get("versionmode") != "history"
            or progress["sync"].get("mode") != "history" or not progress.get("inline")
            or "pipeline" in progress or "package" in progress or job.state.get("limited")
            or vars(job).get("transfer_limits", {}).get("trustImport") is not True
            or not pressure or getattr(source, "pressure", None) is not pressure
            or not all(vars(pressure).get(k) for k in ("destination_reads", "source_reads"))
            or pressure.low or pressure.status or monotonic() >= deadline):
        return False
    group = list(candidates(progress, rows, settings))
    if len(group) < 3:
        return False
    thread = local()

    def unchanged(row):
        if not hasattr(thread, "reader"):
            reader = thread.reader = copy(job)
            reader.state = dict(job.state)
            reader.http = transfer_opener()
        reader = thread.reader
        outcome = {}
        try:
            existing = reader.optional_item(row["path"])
            parent, _, name = row["path"].rpartition("/")
            ref = (existing or {}).get("parentReference") or {}
            if (not existing or existing.get("name") != name or not isinstance(existing.get("file"), dict)
                    or any(k in existing for k in ("remoteItem", "folder", "package", "deleted"))
                    or existing.get("size") != row["versions"][0]["bytes"]
                    or ref.get("driveId") != reader.state["destdrive"] or ref.get("id") != progress["folders"][parent]["id"]):
                return False
            replacement.classify(reader, row, existing, outcome)
            return (outcome.get("outcome") == "skipped" and not outcome.get("previous")
                    and source_matches(reader, source, row))
        except HTTPError as error:
            if error.code not in (400, 403, 404):
                raise
            error.close()
            return False
        except TrialError as error:
            if error.code not in ("HTTP400", "HTTP403", "HTTP404", "DestinationParentMismatch"):
                raise
            return False

    accepted = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for offset in range(0, len(group), 3):
            if pressure.low or pressure.status or monotonic() >= deadline:
                break
            job.guard()
            wave = group[offset:offset+3]
            verified = list(pool.map(unchanged, wave))
            pressure.check()
            for row, same in zip(wave, verified, strict=True):
                if not same:
                    break
                accepted.append(row["id"])
            if not all(verified):
                break
    job.guard()
    for key in accepted:
        progress["outcomes"][key] = dict(outcome="skipped", reason="")
    return bool(accepted)
