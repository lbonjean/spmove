"""Measure whether a narrow source list query can check adjacent mail items."""
from http.client import HTTPException
from time import monotonic
from urllib.error import HTTPError
from uuid import UUID

from source_inventory import GRAPH, segment, validate_drive

FIELDS="id,eTag,file,remoteItem,size,parentReference,name"


def exact(row,item,drive):
    from library_job import matches_delta_file
    return (isinstance(item,dict) and row.get("deltaparent") and row.get("etag")
            and item.get("eTag")==row["etag"] and type(item.get("size")) is int
            and not any(k in item for k in ("remoteItem","folder","package","deleted"))
            and matches_delta_file(row,item,drive))


def observe(reader,site,drive,rows,field):
    """Only numeric counts escape the probe. It cannot authorize publication."""
    first=rows[0]
    validate_drive(reader,site,drive)
    item=reader.metadata(GRAPH+"/drives/"+segment(drive)+"/items/"+segment(first["id"])
                         +"?$select="+FIELDS+",sharepointIds")
    if not exact(first,item,drive):
        return {"result":"anchor"}
    identifiers=item["sharepointIds"]
    _,collection,web=site.split(",")
    if UUID(identifiers["siteId"])!=UUID(collection) or UUID(identifiers["webId"])!=UUID(web):
        return {"result":"binding"}
    listing=str(UUID(identifiers["listId"]))
    number=int(identifiers["listItemId"])
    if not 1<=number<=2147483647:
        return {"result":"number"}
    if getattr(getattr(reader,"pressure",None),"low",False):
        return {"result":"quota"}
    low,high=max(1,number-63),min(2147483647,number+64)
    # One indexed field only. Do not opt in to unindexed queries or follow
    # continuations. Keep the list and site bound to the exact drive item.
    bounds=(f"fields/ID ge {low} and fields/ID le {high}" if field
            else f"id ge '{low}' and id le '{high}'")
    url=(GRAPH+"/sites/"+segment(site)+"/lists/"+listing+"/items?$select=id,driveItem"
         +"&$expand=driveItem($select="+FIELDS+")&$filter="+segment(bounds)+"&$top=128")
    start=monotonic()
    page=reader.metadata(url)
    elapsed=round((monotonic()-start)*1000)
    values=page["value"]
    if not isinstance(values,list) or len(values)>128 or "@odata.nextLink" in page:
        return {"result":"page"}
    indexed={}
    keys=set()
    for entry in values:
        n=int(entry["id"])
        if not low<=n<=high or n in keys:
            return {"result":"range"}
        keys.add(n)
        current=entry.get("driveItem") or {}
        identity=current.get("id")
        if (n==number)!=(identity==first["id"]):
            return {"result":"identity"}
        if identity:
            if identity in indexed:
                return {"result":"identity"}
            indexed[identity]=current
    if number not in keys or not exact(first,indexed.get(first["id"]),drive):
        return {"result":"projection"}
    matches=[int(bool(exact(r,indexed.get(r["id"]),drive))) for r in rows]
    return dict(result="complete",returned=len(values),matched=sum(matches),
                first24=sum(matches[:24]),elapsedMs=elapsed)


def probe(job,progress,pending):
    """At most one observation per query form in a current metadata pass."""
    cursor=progress["sync"]
    results=cursor.get("sourceWindows",[])
    if (job.state.get("sync")!="current" or cursor.get("mode")!="current"
            or vars(job).get("transfer_limits",{}).get("trustImport") is not True
            or vars(job).get("download_paused") or job.state.get("limited")
            or len(results)>=2 or (results and results[-1].get("result")!="HTTP400")):
        return
    for data in pending:
        if data["step"]!="status" or data.get("limited") or data.get("error"):
            continue
        local=data["local"]
        work=local["package"]
        state=work.get("import",{})
        rows=local["batch"]["documents"]
        if (state.get("phase")!="submitted" or not state.get("importid") or not state.get("trustImport")
                or work.get("deferred") or len(rows)<100 or work["ids"]!=[r["id"] for r in rows]
                or not rows[0].get("deltaparent") or not rows[0]["path"].casefold().endswith(".eml")):
            continue
        try:
            result=observe(job.source(),job.state["sourcesite"],job.state["sourcedrive"],rows,not results)
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            result=dict(result="HTTP"+str(error.code))
        except (HTTPException,OSError,ValueError,TypeError,KeyError,AttributeError,IndexError):
            result=dict(result="unavailable")
        cursor.setdefault("sourceWindows",[]).append(result)
        job.checkpoint(progress)
        return
