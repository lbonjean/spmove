"""Bound fresh pre-dispatch ETag checks to a dense source folder."""
from collections import defaultdict
from urllib.error import HTTPError

from source_inventory import GRAPH, children_page, segment


def grouped(reader,members,progress,*,after_download=False):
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
        limit=min(8-stats["requests"],len(expected)//(4 if after_download else 16))
        if not limit:
            break
        # A previous parent lookup supplies a cost hint only. Old checkpoints
        # and large folders stay on direct checks without a discovery request.
        counts=[rows[key].get("parentcount") for key in expected]
        if not all(type(count) is int and len(expected)<=count<=999*limit for count in counts):
            continue
        sizes={k:rows[k]["versions"][0]["bytes"] for k in expected} if after_download else None
        checked.update(matches(reader,drive,parent,expected,limit,stats,sizes))
    stats["matched"]=len(checked)
    if after_download:
        totals=progress["package"].setdefault("downloadcheck",dict(requests=0,matched=0))
        for key,count in stats.items():
            totals[key]+=count
    else:
        progress["package"]["sourcecheck"]=stats
    return checked


def matches(reader,drive,parent,expected,limit,stats,sizes=None):
    base=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(parent)
    root=base+"/children"
    fields="id,eTag,file,size,remoteItem" if sizes is not None else "id,eTag"
    url=root+"?$select="+fields+"&$top=999"
    seen=set()
    found={}
    try:
        for _ in range(limit):
            if not children_page(root,url) or url in seen:
                return set()
            seen.add(url)
            stats["requests"]+=1
            page=reader.metadata(url)
            if not isinstance(page.get("value"),list):
                return set()
            for item in page["value"]:
                key=item.get("id")
                if key not in expected:
                    continue
                if key in found or item.get("remoteItem") is not None or "deleted" in item:
                    return set()
                if sizes is not None and (not isinstance(item.get("file"),dict)
                        or type(item.get("size")) is not int or item["size"]!=sizes[key]):
                    found[key]=None
                else:
                    found[key]=item.get("eTag")
            if "@odata.nextLink" not in page:
                return {index for key,(index,tag) in expected.items() if found.get(key)==tag}
            url=page["@odata.nextLink"]
    except HTTPError as error:
        if error.code not in (400,403,404,410,414):
            raise
        error.close()
    return set()
