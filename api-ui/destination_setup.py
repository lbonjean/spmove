"""Small, explicit, delegated operations on a verified destination site."""
import re
from uuid import UUID

from destination_location import reserved, resolve, validate, validate_name
from selection_browse import folder_page, identity, item_kind
from site_access import AccessError, sharepoint_url_key
from source_inventory import GRAPH, segment


class Unconfirmed(Exception):
    """The operator must read the destination again before choosing what to do."""


class AlreadyExists(Exception):
    """SharePoint rejected a conflicting creation."""


def check_request(command: str, data: dict) -> None:
    base = {"source", "destination"}
    if (not isinstance(data, dict) or command not in ("library", "folder", "folders")
            or any(not isinstance(data.get(k), str) or not 1 <= len(data[k]) <= 2048 for k in base)):
        raise ValueError("Controleer de bron- en doellink.")
    if command != "library":
        identity(data.get("destdrive"))
        base.add("destdrive")
        if "target" in data:
            validate(data["target"])
            base.add("target")
    if command == "folders":
        if "page" in data:
            if not isinstance(data["page"], str) or not re.fullmatch(r"[a-f0-9]{64}", data["page"]):
                raise ValueError("Open de doelmap opnieuw.")
            base.add("page")
    else:
        name = validate_name(data.get("name"))
        if "target" not in data and reserved(name):
            raise ValueError("Deze naam is gereserveerd. Kies een andere naam.")
        if len(data.get("target", {}).get("path", "") + "/" + name) > 400:
            raise ValueError("Het pad naar de doelmap is te lang.")
        base.add("name")
    if set(data) != base:
        raise ValueError("Ongeldige aanvraag voor de bestemming.")


def _create(destination, operation, url, body):
    # Repeating this request after a timeout could create another library.
    try:
        return destination.request(operation, url, body)
    except AccessError as error:
        if error.code == "HTTP409":
            raise AlreadyExists from None
        if error.code in ("HTTP401", "HTTP403", "HTTP429"):
            raise
        if error.code == "HTTP400":
            raise ValueError("SharePoint weigert deze naam. Controleer ook of die al bestaat.") from None
        raise Unconfirmed from None
    except (OSError, ValueError):
        raise Unconfirmed from None


def library(destination, site: dict, existing: list, data: dict) -> dict:
    if sharepoint_url_key(data["destination"]) != sharepoint_url_key(site["webUrl"]):
        raise ValueError("Gebruik de link van de doelsite om een bibliotheek aan te maken.")
    name = data["name"]
    if any(d["name"].casefold() == name.casefold() for d in existing):
        raise AlreadyExists
    url = GRAPH + "/sites/" + segment(site["id"]) + "/lists"
    result = _create(destination, "create-destination-library", url,
                     {"displayName": name, "list": {"template": "documentLibrary"}})
    try:
        # The list ID and the document drive ID are different. Resolve the
        # exact returned list, never a similarly named drive from another call.
        key = str(UUID(str(result["id"])))
        if result.get("displayName") != name:
            raise Unconfirmed
        drive = destination.request("created-library", url + "/" + key + "/drive?$select=id,name,webUrl,driveType")
        host, path = sharepoint_url_key(site["webUrl"])
        actual, child = sharepoint_url_key(drive["webUrl"])
        if (drive["driveType"] != "documentLibrary" or drive["name"] != name or actual != host
                or not child.startswith(path + "/") or any(d["id"] == drive["id"] for d in existing)):
            raise Unconfirmed
        return {"library": {"id": identity(drive["id"]), "name": name, "webUrl": drive["webUrl"]}}
    except (KeyError, TypeError, ValueError, OSError, AccessError):
        raise Unconfirmed from None


def folders(blobs, account, source, destination, sites, data: dict) -> dict:
    drive, target = data["destdrive"], data.get("target")
    parent = resolve(destination.request, drive, target)
    page = folder_page(blobs, account, source, destination, sites, drive,
                       parent["id"], data.get("page", ""), target=True)
    if not target:
        page["items"] = [row for row in page["items"] if not reserved(row["name"])]
    return page


def folder(destination, data: dict) -> dict:
    drive, target, name = data["destdrive"], data.get("target"), data["name"]
    parent = resolve(destination.request, drive, target)
    url = (GRAPH + "/drives/" + segment(drive) + "/items/" + segment(parent["id"])
           + "/children?@microsoft.graph.conflictBehavior=fail")
    created = _create(destination, "create-destination-folder", url, {"name": name, "folder": {}})
    try:
        if (item_kind(created, drive, parent["id"]) != "folder" or created["name"] != name
                or "package" in created or "root" in created or created["id"] == parent["id"]):
            raise Unconfirmed
        path = target["path"] + "/" + name if target else name
        chosen = validate({"id": created["id"], "path": path})
        resolve(destination.request, drive, chosen)
        return dict(target=chosen)
    except (KeyError, TypeError, ValueError, OSError, AccessError):
        raise Unconfirmed from None
