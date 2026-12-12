"""Read-only classification of suspected notebook folders in a failed page."""
from collections import Counter

from source_inventory import GRAPH, segment


def classify(source, drive, parent, budget, seen):
    """Check only the observed subtree. Treat incomplete checks as unknown."""
    if parent in seen or budget[0] <= 0:
        return "unknown"
    seen.add(parent)
    budget[0] -= 1
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(parent)
    toc = 0
    for item in source.collection(url + "/children?$select=id,name,file,folder,remoteItem,parentReference"):
        if (item.get("remoteItem") or item.get("parentReference",{}).get("id") != parent
                or item["parentReference"].get("driveId",drive) != drive):
            return "unknown"
        if "folder" in item:
            child = classify(source,drive,item["id"],budget,seen)
            if child != "candidate":
                return child
        elif "file" in item:
            name = item["name"].lower()
            if not name.endswith((".one",".onetoc2",".onetemp")):
                return "mixed"
            toc += name.endswith(".onetoc2")
        else:
            return "unknown"
    return "candidate" if toc == 1 else "mixed"


def check(job, page):
    """Report only counts, never paths, identifiers or provider responses."""
    drive = job.state["sourcedrive"]
    source = job.source()
    counts = Counter()
    seen = set()
    budget = [24]
    # Inspect ancestors before their nested sections even if delta emitted a
    # child first. Never count descendants of an observed notebook twice.
    for row in sorted(page["documents"], key=lambda r:r["path"].count("/")):
        if (not row["path"].lower().endswith(".onetoc2")
                or page["outcomes"].get(row["id"],{}).get("outcome") != "failed"):
            continue
        item = source.metadata(GRAPH + "/drives/" + segment(drive) + "/items/" +
                               segment(row["id"]) + "?$select=id,eTag,parentReference")
        ref = item["parentReference"]
        if item["id"] != row["id"] or item.get("eTag") != row["etag"] or ref.get("driveId") != drive:
            counts["changed"] += 1
            continue
        if ref["id"] not in seen:
            result = classify(source,drive,ref["id"],budget,seen)
            counts[result] += 1
            if result == "candidate":
                folder = source.metadata(GRAPH + "/drives/" + segment(drive) + "/items/" +
                                         segment(ref["id"]) + "?$select=id,package")
                if folder.get("id") == ref["id"] and (folder.get("package") or {}).get("type") == "oneNote":
                    counts["tagged"] += 1
    return ",".join(f"{key}={value}" for key,value in sorted(counts.items())) or "none"
