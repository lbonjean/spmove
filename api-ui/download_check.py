"""Hold small current payloads in memory until a fresh grouped source check."""
from collections import Counter
from urllib.error import HTTPError

from dispatch_check import grouped, MIN_PER_PAGE
from source_inventory import GRAPH, read_revisions, revision_author, segment, utc_instant, validate_drive

# Bounded independently of the Azure host and package byte target.
MAX_FILE = 128 * 1024
MAX_BUFFER = 32 * 1024 * 1024
ITEM_ERRORS = {403:"SourceItemForbidden", 404:"SourceItemNotFound", 410:"SourceItemGone"}


def item_error(error):
    """Only call inside an individual current-file read after drive validation."""
    if error.code not in ITEM_ERRORS:
        raise error
    error.close()
    return ITEM_ERRORS[error.code]


def candidates(scanned, resumed):
    groups = Counter()
    selected = {}
    remaining = MAX_BUFFER
    for key, row in scanned.items():
        parent = row.get("deltaparent")
        count = row.get("parentcount")
        if (key in resumed or not parent or row.get("serial") or not row.get("etag")
                or type(count) is not int or not MIN_PER_PAGE <= count <= 8 * 999 or len(row["versions"]) != 1):
            continue
        size = row["versions"][0]["bytes"]
        if type(size) is int and 0 <= size <= min(MAX_FILE, remaining):
            remaining -= size
            selected[key] = parent
            groups[parent] += 1
    return {key for key,parent in selected.items() if groups[parent] >= MIN_PER_PAGE
            and scanned[key]["parentcount"] <= 999 * (groups[parent] // MIN_PER_PAGE)}


def read(child, reader, row):
    state = child.state
    site, drive, key = (state[k] for k in ("sourcesite","sourcedrive","sourceitem"))
    if row["id"] != key or state["sourceetag"] != row["etag"]:
        raise ValueError("Invalid scanned file")
    validate_drive(reader,site,drive)
    item = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(key)
    before = dict(size=row["versions"][0]["bytes"])
    revisions = read_revisions(reader,item,before,"current",buffer=child.buffer,
                               trust_import=state.get("trustImport") is True)
    payload = child.buffer["payloads"].get(item + "/content")
    if payload is None or len(payload) != before["size"]:
        raise ValueError("Buffered revision differs")
    return dict(siteId=site,driveId=drive,itemId=key,revisions=revisions)


def compare_observation(item,row,inventory):
    """Compare two live Graph views. Only the aggregate category is retained."""
    ref=item.get("parentReference")
    if (item.get("id")!=row["id"] or item.get("name")!=row["path"].rsplit("/",1)[-1]
            or item.get("eTag")!=row["etag"] or not isinstance(item.get("file"),dict)
            or type(item.get("size")) is not int or item["size"]!=row["versions"][0]["bytes"]
            or "remoteItem" in item or not isinstance(ref,dict)
            or ref.get("driveId")!=inventory["driveId"] or ref.get("id")!=row["deltaparent"]):
        return "identity"
    facet=item.get("publication")
    if not isinstance(facet,dict) or not facet.get("versionId"):
        return "missing"
    if facet.get("level")!="published" or facet.get("checkedOutBy"):
        return "draft"
    version=inventory["revisions"][0]
    if facet["versionId"]!=version["label"]:
        return "label"
    try:
        if utc_instant(item["lastModifiedDateTime"])!=version["utc"]:
            return "time"
        if revision_author(item)!=version["authorId"]:
            return "author"
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return "incomplete"
    return "match"


def finish(package, reader, results, pool):
    indices = [i for i,result in enumerate(results) if isinstance(result,dict)]
    if not indices:
        return
    members = [package.members[i] for i in indices]
    sample={} if len(members)>=64 and package.state.get("trustImport") is True else None
    checked = grouped(reader,members,package.progress,after_download=True,observations=sample)
    if sample:
        totals=package.progress["package"].setdefault("revisioncheck",{})
        for i in indices:
            row=package.progress["batch"]["documents"][i]
            key=results[i]["itemId"]
            if key in sample and key==row["id"]:
                field=compare_observation(sample[key],row,results[i])
                totals[field]=totals.get(field,0)+1
        sample.clear()

    def commit(position):
        index = indices[position]
        child, rows = members[position], results[index]
        key, drive = rows["itemId"], rows["driveId"]
        item = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(key)
        revision = rows["revisions"][0]
        if position not in checked:
            try:
                after = reader.metadata(item + "?$select=id,eTag,file,size,remoteItem")
            except HTTPError as error:
                return item_error(error)
            if (after.get("id") != key or after.get("eTag") != child.state["sourceetag"]
                    or not isinstance(after.get("file"),dict) or after.get("remoteItem") is not None
                    or type(after.get("size")) is not int or after["size"] != revision["bytes"]):
                return "RevisionChanged"
        child.guard()
        child.report("inventory.json",rows)
        blob = child.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat")
        child.guard()
        child.stage_private(blob,reader,item+"/content",revision,rows["siteId"],drive,key,
                            child.state["destdrive"],package.job)
        return "staged"

    for index,status in zip(indices,pool.map(commit,range(len(indices))),strict=True):
        results[index] = status
        package.members[index].buffer.clear()
