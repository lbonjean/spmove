"""One delivery's initial observations of an acknowledged import folder."""
from uuid import UUID, uuid5

from source_inventory import GRAPH, children_page, segment
from trial_import import TrialError


MEDIA=(".jpg",".jpeg",".png",".avi",".mp4",".mov",".mts",".m2ts")


def current_media(job,child,intent,row):
    """Re-read the verified temporary item by ID just before its conditional move."""
    state=child.state
    name=intent["name"]
    if (state.get("trustImport") is not True or state.get("sync")!="current"
            or state.get("versionmode")!="current" or state.get("phase")!="verified"
            or not state.get("package") or not state.get("stagedid") or not name.casefold().endswith(MEDIA)
            or name!=row["path"].rsplit("/",1)[-1] or not state.get("destinationetag")
            or not intent.get("folderId") or not intent.get("driveId")
            or intent["driveId"]!=state.get("destdrive") or intent["driveId"]!=job.state.get("destdrive")):
        return None
    item=job.request("read-staged-file",GRAPH+"/drives/"+segment(intent["driveId"])+"/items/"+
                     segment(state["stagedid"])+"?$select=id,name,eTag,cTag,size,file,parentReference,sharepointIds,remoteItem,folder")
    if (not isinstance(item,dict) or item.get("id")!=state["stagedid"] or item.get("name")!=name
            or not isinstance(item.get("parentReference"),dict)
            or item["parentReference"].get("id")!=intent["folderId"]
            or item["parentReference"].get("driveId")!=intent["driveId"]
            or not isinstance(item.get("sharepointIds"),dict) or item.get("remoteItem") is not None
            or "folder" in item or item.get("size")!=row["versions"][0]["bytes"]):
        raise TrialError("StagedIdentityMismatch")
    child.staged_observation=item
    if take_observation(child,intent) is None:
        raise TrialError("StagedIdentityMismatch")
    return item


def move_observation(job,staged,intent):
    """Classify a refused move with one GET. Never resend the move."""
    from urllib.error import URLError
    try:
        item=job.request("read-staged-file",GRAPH+"/drives/"+segment(job.state["destdrive"])+"/items/"+
                         segment(staged["id"])+"?$select=id,name,eTag,cTag,size,file,parentReference,sharepointIds")
        ref=item.get("parentReference") or {}
        if (item.get("id")!=staged["id"] or item.get("name")!=intent["name"]
                or ref.get("driveId")!=job.state["destdrive"] or ref.get("id")!=intent["folderId"]
                or (item.get("sharepointIds") or {}).get("listItemUniqueId")!=intent["target"]["fileId"]):
            return "identity"
        if not item.get("eTag") or not item.get("cTag") or not staged.get("cTag"):
            return "incomplete"
        if item.get("size")!=staged.get("size") or item["cTag"]!=staged["cTag"]:
            return "content"
        return "metadata" if item["eTag"]!=staged["eTag"] else "unchanged"
    except (TrialError,URLError,TimeoutError,ConnectionError,ValueError,TypeError,KeyError,AttributeError):
        return "unavailable"


def listing(package):
    drive = package.state["destdrive"]
    folder = package.saved("folder.json")["id"]
    return folder_listing(package,drive,folder)


def folder_listing(package,drive,folder):
    root = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(folder) + "/children"
    url = root + "?$select=id,name,parentReference,eTag,cTag,size,sharepointIds,file,remoteItem,folder&$top=249"
    index, seen, ids = {}, set(), set()
    for _ in range(3):
        if not children_page(root,url) or url in seen:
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


def staged_by_name(child,intent):
    """Keep the original leaf, even when Graph path addressing cannot resolve it."""
    name=intent["name"]
    if ("~" not in name or child.state.get("trustImport") is not True
            or not child.state.get("sync") or not intent.get("folderId")
            or child.state.get("destdrive")!=intent.get("driveId")):
        return None
    items=folder_listing(child,intent["driveId"],intent["folderId"])
    child.staged_observation=items.get(name)
    item=take_observation(child,intent)
    if item and child.state.get("stagedid") and item["id"]!=child.state["stagedid"]:
        raise TrialError("StagedIdentityMismatch")
    return item


def observe_numbers(package,pending,index):
    """Measure reassignment only on a complete staging set bound by file GUIDs."""
    work=vars(package).get("progress",{}).get("package",{})
    first=work.get("firstNumber")
    if (type(first) is not int or first<=0 or len(pending)!=len(work.get("ids",[]))
            or len(index)!=len(pending) or "renumbered" in work):
        return
    try:
        numbers={}
        for item in index.values():
            identity=item["sharepointIds"]
            number=int(identity["listItemId"])
            if number<=0:
                return
            numbers[UUID(identity["listItemUniqueId"])]=number
        if len(set(numbers.values()))!=len(pending):
            return
        changed=0
        for offset,(_,child) in enumerate(pending):
            if child.state.get("sourceitem")!=work["ids"][offset]:
                return
            changed+=numbers[uuid5(UUID(child.job),child.state["file"])]!=first+offset
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return
    # Record only aggregate bounds for a complete, GUID-bound observation.
    # A changed integer within the reservation differs from spill into a peer.
    if numbers:
        work.update(renumbered=changed,lowestNumber=min(numbers.values()),
                    highestNumber=max(numbers.values()),
                    outsideRange=sum(not first<=n<first+len(pending) for n in numbers.values()))


def attach(package, pending):
    """Use only the first observation. Never cache a digest, absence or publication decision."""
    if (not vars(package).get("prepared_package")
            or package.state.get("versionmode")!="current" or package.state.get("phase")!="imported"
            or package.state.get("partial") or not package.state.get("importid")
            or (len(pending)<8 and not any(child.state.get("trustImport") is True
                                           and "~" in child.state.get("file","") for _,child in pending))):
        return
    try:
        index = listing(package)
    except TrialError as error:
        if error.code not in ("HTTP400","HTTP403","HTTP404","HTTP410"):
            raise
        return
    observe_numbers(package,pending,index)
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


def publication_index(package, progress):
    """Refresh staging metadata once per publication delivery after verification."""
    state = progress["package"]["import"]
    if (state.get("sync") != "current" or state.get("versionmode") != "current"
            or not state.get("importid") or state.get("partial") or state.get("phase") != "verified"
            or sum(not o.get("outcome") and not o.get("publishing")
                   for o in progress["outcomes"].values()) < 8):
        return {}
    try:
        return listing(package)
    except TrialError as error:
        if error.code not in ("HTTP400","HTTP403","HTTP404","HTTP410"):
            raise
        return {}


def publication_item(index, child, intent, row):
    """A fresh hint can supply only the same item and ETag for a conditional PATCH."""
    if not index or intent["name"] != row["path"].rsplit("/",1)[-1]:
        return None
    # Media ETags have changed between the listing and the conditional move.
    # Require a fresh item read and revalidation when needed.
    if intent["name"].casefold().endswith(MEDIA):
        return None
    item = index.get(intent["name"])
    if (not item or item.get("eTag") != child.state.get("destinationetag")
            or item.get("size") != row["versions"][0]["bytes"]
            or intent["driveId"] != child.state.get("destdrive")):
        return None
    proof = child.state.get("contentproof")
    if proof:
        if (proof.get("id") != item.get("id") or proof.get("ctag") != item.get("cTag")
                or proof.get("etag") != item.get("eTag")):
            return None
    elif child.state.get("trustImport") is not True or child.state.get("stagedid") != item.get("id"):
        return None
    child.staged_observation = item
    return take_observation(child, intent)
