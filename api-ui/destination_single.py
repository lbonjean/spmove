"""Publish one verified file into an explicitly chosen folder without replacement."""
from uuid import UUID

from destination_location import from_state, item_base, verify_job
from document_import import ImportFailure
from source_inventory import GRAPH, segment

FIELDS = "?$select=id,name,eTag,cTag,sharepointIds,parentReference,file,folder,remoteItem,deleted,package,size"


def _file(job, name):
    url = item_base(job.state["destdrive"], from_state(job.state)) + ":/" + segment(name)
    try:
        return job.request("destination-item", url + FIELDS)
    except ImportFailure as error:
        if error.code == "HTTP404":
            return None
        raise


def require_empty(job, name):
    if _file(job, name) is not None:
        raise ValueError("Dit bestand bestaat al in de gekozen doelmap. Kies een andere map.")


def _matches(item, intent, parent):
    try:
        ref = item["parentReference"]
        return (bool(item["id"]) and item["name"] == intent["name"] and bool(item["eTag"])
                and ref["driveId"] == intent["driveId"] and ref["id"] == parent
                and UUID(item["sharepointIds"]["listItemUniqueId"]) == UUID(intent["target"]["fileId"])
                and isinstance(item["file"], dict)
                and not any(k in item for k in ("deleted", "remoteItem", "folder", "package")))
    except (TypeError, KeyError, ValueError, AttributeError):
        return False


def locate(job, intent):
    """Recover a lost PATCH response only from the same immutable file at the requested parent."""
    if (job.state["destdrive"] != intent["driveId"] or job.state["destsite"] != intent["siteId"]
            or intent["name"] != job.state["file"] or intent["folderId"] == job.state["destfolder"]):
        raise ImportFailure("DestinationIdentityMismatch")
    verify_job(job)
    base = GRAPH + "/drives/" + segment(intent["driveId"]) + "/items/"
    url = base + segment(intent["folderId"]) + ":/" + segment(intent["name"])
    try:
        item = job.request("destination-item", url + FIELDS)
    except ImportFailure as error:
        if error.code != "HTTP404":
            raise
        item = _file(job, intent["name"])
        if not _matches(item, intent, job.state["destfolder"]):
            raise ImportFailure("DestinationIdentityMismatch") from None
        return item
    if not _matches(item, intent, intent["folderId"]):
        raise ImportFailure("StagedIdentityMismatch")
    return item


def publish(job, intent, staged):
    """Return no result on conflict. Never replace or silently rename a user file."""
    parent = verify_job(job)["id"]
    existing = _file(job, intent["name"])
    base = GRAPH + "/drives/" + segment(intent["driveId"]) + "/items/"
    if existing is None:
        if not _matches(staged, intent, intent["folderId"]):
            raise ImportFailure("DestinationIdentityMismatch")
        try:
            job.request("publish-new-file", base + segment(staged["id"]) + "?@microsoft.graph.conflictBehavior=fail",
                        {"parentReference": {"id": parent}, "name": intent["name"]},
                        method="PATCH", etag=staged["eTag"])
        except ImportFailure as error:
            if error.code in ("HTTP409", "HTTP412"):
                return None
            raise
        existing = _file(job, intent["name"])
    if existing is not None and existing.get("id") != staged["id"]:
        return None
    if (not _matches(existing, intent, parent) or existing["size"] != staged["size"]
            or not staged.get("cTag") or existing.get("cTag") != staged["cTag"]):
        raise ImportFailure("DestinationIdentityMismatch")
    verify_job(job)
    return existing
