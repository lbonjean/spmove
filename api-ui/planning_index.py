"""Ephemeral absence hints for package planning. Never use them to publish."""
from collections import Counter

from copy_pressure import CoordinatorPressure
from copy_timing import add, timed
from dispatch_check import MAIL_PAGES, MIN_PER_PAGE, NORMAL_PAGES, PAGE_SIZE, large_mail
from source_inventory import GRAPH, children_page, segment
from document_import import ImportFailure


def planning_paused(job):
    # A shallow planning copy shares the guard with its leased coordinator.
    pressure=getattr(getattr(job,"guard",None),"pressure",None)
    return isinstance(pressure,CoordinatorPressure) and vars(pressure.job).get("destination_paused") is True


def folder_names(job, folder, pages=2, *, totals=None):
    drive = job.state["destdrive"]
    root = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(folder) + "/children"
    url = root + "?$select=id,name,parentReference&$top="+str(PAGE_SIZE)
    visited, names, ids = set(), set(), set()
    for _ in range(pages):
        if planning_paused(job) or not children_page(root,url) or url in visited:
            return None
        visited.add(url)
        try:
            if totals is None:
                page = job.request("plan-folder",url)
            else:
                add(totals,"requests",1)
                page = job.request("plan-folder",url,page_totals=totals)
        except ImportFailure as error:
            if error.code in ("HTTP400","HTTP403","HTTP404","HTTP410"):
                return None
            raise
        if (not isinstance(page,dict) or not isinstance(page.get("value"),list)
                or len(page["value"])>PAGE_SIZE or planning_paused(job)):
            return None
        for item in page["value"]:
            if (not isinstance(item,dict) or item.get("remoteItem") is not None
                    or "deleted" in item or "@removed" in item):
                return None
            ref = item.get("parentReference")
            name,identity = item.get("name"),item.get("id")
            if (not isinstance(ref,dict) or ref.get("driveId")!=drive or ref.get("id")!=folder
                    or not isinstance(identity,str) or not identity or identity in ids
                    or not isinstance(name,str) or not name or "/" in name or "\\" in name
                    or name.casefold() in names or len(ids)>=PAGE_SIZE*pages):
                return None
            names.add(name.casefold())
            ids.add(identity)
        if "@odata.nextLink" not in page:
            return names
        url = page["@odata.nextLink"]
    return None


def mail_budget(job, rows):
    """Size one destination read from the largest eligible group, never infer absence from the source."""
    state=job.state
    if (state.get("sync")!="current" or state.get("versionmode")!="current" or state.get("limited")
            or state.get("limit") or vars(job).get("pipeline_enabled") is not True
            or vars(job).get("queue_coordinator") is not True
            or vars(job).get("transfer_limits",{}).get("trustImport") is not True
            or len(rows)<128 or planning_paused(job)):
        return None,0
    groups=Counter()
    for row in rows:
        if (large_mail(row) and row.get("etag") and isinstance(row.get("deltaparent"),str)
                and row["deltaparent"] and not row.get("serial") and not row.get("omission")):
            groups[row["path"].rpartition("/")[0],row["deltaparent"],row["parentcount"]]+=1
    if not groups:
        return None,0
    (parent,_,count),size=groups.most_common(1)[0]
    if size<128:
        return None,0
    return parent,min(MAIL_PAGES,size//MIN_PER_PAGE,(count+PAGE_SIZE-1)//PAGE_SIZE)


def absence_probe(job, rows, folders):
    """List dense parents lazily, bounded to one selection attempt."""
    counts=Counter(r["path"].rpartition("/")[0] for r in rows)
    large,budget=mail_budget(job,rows)
    metrics=vars(job).get("planning_stats")
    cache={}

    def absent(path):
        parent,_,leaf = path.rpartition("/")
        folder = folders.get(parent,{})
        if (counts[parent]<8 or not folder.get("id") or folder.get("blocked")
                or (parent and folder.get("nameverified") is not True)):
            return False
        if parent not in cache:
            pages=min(NORMAL_PAGES,max(2,counts[parent]//16))
            if parent==large and budget>pages:
                totals=metrics.setdefault("largeTarget",{}) if metrics is not None else {}
                add(totals,"attempts",1)
                with timed(totals,"elapsed"):
                    names=folder_names(job,folder["id"],budget,totals=totals)
                add(totals,"incomplete" if names is None else "complete",1)
                cache[parent]=names
            else:
                cache[parent]=folder_names(job,folder["id"],pages)
        names=cache[parent]
        missing=names is not None and leaf.casefold() not in names
        if parent==large and budget>NORMAL_PAGES and metrics is not None:
            add(metrics["largeTarget"],"absent" if missing else "individual",1)
        return missing

    return absent
