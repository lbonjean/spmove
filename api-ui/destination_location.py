"""Bind a copy to a native folder inside the verified destination drive."""
import re
from urllib.parse import quote, unquote

from selection_browse import identity, item_kind
from source_inventory import GRAPH, segment

FIELDS = "id,name,folder,file,root,parentReference,remoteItem,deleted,package"
BINDING = ("destfolder", "destpath")
_STAGING = re.compile(r"spmove-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", re.I)
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.I)


def reserved(name: str) -> bool:
    return name.casefold() == "forms" or bool(_STAGING.fullmatch(name))


def validate_name(value: str) -> str:
    """Accept a single SharePoint leaf, without trimming or joining user input."""
    if (not isinstance(value, str) or not value or value != value.strip()
            or value.endswith(".") or any(c in '"*:<>?/\\|' or ord(c) < 32 or ord(c) == 127 for c in value)
            or any(0xD800 <= ord(c) <= 0xDFFF for c in value)
            or len(value.encode("utf-16-le")) > 510 or value.startswith("~$")
            or value.casefold() in (".lock", "desktop.ini") or "_vti_" in value.casefold()
            or _DEVICE.fullmatch(value) or _STAGING.fullmatch(value)):
        raise ValueError("Gebruik één geldige SharePoint-naam zonder pad, eindpunt of spaties aan de rand.")
    return value


def validate(target: dict) -> dict:
    if (not isinstance(target, dict) or set(target) != {"id", "path"}
            or not isinstance(target["path"], str) or not 1 <= len(target["path"]) <= 400):
        raise ValueError("Kies de doelmap opnieuw.")
    identity(target["id"])
    parts = target["path"].split("/")
    if reserved(parts[0]):
        raise ValueError("Deze map is gereserveerd. Kies een andere doelmap.")
    for part in parts:
        validate_name(part)
    return target


def from_state(state: dict) -> dict | None:
    if not any(k in state for k in BINDING):
        return None
    encoded = state.get("destpath")
    if not isinstance(encoded, str):
        raise ValueError("De opgeslagen doelmap is ongeldig.")
    path = unquote(encoded, errors="strict")
    if quote(path, safe="") != encoded:
        raise ValueError("De opgeslagen doelmap is ongeldig.")
    return validate({"id": state.get("destfolder"), "path": path})


def binding(state: dict) -> dict:
    """Include the optional location in durable proofs. Root keys remain unchanged."""
    if from_state(state):
        return {key: state[key] for key in BINDING}
    return {}


def check_import(parent: dict, member: dict) -> None:
    """Check both the package's saved request and every member against the parent."""
    from document_import import ImportFailure
    if not isinstance(member, dict) or parent.get("copyflow") != member.get("copyflow"):
        raise ImportFailure("DestinationFolderChanged")
    if not ("destfolder" in parent or "destpath" in parent or "destfolder" in member or "destpath" in member):
        return
    if any(not parent.get(field) or parent[field] != member.get(field)
           for field in ("desttenant", "destsite", "destdrive", *BINDING)):
        raise ImportFailure("DestinationFolderChanged")


def item_base(drive: str, target: dict | None) -> str:
    base = GRAPH + "/drives/" + segment(drive)
    return base + ("/items/" + segment(target["id"]) if target else "/root")


def resolve(request, drive: str, target: dict | None) -> dict:
    """A path lookup must resolve to the original ID, even after a move or recreation."""
    url = item_base(drive, None)
    if target:
        path = validate(target)["path"]
        url += ":/" + "/".join(segment(part) for part in path.split("/"))
    row = request("destination-folder", url + "?$select=" + FIELDS)
    if (not isinstance(row, dict) or "package" in row or not isinstance(row.get("folder"), dict)
            or any(k in row for k in ("deleted", "remoteItem", "file"))):
        raise PermissionError
    identity(row.get("id"))
    if target:
        if (item_kind(row, drive) != "folder" or row["id"] != target["id"] or "root" in row
                or row.get("name") != path.rsplit("/", 1)[-1]):
            raise ValueError("De doelmap is gewijzigd. Kies de map opnieuw.")
    elif (row.get("parentReference") or {}).get("driveId", drive) != drive:
        raise PermissionError
    return row


def verify_input(destination, drive: str, data: dict) -> dict:
    if "target" not in data:
        return {}
    target = validate(data["target"])
    row = resolve(destination.request, drive, target)
    return dict(destfolder=row["id"], destpath=quote(target["path"], safe=""))


def _attached(job, target: dict) -> dict:
    from document_import import ImportFailure
    try:
        return resolve(job.request, job.state["destdrive"], target)
    except ImportFailure as error:
        if error.code != "HTTP404":
            raise
        # A disappeared anchor is never an absent destination document.
        raise ImportFailure("DestinationFolderChanged") from None
    except (ValueError, KeyError, PermissionError, TypeError):
        raise ImportFailure("DestinationFolderChanged") from None


def verify_job(job) -> dict | None:
    """Verify once per work unit, before reusing any recorded destination IDs."""
    from document_import import ImportFailure
    try:
        target = from_state(job.state)
    except (ValueError, KeyError, PermissionError, TypeError):
        raise ImportFailure("DestinationFolderChanged") from None
    if not target:
        return None
    job.verified_parents = {}
    row = _attached(job, target)
    job.verified_parents[""] = row["id"]
    return row


def verify_parent(job, relative: str, folder_id: str) -> None:
    """A saved child ID can outlive a move out of the selected tree.

    Recheck each distinct parent on first use in this delivery. The cache
    belongs to the in-memory worker only and is never part of a checkpoint.
    """
    from document_import import ImportFailure
    if "destfolder" not in vars(job).get("state", {}):
        return
    if not relative:
        if folder_id != job.state["destfolder"]:
            raise ImportFailure("DestinationFolderChanged")
        return
    checked = vars(job).setdefault("verified_parents", {})
    if relative in checked:
        if checked[relative] != folder_id:
            raise ImportFailure("DestinationFolderChanged")
        return
    path = from_state(job.state)["path"] + "/" + relative
    _attached(job, {"id": folder_id, "path": path})
    checked[relative] = folder_id
