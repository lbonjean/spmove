"""Best-effort folder fields. Attribute failures never authorize overwriting existing values."""
import urllib.error
from source_inventory import GRAPH, segment
from library_inventory import pages
from document_import import ImportFailure

TYPES = ("text", "number", "currency", "boolean", "dateTime", "choice")


def warning(warnings, path, attribute, operation, code):
    warnings[path + ":" + attribute + ":" + operation] = {
        "path":path, "attribute":attribute, "operation":operation, "reason":code}


def schema(graph, site, drive):
    listing = graph.metadata(GRAPH + "/drives/" + segment(drive) + "/list?$select=id")
    url = GRAPH + "/sites/" + segment(site) + "/lists/" + segment(listing["id"]) + "/columns"
    # Selecting hidden makes Graph include hidden column definitions. Only
    # folder color may extend the ordinary set of transferable fields.
    columns = {col["name"]:col for col in pages(graph,url)}
    if "_ColorHex" in columns:
        return columns
    try:
        for col in pages(graph,url+"?$select=id,name,hidden,readOnly,text"):
            if col.get("name")=="_ColorHex" and col.get("readOnly") is False and col.get("id"):
                columns["_ColorHex"]=col
                break
    except urllib.error.HTTPError as error:
        if error.code not in (400,403,404):
            raise
        error.close()
    except ImportFailure as error:
        if error.code not in ("HTTP400","HTTP403","HTTP404"):
            raise
    return columns


def snapshot(graph, drive, folder, columns, warnings):
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(folder["id"]) + "/listItem/fields"
    try:
        fields = graph.metadata(url)
    except (urllib.error.URLError, ImportFailure, ValueError):
        warning(warnings, folder["path"], "*", "read", "FolderFieldsUnavailable")
        return {}
    # Hidden folder color is not reliably returned with the default field set.
    try:
        color = graph.metadata(url + "?$select=_ColorHex")
        if "_ColorHex" not in color:
            raise ValueError
        fields["_ColorHex"] = color["_ColorHex"]
    except (urllib.error.URLError, ImportFailure, ValueError):
        warning(warnings, folder["path"], "_ColorHex", "read", "FolderColorUnavailable")
    values = {}
    for name, value in fields.items():
        if name == "FileLeafRef":
            # The leaf name is part of the folder path, never a writable column.
            if value != folder["path"].rsplit("/",1)[-1]:
                warning(warnings,folder["path"],name,"compare","SourceFolderNameMismatch")
            else:
                values[name] = {"type":"path"}
            continue
        column = columns.get(name)
        if not column or column.get("readOnly"):
            continue
        kind = next((kind for kind in TYPES if isinstance(column.get(kind),dict)), None)
        if kind is None:
            warning(warnings, folder["path"], name, "map", "UnsupportedFieldType")
        else:
            values[name] = {"type":kind, "schema":column.get("id"), "value":value}
    if "_ColorHex" in fields and "_ColorHex" not in values:
        warning(warnings, folder["path"], "_ColorHex", "map", "FolderColorSchemaUnavailable")
    return values


def apply(importer, drive, folder, target, columns, warnings):
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(target["id"]) + "/listItem"
    item = None
    for name, attribute in folder.get("attributes", {}).items():
        if name == "FileLeafRef":
            if target.get("nameverified") is not True:
                warning(warnings,folder["path"],name,"compare","DestinationFolderNameUnverified")
            continue
        column = columns.get(name)
        if not column or column.get("readOnly") or not isinstance(column.get(attribute["type"]),dict):
            warning(warnings, folder["path"], name, "map", "DestinationFieldIncompatible")
            continue
        try:
            if item is None:
                item = importer.request("folder-field-read", url + "?$expand=fields")
            fields = item.get("fields", {})
            if name not in fields:
                fields = importer.request("folder-field-value", url + "/fields?$select=" + segment(name))
            if name not in fields:
                raise ImportFailure("FolderFieldValueUnavailable")
            if fields[name] == attribute["value"]:
                continue
            if not target["created"] or (name=="_ColorHex" and fields[name] not in (None,"")):
                warning(warnings, folder["path"], name, "compare", "ExistingFolderAttributeConflict")
                continue
            etag = item.get("eTag") or item.get("@odata.etag")
            if not etag:
                raise ImportFailure("FolderETagUnavailable")
            item = None  # The next field must use a fresh ETag after a write attempt.
            from destination_location import verify_parent
            verify_parent(importer, folder["path"], target["id"])
            importer.request("folder-field-write", url + "/fields", {name:attribute["value"]}, method="PATCH", etag=etag)
            found = importer.request("folder-field-readback", url + "/fields?$select=" + segment(name))
            if name not in found or found[name] != attribute["value"]:
                raise ImportFailure("FolderFieldVerificationMismatch")
        except ImportFailure as error:
            warning(warnings, folder["path"], name, "write-or-verify", error.code)
