"""One delivery's initial observations of an acknowledged import folder."""
from uuid import UUID

from source_inventory import GRAPH, segment
from trial_import import TrialError


def listing(package):
    drive = package.state["destdrive"]
    folder = package.saved("folder.json")["id"]
    root = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(folder) + "/children"
    url = root + "?$select=id,name,parentReference,eTag,cTag,size,sharepointIds,file,remoteItem,folder&$top=249"
    index, seen, ids = {}, set(), set()
    for _ in range(3):
        if not isinstance(url,str) or not url.startswith(root+"?") or "#" in url or url in seen:
            return {}
        seen.add(url)
        page = package.request("staging-members",url)
        if not isinstance(page.get("value"),list):
            return {}
        for item in page["value"]:
            ref = item.get("parentReference") or {}
            name = item.get("name")
            if (not name or name in index or not item.get("id") or item["id"] in ids
                    or ref.get("driveId")!=drive or ref.get("id")!=folder
                    or "folder" in item or item.get("remoteItem") or len(index)>=249):
                return {}
            ids.add(item["id"])
            index[name]=item
        if "@odata.nextLink" not in page:
            return index
        url = page["@odata.nextLink"]
    return {}


def attach(package, pending):
    """Use only the first observation. Never cache a digest, absence or publication decision."""
    if (len(pending)<8 or not vars(package).get("prepared_package")
            or package.state.get("versionmode")!="current" or package.state.get("phase")!="imported"
            or package.state.get("partial") or not package.state.get("importid")):
        return
    try:
        index = listing(package)
    except TrialError as error:
        if error.code not in ("HTTP400","HTTP403","HTTP404","HTTP410"):
            raise
        return
    for _,child in pending:
        if vars(child).get("metadata_only") or child.state["file"].lower().endswith((".one",".onetoc2",".onetemp")):
            continue
        from staging_names import alias, eligible
        leaf=child.state["file"]
        if eligible(leaf) and vars(child).get("job"):
            candidate=index.get(alias(child.job,leaf))
            if candidate:
                child.staged_observation=candidate
                continue
        child.staged_observation=index.get(leaf)


def take_observation(child, intent):
    item = vars(child).pop("staged_observation",None)
    if not item:
        return None
    ref = item["parentReference"]
    if (ref["driveId"]!=intent["driveId"] or ref["id"]!=intent["folderId"]
            or item["name"]!=intent["name"] or not item.get("eTag") or not item.get("cTag")
            or not isinstance(item.get("file"),dict) or type(item.get("size")) is not int or item["size"]<0):
        return None
    try:
        if UUID(item["sharepointIds"]["listItemUniqueId"])!=UUID(intent["target"]["fileId"]):
            return None
    except (KeyError,ValueError,TypeError,AttributeError):
        return None
    return item
