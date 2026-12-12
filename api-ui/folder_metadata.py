"""Best-effort folder fields. Attribute failures never authorize overwriting existing values."""
import urllib.error
from source_inventory import GRAPH, segment
from library_inventory import pages
from trial_import import TrialError

TYPES = ("text", "number", "currency", "boolean", "dateTime", "choice")


def warning(warnings, path, attribute, operation, code):
    warnings[path + ":" + attribute + ":" + operation] = {
        "path":path, "attribute":attribute, "operation":operation, "reason":code}


def schema(graph, site, drive):
    listing = graph.metadata(GRAPH + "/drives/" + segment(drive) + "/list?$select=id")
    columns = pages(graph, GRAPH + "/sites/" + segment(site) + "/lists/" + segment(listing["id"]) + "/columns")
    return {col["name"]:col for col in columns}


def snapshot(graph, drive, folder, columns, warnings):
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(folder["id"]) + "/listItem/fields"
    try:
        fields = graph.metadata(url)
    except (urllib.error.URLError, TrialError, ValueError):
        warning(warnings, folder["path"], "*", "read", "FolderFieldsUnavailable")
        return {}
    # Hidden folder color is not reliably returned with the default field set.
    try:
        color = graph.metadata(url + "?$select=_ColorHex")
        if "_ColorHex" not in color:
            raise ValueError
        fields["_ColorHex"] = color["_ColorHex"]
    except (urllib.error.URLError, TrialError, ValueError):
        warning(warnings, folder["path"], "_ColorHex", "read", "FolderColorUnavailable")
    values = {}
    for name, value in fields.items():
        column = columns.get(name)
        if not column or column.get("readOnly"):
            continue
        kind = next((kind for kind in TYPES if kind in column), None)
        if kind is None:
            warning(warnings, folder["path"], name, "map", "UnsupportedFieldType")
        else:
            values[name] = {"type":kind, "schema":column.get("id"), "value":value}
    if "_ColorHex" in fields and "_ColorHex" not in values:
        warning(warnings, folder["path"], "_ColorHex", "map", "FolderColorSchemaUnavailable")
    return values


def apply(trial, drive, folder, target, columns, warnings):
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(target["id"]) + "/listItem"
    item = None
    for name, attribute in folder.get("attributes", {}).items():
        column = columns.get(name)
        if not column or column.get("readOnly") or attribute["type"] not in column:
            warning(warnings, folder["path"], name, "map", "DestinationFieldIncompatible")
            continue
        try:
            if item is None:
                item = trial.request("folder-field-read", url + "?$expand=fields")
            fields = item.get("fields", {})
            if name not in fields:
                fields = trial.request("folder-field-value", url + "/fields?$select=" + segment(name))
            if name not in fields:
                raise TrialError("FolderFieldValueUnavailable")
            if fields[name] == attribute["value"]:
                continue
            if not target["created"]:
                warning(warnings, folder["path"], name, "compare", "ExistingFolderAttributeConflict")
                continue
            etag = item.get("eTag") or item.get("@odata.etag")
            if not etag:
                raise TrialError("FolderETagUnavailable")
            item = None  # The next field must use a fresh ETag after a write attempt.
            trial.request("folder-field-write", url + "/fields", {name:attribute["value"]}, method="PATCH", etag=etag)
            found = trial.request("folder-field-readback", url + "/fields?$select=" + segment(name))
            if name not in found or found[name] != attribute["value"]:
                raise TrialError("FolderFieldVerificationMismatch")
        except TrialError as error:
            warning(warnings, folder["path"], name, "write-or-verify", error.code)
