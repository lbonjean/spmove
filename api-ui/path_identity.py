"""Verify an acknowledged item's location without putting its leaf in a URL."""
from source_inventory import GRAPH, segment
from trial_import import TrialError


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
    except TrialError as error:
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
