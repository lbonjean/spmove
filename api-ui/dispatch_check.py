"""Bound fresh pre-dispatch ETag checks to a dense source folder."""
from collections import defaultdict
from urllib.error import HTTPError

from source_inventory import GRAPH, segment


def grouped(reader,members,progress):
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
        limit=min(8-stats["requests"],len(expected)//16)
        if not limit:
            break
        # A previous parent lookup supplies a cost hint only. Old checkpoints
        # and large folders stay on direct checks without a discovery request.
        counts=[rows[key].get("parentcount") for key in expected]
        if not all(type(count) is int and len(expected)<=count<=999*limit for count in counts):
            continue
        checked.update(matches(reader,drive,parent,expected,limit,stats))
    stats["matched"]=len(checked)
    progress["package"]["sourcecheck"]=stats
    return checked


def matches(reader,drive,parent,expected,limit,stats):
    base=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(parent)
    root=base+"/children"
    url=root+"?$select=id,eTag&$top=999"
    seen=set()
    found={}
    try:
        for _ in range(limit):
            if not isinstance(url,str) or not url.startswith(root+"?") or "#" in url or url in seen:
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
                if key in found or "remoteItem" in item or "deleted" in item:
                    return set()
                found[key]=item.get("eTag")
            if "@odata.nextLink" not in page:
                return {index for key,(index,tag) in expected.items() if found.get(key)==tag}
            url=page["@odata.nextLink"]
    except HTTPError as error:
        if error.code not in (400,403,404,410,414):
            raise
        error.close()
    return set()
