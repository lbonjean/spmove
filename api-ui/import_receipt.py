"""Bound an advisory metadata difference to a successful SharePoint import."""
from uuid import UUID

from import_clock import bounded_counter

DOCUMENT_COUNT = "FilesCreatedIrrespectiveOfVersions"


# Only observed differences can be advisory. Missing reads, access errors,
# malformed evidence and a change of identity always require a separate outcome.
ADVISORY = frozenset({"bytes", "utc", "authorId", "missing", "unexpected", "duplicate", "count"})


def enabled(state):
    return (state.get("trustImport") is True and state.get("filelog") == "1"
            and state.get("sync") in ("current", "history", "changes")
            and state.get("kind") == "library-document" and bool(state.get("parent"))
            and not state.get("partial") and not state.get("replacement"))


def end_counts(end: dict) -> dict:
    """Keep only bounded counters from the existing poll. Omit messages and links."""
    return {key: bounded_counter(end[key], 2**31 - 1)
            for key in ("FilesCreated", DOCUMENT_COUNT, "TotalErrors", "TotalWarnings") if key in end}


def none_created(counts):
    """Only attribute a package error to all members if no file was created."""
    return counts.get("FilesCreated") == 0 and counts.get(DOCUMENT_COUNT, 0) == 0


def _counts_match(state, end, members):
    # Older receipts may omit one or both counts. Keep their original rules.
    if not state.get("copyflow") or DOCUMENT_COUNT not in end:
        created = end.get("FilesCreated")
        return "FilesCreated" not in end or (type(created) in (int, str) and str(created) == str(members))

    # Versioned imports can report more creations than distinct files.
    counts = end_counts(end)
    if counts[DOCUMENT_COUNT] != members:
        return False
    created = counts.get("FilesCreated", members)
    return created == members or (created is not None and created > members and state.get("versionmode") == "history")


def confirmed(state, end, clock, members):
    """Require one matched JobEnd with zero errors. No implicit success from missing counters."""
    if (not enabled(state) or not state.get("importid") or not end.get("JobId")
            or state.get("serviceerror") or state.get("error") or clock.get("ambiguous")
            or clock.get("notices", {}).get("unbound")):
        return False
    errors = end.get("TotalErrors")
    if type(errors) not in (int, str) or str(errors) != "0":
        return False
    if not _counts_match(state, end, members):
        return False
    try:
        return UUID(str(end["JobId"])) == UUID(str(state["importid"]))
    except ValueError:
        return False


def safe_file(item):
    publication = item.get("publication") or {}
    return (isinstance(item.get("file"), dict) and isinstance(publication, dict)
            and not publication.get("checkedOutBy") and publication.get("level") != "checkout"
            and all(item.get(k) is None for k in ("remoteItem", "folder", "package", "deleted", "malware"))
            and all(isinstance(item.get(k), str) and item[k].strip() for k in ("id", "eTag", "cTag"))
            and type(item.get("size")) is int and 0 <= item["size"] < 2**63)


def staging_file(item, intent):
    """Match the named staging location as well as the immutable SharePoint ID."""
    location = item.get("parentReference")
    return (safe_file(item) and isinstance(location, dict) and location.get("id") == intent["folderId"]
            and location.get("driveId") == intent["driveId"] and item.get("name") == intent["name"]
            and (item.get("sharepointIds") or {}).get("listItemUniqueId") == intent["target"]["fileId"])


def stage_size(state, expected):
    if enabled(state) and state.get("serviceConfirmed") is True and state.get("fields") == "bytes":
        size = state.get("stagedbytes")
        if isinstance(size, str) and size.isascii() and size.isdecimal() and len(size) <= 19:
            return int(size)
        return None
    return expected


def observation(job, child, row, intent, progress, staged, existing, after, verified):
    """Accept an advisory only for a new file, on stable staging and final observations."""
    state = child.state
    if not enabled(state) or state.get("serviceConfirmed") is not True:
        return
    fields = set()
    if state.get("fields"):
        fields.update(state["fields"].split(","))
    if not verified:
        difference = vars(child).get("metadata_fields")
        if not difference or not vars(child).get("metadata_observed"):
            return
        fields.update(difference.split(","))
    result = progress["outcomes"][row["id"]]
    if (not fields or not fields <= ADVISORY or result.get("previous") or result.get("rechecked")
            or result.get("retrying") or state.get("sourceitem") != row["id"] or state.get("parent") != job.job
            or state.get("sourceetag") != row["etag"] or job.state.get("filelog") != "1"
            or intent.get("driveId") != job.state["destdrive"] or not existing or not after):
        return
    if staged is not None and (not staging_file(staged, intent) or staged["id"] != state.get("stagedid")
            or staged["eTag"] != state.get("destinationetag") or staged["cTag"] != state.get("stagedctag")
            or staged["size"] != stage_size(state, row["versions"][0]["bytes"])):
        return
    folder, _, name = row["path"].rpartition("/")
    parent = progress["folders"][folder]["id"]
    for item in (existing, after):
        location = item.get("parentReference") or {}
        if (not safe_file(item) or item["id"] != state.get("stagedid") or item.get("name") != name
                or location.get("id") != parent or location.get("driveId") != job.state["destdrive"]
                or item["eTag"] != existing["eTag"] or item["cTag"] != existing["cTag"]
                or item["size"] != existing["size"]):
            return
    if (after.get("sharepointIds") or {}).get("listItemUniqueId") != intent["target"]["fileId"]:
        return
    return dict(fields=",".join(sorted(fields)), staged=stage_size(state, row["versions"][0]["bytes"]),
                destination=after["size"])
