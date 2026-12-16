"""Confirm groups of current files before committing any private revisions."""
from collections import Counter, defaultdict
from urllib.error import HTTPError

from checkpoint import BLOCK
from dispatch_check import folder_items, grouped, large_mail, mail_pages, MIN_PER_PAGE, NORMAL_PAGES, PAGE_SIZE
import mail_observations
from source_inventory import GRAPH, read_revisions, revision_author, segment, utc_instant, validate_drive

# Bounded independently of the Azure host and package byte target.
MAX_FILE = 128 * 1024
MAX_BUFFER = 32 * 1024 * 1024
ITEM_BUFFER = 3 * 1024 * 1024
ITEM_ERRORS = {403:"SourceItemForbidden", 404:"SourceItemNotFound", 410:"SourceItemGone"}


def item_error(error):
    """Only call inside an individual current-file read after drive validation."""
    if error.code not in ITEM_ERRORS:
        raise error
    error.close()
    return ITEM_ERRORS[error.code]


def candidates(scanned, resumed, *, blocks=False, expand=False):
    groups = Counter()
    selected = {}
    remaining = MAX_BUFFER
    rows=scanned.items()
    if expand and not blocks:
        # Spend only the same 32 MiB budget. Preserve every previously
        # eligible small file and use remaining space for the smallest peers.
        def rank(pair):
            versions=pair[1]["versions"]
            n=versions[0]["bytes"] if len(versions)==1 else None
            return n if type(n) is int else ITEM_BUFFER+1
        rows=sorted(rows,key=rank)
    for key, row in rows:
        parent = row.get("deltaparent")
        count = row.get("parentcount")
        if (key in resumed or not parent or row.get("serial") or not row.get("etag")
                or type(count) is not int or count<MIN_PER_PAGE or len(row["versions"]) != 1
                or (count>NORMAL_PAGES*PAGE_SIZE and not (expand and not blocks and large_mail(row)))):
            continue
        size = row["versions"][0]["bytes"]
        if type(size) is not int:
            continue
        if blocks:
            # Only use a single block that the regular reader also stages.
            # Keep ranged transfers, including their recovery, on the ordinary path.
            if not ITEM_BUFFER < size <= BLOCK:
                continue
        elif 0 <= size <= min(ITEM_BUFFER if expand else MAX_FILE, remaining):
            remaining -= size
        else:
            continue
        selected[key] = parent
        groups[parent] += 1
    return {key for key,parent in selected.items() if groups[parent] >= MIN_PER_PAGE
            and scanned[key]["parentcount"] <= PAGE_SIZE * (groups[parent] // MIN_PER_PAGE)}


def read(child, reader, row, observed=None, *, blocks=None):
    state = child.state
    site, drive, key = (state[k] for k in ("sourcesite","sourcedrive","sourceitem"))
    if row["id"] != key or state["sourceetag"] != row["etag"]:
        raise ValueError("Invalid scanned file")
    validate_drive(reader,site,drive)
    item = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(key)
    before = dict(size=row["versions"][0]["bytes"])
    if blocks is not None and (observed is not None or state.get("trustImport") is not True
                               or not ITEM_BUFFER < before["size"] <= BLOCK):
        raise ValueError("Invalid staged file")
    if isinstance(observed,mail_observations.Observation):
        mail_observations.buffer_only(child,reader,item+"/content",before["size"])
        revisions = []  # Only the later live read can supply the actual revision.
    else:
        revisions = read_revisions(reader,item,before,"current",buffer=child.buffer,current_blocks=blocks,
                                   trust_import=state.get("trustImport") is True,observed_current=observed)
    if blocks is not None:
        blocks.finish()
        if blocks.offset != before["size"]:
            raise ValueError("Staged revision differs")
    else:
        payload = child.buffer["payloads"].get(item + "/content")
        if payload is None or len(payload) != before["size"]:
            raise ValueError("Buffered revision differs")
    return dict(siteId=site,driveId=drive,itemId=key,revisions=revisions)


def projected_version(item,row,drive):
    """Keep only version metadata for an exact, published, unchanged source file."""
    ref=item.get("parentReference")
    if (item.get("id")!=row["id"] or item.get("name")!=row["path"].rsplit("/",1)[-1]
            or item.get("eTag")!=row["etag"] or not isinstance(item.get("file"),dict)
            or type(item.get("size")) is not int or item["size"]!=row["versions"][0]["bytes"]
            or "remoteItem" in item or not isinstance(ref,dict)
            or "folder" in item or "package" in item or "deleted" in item
            or ref.get("driveId")!=drive or ref.get("id")!=row["deltaparent"]):
        return "identity",None
    facet=item.get("publication")
    if not isinstance(facet,dict) or not facet.get("versionId"):
        return "missing",None
    if facet.get("level")!="published" or facet.get("checkedOutBy"):
        return "draft",None
    try:
        author=revision_author(item)
        if not isinstance(author,str) or not author:
            return "incomplete",None
        stamp=utc_instant(item["lastModifiedDateTime"])
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return "incomplete",None
    return "available",dict(id=facet["versionId"],size=item["size"],lastModifiedBy=item["lastModifiedBy"],
                            lastModifiedDateTime=stamp)


def compare_version(projected,inventory):
    version=inventory["revisions"][0]
    if isinstance(projected,mail_observations.Observation):
        return "match" if projected.matches(version) else "different"
    if projected["id"]!=version["label"]:
        return "label"
    if projected["lastModifiedDateTime"]!=version["utc"]:
        return "time"
    if revision_author(projected)!=version["authorId"]:
        return "author"
    if projected["size"]!=version["bytes"]:
        return "size"
    return "match"


def version_extension(row):
    """Keep the exact suffix in memory only. Notebook parts and links stay individual."""
    stem,_,extension=row["path"].rsplit("/",1)[-1].rpartition(".")
    if (not stem or not extension.isascii() or not extension.isalnum()
            or not extension[0].isalpha() or len(extension)>16):
        return None
    extension=extension.lower()
    if extension not in ("one","onepkg","onetoc","onetoc2","onetemp","url","lnk","aspx"):
        return extension


def version_counter(extension):
    return {"eml":"mailcheck","png":"pngcheck","htm":"htmcheck"}.get(extension,"filecheck")


def published_versions(package,reader,scanned,buffered,listing=None):
    """Keep the samples and observations within one parent and file type."""
    if (package.state.get("trustImport") is not True or len(buffered)<64
            or package.job_owner.state.get("sync")!="current" or package.state.get("versionmode")!="current"
            or any(member.state.get("trustImport") is not True for member in package.members)):
        return {}
    groups=defaultdict(dict)
    for key,row in scanned.items():
        if key not in buffered or row.get("omission"):
            continue
        extension=version_extension(row)
        if extension and (extension=="eml" or not package.progress["package"].get("orderTrial")):
            groups[(row["deltaparent"],extension)][key]=row
    if not groups:
        return {}
    (parent,extension),rows=max(groups.items(),key=lambda entry:len(entry[1]))
    kind=version_counter(extension)
    count=max(row["parentcount"] for row in rows.values())
    # Keep the original three independent reads and density requirement.
    # Larger mail folders use only metadata fields, never signed locations.
    large=kind=="mailcheck" and count>NORMAL_PAGES*PAGE_SIZE
    pages=min(mail_pages(count) if large else NORMAL_PAGES,len(rows)//MIN_PER_PAGE)
    if len(rows)<64 or not len(rows)<=count<=PAGE_SIZE*pages:
        return {}
    drive=package.state["sourcedrive"]
    stats=dict(requests=0)
    fields="id,eTag,file,folder,package,size,remoteItem,publication,lastModifiedBy,lastModifiedDateTime,name,parentReference"
    # Leave room for the original projection if the provider rejects
    # selecting temporary locations on the first listing request.
    extended=not large and kind=="mailcheck" and listing is not None and count<=PAGE_SIZE*(pages-1)
    observation=None
    if large:
        from mail_page import large_listing
        if listing is not None:
            observation=mail_observations.eligible(package,reader,rows,parent)
        if observation:
            shared=observation.load(rows)
            if shared:
                package.progress["package"][kind]=dict(requests=0,eligible=len(shared),shared=len(shared))
                return shared
        reader=large_listing(reader,package.progress["package"],"mailPages",observation)
    items=folder_items(reader,drive,parent,rows,pages,stats,
                       fields+(",sharepointIds,@microsoft.graph.downloadUrl" if extended else ""))
    if extended and not items and stats["requests"]==1:
        items=folder_items(reader,drive,parent,rows,pages-1,stats,fields)
        extended=False
    present={}
    for key,row in rows.items():
        _,value=projected_version(items.get(key,{}),row,drive)
        if value and value["id"]=="1.0":
            present[key]=value
            if extended:
                listing.offer(key,items[key])
    record=package.progress["package"].setdefault(kind,{})
    if observation and len(present)==len(rows):
        record["observed"]=observation.save()
    for label,value in (("requests",stats["requests"]),("eligible",len(present))):
        record[label]=record.get(label,0)+value
    if extended:
        record["locations"]=record.get("locations",0)+len(listing.paths)
        # Fixed counters only, never a path, query parameter or identifier.
        for label,count in listing.rejected.items():
            record[label]=record.get(label,0)+count
    return present if len(present)>=64 else {}


def finish(package, reader, results, pool, projected=None, *, hints=None, received_before_refusal=None):
    indices = [i for i,result in enumerate(results) if isinstance(result,dict)]
    if not indices:
        return
    members = [package.members[i] for i in indices]
    sample={} if (projected or len(members)>=64) and package.state.get("trustImport") is True else None
    refresh=None
    if (isinstance(hints,mail_observations.Reusable) and len(results)==len(package.members)
            and len(indices)>=len(hints) and all(isinstance(r,dict) or r=="staged" for r in results)):
        refresh=hints.recheck(package,projected)
    try:
        checked = grouped(reader,members,package.progress,after_download=True,observations=sample,
                          projected=projected,refresh=refresh)
    except HTTPError as error:
        # All body reads have joined. No inventory or revision has been
        # committed yet. Never retain a rejected or incomplete content read.
        from copy_pressure import LocalBackoff
        if (received_before_refusal and error.code==503 and not isinstance(error,LocalBackoff)
                and len(indices)==len(results)==len(package.members)):
            received_before_refusal()
        raise
    confirmed=set()
    rechecked=set()
    if sample:
        totals=package.progress["package"].setdefault("revisioncheck",{})
        for i in indices:
            row=package.progress["batch"]["documents"][i]
            key=results[i]["itemId"]
            if key in sample and key==row["id"]:
                field,observed=projected_version(sample[key],row,results[i]["driveId"])
                hint=projected.get(key) if projected else None
                if observed and isinstance(hint,mail_observations.Observation):
                    field="match" if hint.confirm(observed,results[i]) else "different"
                elif observed:
                    field=compare_version(observed,results[i])
                if refresh and key in refresh.requested and field=="match":
                    rechecked.add(key)
                if projected and key in projected:
                    if field=="match":
                        confirmed.add(key)
                    continue
                totals[field]=totals.get(field,0)+1
        sample.clear()
    if projected:
        row=next(row for row in package.progress["batch"]["documents"] if row["id"] in projected)
        record=package.progress["package"][version_counter(version_extension(row))]
        record["matched"]=record.get("matched",0)+len(confirmed)

    def commit(position):
        index = indices[position]
        child, rows = members[position], results[index]
        key, drive = rows["itemId"], rows["driveId"]
        item = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(key)
        if projected and key in projected and key not in confirmed:
            # A partial or changed observation cannot supply the version.
            # Retrieve its metadata directly and require a subsequent item check.
            try:
                size=package.progress["batch"]["documents"][index]["versions"][0]["bytes"]
                replacement=read_revisions(reader,item,{"size":size},"current",trust_import=True)
            except HTTPError as error:
                return item_error(error)
            except ValueError:
                return "RevisionChanged"
            rows["revisions"]=replacement
            checked_position=False
        else:
            checked_position=position in checked
        revision=rows["revisions"][0]
        if not checked_position:
            try:
                after = reader.metadata(item + "?$select=id,eTag,file,size,remoteItem")
            except HTTPError as error:
                return item_error(error)
            if (after.get("id") != key or after.get("eTag") != child.state["sourceetag"]
                    or not isinstance(after.get("file"),dict) or after.get("remoteItem") is not None
                    or type(after.get("size")) is not int or after["size"] != revision["bytes"]):
                return "RevisionChanged"
        blob = child.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat")
        child.guard()
        # A missing block cannot trigger another read after the check or
        # leave an inventory that would bypass a fresh check on redelivery.
        child.stage_private(blob,None,item+"/content",revision,rows["siteId"],drive,key,
                            child.state["destdrive"],package.job)
        child.guard()
        child.report("inventory.json",rows)
        return "staged"

    for index,status in zip(indices,pool.map(commit,range(len(indices))),strict=True):
        results[index] = status
        package.members[index].buffer.clear()
    # Store only a fresh, complete post-download observation, including the
    # three independent controls. A conditional write race is an ordinary miss.
    if (refresh and rechecked==refresh.requested and len(checked)==len(indices)
            and all(status=="staged" for status in results)):
        pressure=getattr(package.guard,"pressure",None)
        # A low-headroom advisory still blocks new source work. This optional
        # private write needs no Graph call and can avoid the next listing.
        if not pressure or not pressure.status:
            saved=refresh.save()
            if saved:
                package.progress["package"]["mailcheck"]["refreshed"]=saved
