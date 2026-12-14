"""Bound fresh pre-dispatch ETag checks to a dense source folder."""
from collections import defaultdict
from time import monotonic
from urllib.error import HTTPError

from source_inventory import GRAPH, children_page, segment

MIN_PER_PAGE = 8
NORMAL_PAGES = 8
# A 249-file import can justify at most 31 pages at eight messages per page.
MAIL_PAGES = 31
PAGE_SIZE = 999
PUBLICATION_AGE = 1


def mail_pages(count):
    """Keep the original large-folder budget. Extend only to the estimated last page."""
    return min(MAIL_PAGES,max(16,(count+PAGE_SIZE-1)//PAGE_SIZE))


def large_mail(row):
    count=row.get("parentcount")
    return (type(count) is int and NORMAL_PAGES*PAGE_SIZE<count<=MAIL_PAGES*PAGE_SIZE
            and row.get("path","").casefold().endswith(".eml"))


def publication_group(source,drive,progress,chosen):
    """Share one fresh source read across adjacent first publications only."""
    from library_job import matches_delta_file
    work=progress.get("package",{})
    state=work.get("import",{})
    if (len(chosen)<3 or state.get("trustImport") is not True or state.get("sync")!="current"
            or state.get("phase")!="verified" or state.get("partial") or not state.get("importid")
            or state.get("sourcedrive")!=drive):
        return {}
    parent=chosen[0].get("deltaparent")
    expected={}
    for row in chosen:
        child=progress["outcomes"][row["id"]]["import"]
        count=row.get("parentcount")
        if (parent and row.get("deltaparent")==parent and row.get("etag") and child.get("trustImport") is True
                and not row.get("omission") and not row.get("serial") and type(count) is int
                and 3<=count<=500 and len(row["versions"])==1):
            expected[row["id"]]=row
        else:
            break
    # A children query costs two resource units. For short runs keep the
    # response small and require at least three eligible individual reads.
    ceiling=500 if len(expected)>=MIN_PER_PAGE else 100
    if len(expected)<3 or any(not len(expected)<=r["parentcount"]<=ceiling for r in expected.values()):
        return {}
    stats=work.setdefault("publicationSource",dict(requests=0,used=0))
    start=monotonic()
    fields="id,name,eTag,file,folder,remoteItem,package,size,parentReference"
    found=folder_items(source,drive,parent,expected,1,stats,fields)
    verified={}
    for key,item in found.items():
        row=expected[key]
        if (item.get("eTag")==row["etag"] and "folder" not in item and "package" not in item
                and type(item.get("size")) is int and matches_delta_file(row,item,drive)):
            # Never keep a Graph response, content location or user data in the checkpoint.
            verified[key]=(start,drive,key,row["deltaparent"],row["path"],row["etag"],item["size"])
    return verified


def publication_window(source,drive,progress,candidates,chosen,observations):
    """Keep only one ephemeral read within this invocation of pipeline_steps.publish."""
    now=monotonic()
    if not any(row["id"] in observations and 0<=now-observations[row["id"]][0]<=PUBLICATION_AGE
               for row in chosen):
        observations.clear()
        observations.update(publication_group(source,drive,progress,candidates))
    return {row["id"]:observations.pop(row["id"],None) for row in chosen}


def fresh_publication(job,row):
    proof=vars(job).pop("source_publication",None)
    if not proof:
        return False
    pressure=getattr(getattr(job,"guard",None),"pressure",None)
    if pressure:
        pressure.check()
    return (0<=monotonic()-proof[0]<=PUBLICATION_AGE and job.state.get("sync")=="current"
            and proof[1:]==(job.state["sourcedrive"],row["id"],row.get("deltaparent"),row["path"],row["etag"],
                            row["versions"][0]["bytes"]))


def grouped(reader,members,progress,*,after_download=False,observations=None,projected=None,refresh=None):
    """Return only exact item observations. Missing, changed or ambiguous entries require a direct read."""
    rows={r["id"]:r for r in progress["batch"]["documents"]}
    groups=defaultdict(dict)
    for index,child in enumerate(members):
        state=child.state
        key=state["sourceitem"]
        row=rows[key]
        parent=row.get("deltaparent")
        if (parent and state.get("sourceetag") and state["sourceetag"]==row["etag"]
                and not row.get("omission") and not row.get("serial")):
            groups[(state["sourcedrive"],parent)][key]=(index,row["etag"])
    stats={"requests":0,"matched":0}
    checked=set()
    trusted=(progress.get("sync",{}).get("mode")=="current"
             and all(child.state.get("trustImport") is True for child in members))
    for (drive,parent),expected in sorted(groups.items(),key=lambda entry:-len(entry[1])):
        if stats["requests"]>=MAIL_PAGES or len(expected)<(4 if after_download else MIN_PER_PAGE):
            break
        # A pause can leave only a fraction of a dense group. Extend the
        # request budget only for enough trusted mail in this exact parent.
        counts=[rows[key].get("parentcount") for key in expected]
        pages=NORMAL_PAGES
        budget=len(expected)//(4 if after_download else MIN_PER_PAGE)
        if trusted and len(expected)*2>=MIN_PER_PAGE*(NORMAL_PAGES+1):
            # Only a buffered, projected revision saves two individual calls
            # here (versions, then item). A quota pause can leave fewer than
            # eight buffered siblings per page. Never count undownloaded rows.
            revisions=projected if after_download and observations is not None and projected else ()
            calls=sum(1+int(key in revisions) for key in expected if large_mail(rows[key]))
            if calls and all(type(n) is int and n<=PAGE_SIZE*(calls//MIN_PER_PAGE) for n in counts):
                pages=mail_pages(max(counts))
                budget=calls//MIN_PER_PAGE
        limit=min(pages-stats["requests"],budget)
        # A previous parent lookup supplies a cost hint only. Old checkpoints
        # and large folders stay on direct checks without a discovery request.
        if limit<=0 or not all(type(count) is int and len(expected)<=count<=PAGE_SIZE*limit for count in counts):
            continue
        sizes={k:rows[k]["versions"][0]["bytes"] for k in expected} if after_download else None
        listing=reader
        capture=None
        if trusted and pages>NORMAL_PAGES and all(large_mail(rows[k]) for k in expected):
            from mail_page import large_listing
            stage="postDownloadPages" if after_download else "preDispatchPages"
            if (after_download and observations is not None and refresh is not None
                    and (drive,parent)==(refresh.drive,refresh.parent) and expected.keys()==refresh.requested):
                capture=refresh
            listing=large_listing(reader,progress["package"],stage,capture)
        checked.update(matches(listing,drive,parent,expected,limit,stats,sizes,observations,capture is not None))
    stats["matched"]=len(checked)
    if after_download:
        totals=progress["package"].setdefault("downloadcheck",dict(requests=0,matched=0))
        for key,count in stats.items():
            totals[key]+=count
    else:
        progress["package"]["sourcecheck"]=stats
    return checked


def matches(reader,drive,parent,expected,limit,stats,sizes=None,observations=None,capture=False):
    fields="id,eTag,file,size,remoteItem" if sizes is not None else "id,eTag"
    if observations is not None and sizes is not None and len(expected)>=32:
        # Compare the published item projection with the separately read
        # current versions. This observation never grants a publication.
        extra=",publication,lastModifiedBy,lastModifiedDateTime,name,parentReference"
        if capture:
            extra+=",folder,package"
        used=stats["requests"]
        found=folder_items(reader,drive,parent,expected,limit,stats,fields+extra)
        if found:
            observations.update(found)
        elif stats["requests"]-used<limit:
            found=folder_items(reader,drive,parent,expected,limit-(stats["requests"]-used),stats,fields)
    else:
        found=folder_items(reader,drive,parent,expected,limit,stats,fields)
    return {index for key,(index,tag) in expected.items() if key in found and found[key].get("eTag")==tag
            and (sizes is None or (isinstance(found[key].get("file"),dict)
                                   and type(found[key].get("size")) is int and found[key]["size"]==sizes[key]))}


def folder_items(reader,drive,parent,expected,limit,stats,fields):
    """Only return requested identities from a complete, unambiguous listing."""
    base=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(parent)
    root=base+"/children"
    url=root+"?$select="+fields+"&$top="+str(PAGE_SIZE)
    seen=set()
    found={}
    try:
        for _ in range(limit):
            if not children_page(root,url) or url in seen:
                return {}
            seen.add(url)
            stats["requests"]+=1
            page=reader.metadata(url)
            if not isinstance(page,dict) or not isinstance(page.get("value"),list):
                return {}
            for item in page["value"]:
                if not isinstance(item,dict) or not isinstance(item.get("id"),str):
                    return {}
                key=item.get("id")
                if key not in expected:
                    continue
                if key in found or item.get("remoteItem") is not None or "deleted" in item:
                    return {}
                found[key]=item
            if "@odata.nextLink" not in page:
                return found
            url=page["@odata.nextLink"]
    except HTTPError as error:
        if error.code not in (400,403,404,410,414):
            raise
        error.close()
    return {}
