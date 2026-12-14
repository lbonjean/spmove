"""Ephemeral absence hints for package planning. Never use them to publish."""
from collections import Counter

from copy_pressure import CoordinatorPressure
from source_inventory import GRAPH, children_page, segment
from trial_import import TrialError


def planning_paused(job):
    # A shallow planning copy shares the guard with its leased coordinator.
    pressure=getattr(getattr(job,"guard",None),"pressure",None)
    return isinstance(pressure,CoordinatorPressure) and vars(pressure.job).get("destination_paused") is True


def folder_names(job, folder, pages=2):
    drive = job.state["destdrive"]
    root = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(folder) + "/children"
    url = root + "?$select=id,name,parentReference&$top=999"
    visited, names, ids = set(), set(), set()
    for _ in range(pages):
        if planning_paused(job) or not children_page(root,url) or url in visited:
            return None
        visited.add(url)
        try:
            page = job.request("plan-folder",url)
        except TrialError as error:
            if error.code in ("HTTP400","HTTP403","HTTP404","HTTP410"):
                return None
            raise
        if not isinstance(page,dict) or not isinstance(page.get("value"),list):
            return None
        for item in page["value"]:
            if not isinstance(item,dict):
                return None
            ref = item.get("parentReference")
            name,identity = item.get("name"),item.get("id")
            if (not isinstance(ref,dict) or ref.get("driveId")!=drive or ref.get("id")!=folder
                    or not isinstance(identity,str) or not identity or identity in ids
                    or not isinstance(name,str) or not name or name.casefold() in names or len(ids)>=999*pages):
                return None
            names.add(name.casefold())
            ids.add(identity)
        if "@odata.nextLink" not in page:
            return names
        url = page["@odata.nextLink"]
    return None


def absence_probe(job, rows, folders):
    """List dense parents lazily, bounded to one selection attempt."""
    counts=Counter(r["path"].rpartition("/")[0] for r in rows)
    cache={}

    def absent(path):
        parent,_,leaf = path.rpartition("/")
        folder = folders.get(parent,{})
        if (counts[parent]<8 or not folder.get("id") or folder.get("blocked")
                or (parent and folder.get("nameverified") is not True)):
            return False
        if parent not in cache:
            pages=min(8,max(2,counts[parent]//16))
            cache[parent]=folder_names(job,folder["id"],pages)
        names=cache[parent]
        return names is not None and leaf.casefold() not in names

    return absent
