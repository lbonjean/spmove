"""Verify an acknowledged item's location without putting its leaf in a URL."""
from source_inventory import GRAPH, children_page, segment
from document_import import ImportFailure


def anchored_item(job, path, item_id, folder_id, guid):
    """Re-read the named parent and bind its child by both Graph and SharePoint IDs."""
    directory, _, name = path.rpartition("/")
    if not item_id or not folder_id or not guid or "~" not in name:
        return None, "ineligible"
    drive = job.state["destdrive"]
    parent = job.optional_item(directory)
    if (not parent or parent.get("id") != folder_id or "folder" not in parent
            or parent.get("remoteItem") or (parent.get("parentReference") or {}).get("driveId", drive) != drive):
        return None, "parent"
    url = (GRAPH + "/drives/" + segment(drive) + "/items/" + segment(item_id)
           + "?$select=id,name,eTag,cTag,size,file,folder,remoteItem,deleted,sharepointIds,parentReference")
    try:
        item = job.request("destination-identity", url)
    except ImportFailure as error:
        if error.code == "HTTP404":
            return None, "missing"
        raise
    ref = item.get("parentReference") or {}
    if (item.get("id") != item_id or (item.get("sharepointIds") or {}).get("listItemUniqueId") != guid
            or item.get("name") != name or ref.get("driveId") != drive or ref.get("id") != folder_id
            or not item.get("eTag") or not item.get("cTag") or type(item.get("size")) is not int
            or not isinstance(item.get("file"), dict) or any(k in item for k in ("remoteItem","folder","deleted"))):
        return None, "different"
    return item, "bound"


def existing_tilde(job, path):
    """Resolve an earlier copy on a later pass without authorizing any replacement."""
    directory, _, name = path.rpartition("/")
    folder = job.optional_item(directory)
    if not folder:
        return None
    drive = job.state["destdrive"]
    parent = folder.get("id")
    if not parent or "folder" not in folder or folder.get("remoteItem"):
        raise ImportFailure("DestinationParentMismatch")
    root = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(parent) + "/children"
    url = root + "?$select=id,name,sharepointIds,parentReference&$top=999"
    seen = set()
    candidate = None
    for _ in range(8):
        if not children_page(root,url) or url in seen:
            break
        seen.add(url)
        reply = job.request("destination-children",url)
        if not isinstance(reply.get("value"),list):
            break
        for item in reply["value"]:
            leaf = item.get("name")
            if not isinstance(leaf,str):
                raise ImportFailure("DestinationParentMismatch")
            if leaf.casefold() != name.casefold():
                continue
            ref = item.get("parentReference") or {}
            if (candidate or leaf != name or ref.get("driveId") != drive or ref.get("id") != parent
                    or not item.get("id") or not (item.get("sharepointIds") or {}).get("listItemUniqueId")):
                raise ImportFailure("DestinationParentMismatch")
            candidate = item
        if "@odata.nextLink" not in reply:
            if candidate is None:
                return None
            found,_ = anchored_item(job,path,candidate["id"],parent,candidate["sharepointIds"]["listItemUniqueId"])
            if found:
                return found
            break
        url = reply["@odata.nextLink"]
    # Never infer vacancy from a malformed, partial or changing folder.
    raise ImportFailure("DestinationParentMismatch")
