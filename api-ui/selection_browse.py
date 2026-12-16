"""A single delegated metadata page. Continuations stay in private storage."""
from hashlib import sha256
import json
import re
from time import time
from uuid import uuid4

from azure.core import MatchConditions
from azure.core.exceptions import ResourceModifiedError, ResourceNotFoundError

from library_inventory import component
from source_inventory import GRAPH, children_page, segment

PAGE_SIZE = 100
FIELDS = "id,name,file,folder,remoteItem,deleted,parentReference"


class PageExpired(Exception):
    """A consumed or expired cursor must be reopened at the first page."""


def identity(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_!.-]{1,256}", value) or value in (".", ".."):
        raise ValueError("Ongeldige bibliotheek of map.")
    return value


def validate_request(data: dict) -> None:
    required = {"source", "destination", "sourcedrive", "parent"}
    if (not isinstance(data, dict) or set(data) not in (required, required | {"page"})
            or any(not isinstance(data[k], str) or not 1 <= len(data[k]) <= 2048 for k in ("source", "destination"))
            or "page" in data and (not isinstance(data["page"], str)
                                   or not re.fullmatch(r"[a-f0-9]{64}", data["page"]) or data["parent"] is None)):
        raise ValueError("Ongeldig verzoek om een map te laden.")
    identity(data["sourcedrive"])
    if data["parent"] is not None:
        identity(data["parent"])


def item_kind(item: dict, drive: str, parent: str | None = None) -> str:
    """Accept only native items at the requested location."""
    ref = item.get("parentReference") or {}
    if (not isinstance(ref, dict) or ref.get("driveId") != drive
            or parent is not None and ref.get("id") != parent
            or "deleted" in item or "remoteItem" in item
            or ("folder" in item) == ("file" in item)):
        raise PermissionError
    kind = "folder" if "folder" in item else "file"
    if not isinstance(item[kind], dict):
        raise PermissionError
    return kind


def children(blobs, account, source, destination, sites, data: dict) -> dict:
    drive, parent = data["sourcedrive"], data["parent"]
    base = GRAPH + "/drives/" + segment(drive)
    if "page" not in data:
        path = "/root" if parent is None else "/items/" + segment(parent)
        folder = source.request("folder", base + path + "?$select=" + FIELDS)
        if item_kind(folder, drive) != "folder" or parent is not None and folder["id"] != parent:
            raise PermissionError
        parent = identity(folder["id"])
    return folder_page(blobs, account, source, destination, sites, drive, parent, data.get("page", ""))


def folder_page(blobs, account, source, destination, sites, drive, parent, handle, *, target=False):
    """Use one verified page with a private cursor per operator and direction."""
    root = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(parent) + "/children"
    fields = FIELDS + ",package" if target else FIELDS
    url = root + "?$select=" + fields + "&$top=" + str(PAGE_SIZE)
    context = [account.get("instance"), account.get("tenant"), account["id"], source.session, destination.session,
               [site["id"] for site in sites], drive, parent]
    if target:
        context.append("destination")
    binding = sha256(json.dumps(context).encode()).hexdigest()
    key = handle[:32] or uuid4().hex
    blob = blobs.get_blob_client("jobs", "selection-pages/" + key + ".json")
    seen = []
    options = dict(overwrite=False)
    if handle:
        try:
            previous = blob.download_blob()
            saved = json.loads(previous.readall())
        except (ResourceNotFoundError, ValueError):
            raise PageExpired from None
        if saved.get("nonce") != handle[32:] or saved.get("expires", 0) <= time():
            raise PageExpired
        if saved.get("binding") != binding:
            raise PermissionError
        url, seen = saved["next"], saved["seen"]
        options = dict(overwrite=True, etag=previous.properties.etag, match_condition=MatchConditions.IfNotModified)

    def checked(link):
        if not children_page(root, link) or len(link) > 16384:
            raise PageExpired
        digest = sha256(link.replace("%21", "!").encode()).hexdigest()
        if digest in seen:
            raise PageExpired
        return digest

    seen.append(checked(url))
    page = (destination if target else source).request("children", url)
    if not isinstance(page.get("value"), list) or len(page["value"]) > PAGE_SIZE:
        raise ValueError("De map kon niet veilig worden gelezen.")
    items, ids = [], {parent}
    for item in page["value"]:
        if target and ("folder" not in item or any(k in item for k in ("remoteItem", "deleted", "package"))):
            continue
        key_id = identity(item.get("id"))
        if key_id in ids:
            raise ValueError("De map is gewijzigd. Open de map opnieuw.")
        ids.add(key_id)
        kind = item_kind(item, drive, parent)
        row = dict(id=key_id, name=component(item["name"]), kind=kind)
        count = item[kind].get("childCount")
        if kind == "folder" and type(count) is int and count >= 0:
            row["childCount"] = count
        items.append(row)
    result = dict(parent=parent, items=items)
    record = {}
    if "@odata.nextLink" in page:
        checked(page["@odata.nextLink"])
        nonce = uuid4().hex
        record = dict(binding=binding, next=page["@odata.nextLink"], seen=seen, expires=time()+600, nonce=nonce)
        result["page"] = key + nonce
    # Rotate only after a successful read. A failed page can be retried, a
    # concurrent replay cannot return data, and the final link is erased.
    if handle or record:
        try:
            blob.upload_blob(json.dumps(record).encode(), **options)
        except ResourceModifiedError:
            raise PageExpired from None
    return result
