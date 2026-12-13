"""Bound fresh pre-dispatch ETag checks to a dense source folder."""
from collections import defaultdict
from urllib.error import HTTPError

from source_inventory import GRAPH, children_page, segment

MIN_PER_PAGE = 8


def grouped(reader,members,progress,*,after_download=False,observations=None):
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
    for (drive,parent),expected in sorted(groups.items(),key=lambda entry:-len(entry[1])):
        # A soft pause can leave only a fraction of a dense group downloaded.
        limit=min(8-stats["requests"],len(expected)//(4 if after_download else MIN_PER_PAGE))
        if not limit:
            break
        # A previous parent lookup supplies a cost hint only. Old checkpoints
        # and large folders stay on direct checks without a discovery request.
        counts=[rows[key].get("parentcount") for key in expected]
        if not all(type(count) is int and len(expected)<=count<=999*limit for count in counts):
            continue
        sizes={k:rows[k]["versions"][0]["bytes"] for k in expected} if after_download else None
        checked.update(matches(reader,drive,parent,expected,limit,stats,sizes,observations))
    stats["matched"]=len(checked)
    if after_download:
        totals=progress["package"].setdefault("downloadcheck",dict(requests=0,matched=0))
        for key,count in stats.items():
            totals[key]+=count
    else:
        progress["package"]["sourcecheck"]=stats
    return checked


def matches(reader,drive,parent,expected,limit,stats,sizes=None,observations=None):
    fields="id,eTag,file,size,remoteItem" if sizes is not None else "id,eTag"
    if observations is not None and sizes is not None and len(expected)>=32:
        # Compare the published item projection with the separately read
        # current versions. This observation never grants a publication.
        extra=",publication,lastModifiedBy,lastModifiedDateTime,name,parentReference"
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
    url=root+"?$select="+fields+"&$top=999"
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
