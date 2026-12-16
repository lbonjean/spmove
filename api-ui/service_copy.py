"""Publish new, service-confirmed files without post-import content verification."""
import destination_location
from document_import import ImportFailure
from source_inventory import GRAPH, segment
from staging_index import staged_by_name


def _matches(item, drive, parent, name, wanted, *, moved_id=None):
    if not isinstance(item, dict) or not item.get("id"):
        return False
    location = item.get("parentReference") or {}
    guid = (item.get("sharepointIds") or {}).get("listItemUniqueId")
    return (item.get("name") == name and location.get("id") == parent and location.get("driveId") == drive
            and (guid == wanted if not moved_id else item["id"] == moved_id and guid in (None, wanted))
            and all(item.get(k) is None for k in ("remoteItem", "folder", "package", "deleted", "malware")))


def place(job, child, row, progress, intent, existing):
    outcome = progress["outcomes"][row["id"]]
    if outcome.get("outcome"):
        return
    state = child.state
    if (state.get("serviceConfirmed") is not True or state.get("phase") != "verified"
            or state.get("parent") != job.job or state.get("sourceitem") != row["id"]
            or state.get("replacement") or outcome.get("previous")):
        outcome.update(outcome="indeterminate", reason="ImportConfirmationRequired")
        return

    drive = job.state["destdrive"]
    directory, _, name = row["path"].rpartition("/")
    parent = progress["folders"][directory]["id"]
    wanted = intent["target"]["fileId"]
    if not wanted or drive != intent["driveId"] or parent == intent["folderId"]:
        raise ImportFailure("StagedIdentityMismatch")
    destination_location.verify_parent(job, directory, parent)
    staged_size = None
    if existing is not None:
        # A previous delivery may have moved this exact item before losing its response.
        if not _matches(existing, drive, parent, name, wanted):
            outcome.update(outcome="conflicted", reason="DestinationChangedBeforePublish")
            return
    else:
        base = GRAPH + "/drives/" + segment(drive) + "/items/"
        try:
            staged = staged_by_name(child, intent) or job.request("read-staged-file", base + segment(intent["folderId"]) + ":/" +
                                 segment(intent["name"]) + "?$select=id,name,eTag,size,file,parentReference,"
                                 "sharepointIds,remoteItem,folder,package,deleted,malware,publication")
        except ImportFailure as error:
            if error.code != "HTTP404":
                raise
            outcome.update(outcome="indeterminate", reason="StagingUnconfirmed")
            return
        if (not _matches(staged, drive, intent["folderId"], intent["name"], wanted)
                or not isinstance(staged.get("file"), dict) or not staged.get("eTag")
                or (staged.get("publication") or {}).get("checkedOutBy")
                or (staged.get("publication") or {}).get("level") == "checkout"):
            outcome.update(outcome="indeterminate", reason="StagedIdentityMismatch")
            return
        staged_size = staged.get("size")
        try:
            moved = job.request("publish-new-file", base + segment(staged["id"]) +
                                "?@microsoft.graph.conflictBehavior=fail",
                                {"parentReference": {"id": parent}, "name": name},
                                method="PATCH", etag=staged["eTag"])
        except ImportFailure as error:
            if error.code in ("HTTP409", "HTTP412"):
                outcome.update(outcome="conflicted", reason="DestinationChangedBeforePublish")
                return
            outcome["failureStage"] = "publish-new-file"
            raise
        if _matches(moved, drive, parent, name, wanted, moved_id=staged["id"]):
            existing = moved
        else:
            # Only an incomplete acknowledgement needs a path lookup.
            existing = job.optional_item(row["path"])
            if not _matches(existing, drive, parent, name, wanted) or existing["id"] != staged["id"]:
                outcome.update(outcome="indeterminate", reason="UnconfirmedPublication")
                return

    final_size = existing.get("size")
    if any(type(n) is int and n != row["versions"][0]["bytes"] for n in (staged_size, final_size)):
        outcome["observation"] = dict(fields="bytes", staged=staged_size, destination=final_size)
    outcome.update(outcome="created", contentverified="service", written=sum(v["bytes"] for v in row["versions"]))
    if state.get("lastInPackage", True):
        from staging_allocation import release_empty
        warning = release_empty(job, drive, intent["folderId"])
        if warning:
            progress["warnings"][row["id"] + ":staging"] = warning
