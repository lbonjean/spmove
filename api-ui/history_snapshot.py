"""Use fresh folder listings to bracket history reads for dense folders."""
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, wait

from dispatch_check import PAGE_SIZE, folder_items
from source_inventory import GRAPH, segment


def read_versions(pool, documents, read, pressure, *, refill):
    """Keep four readers busy within a bounded part of the uncommitted page."""
    active = {}
    index = 0
    while active or index < len(documents):
        # Drain on quota advice, then return to the ordinary four at a time.
        if not active or (refill and not (pressure and (pressure.low or pressure.status))):
            if pressure:
                pressure.check()
            # A single slow request may never cause unbounded lookahead.
            stop = min(len(documents), min(active.values(), default=index) + 8)
            while index < stop and len(active) < 4:
                active[pool.submit(read, documents[index])] = index
                index += 1
        finished, _ = wait(active, return_when=FIRST_COMPLETED)
        for task in finished:
            # Only a complete, validated page can be saved. Preserve delta order.
            documents[active.pop(task)]["versions"] = task.result()


def observe(reader, drive, hints, events, *, parent_count=None):
    """Hints select candidates only. Return no fields from the response itself."""
    groups = defaultdict(dict)
    for key, hint in hints.items():
        if events.get(key) is False:
            groups[hint["parentReference"]["id"]][key] = hint
    stats = {"requests": 0}
    confirmed = {}
    for parent, candidates in sorted(groups.items(), key=lambda entry: -len(entry[1])):
        limit = min(8 - stats["requests"], len(candidates) // 16)
        if not limit:
            break
        # Only the largest group can bring its normal parent read forward.
        # A count can rule out a listing, never confirm a single identity.
        if parent_count is not None and limit >= 4:
            count = parent_count(reader, parent)
            parent_count = None
            if type(count) is int and count > PAGE_SIZE * limit:
                continue
        fresh = folder_items(reader, drive, parent, candidates, limit, stats,
                             "id,name,parentReference,eTag,file,folder,package,remoteItem,size")
        for key, item in fresh.items():
            hint = candidates[key]
            location = item.get("parentReference")
            if (isinstance(location, dict) and location.get("driveId") == drive and location.get("id") == parent
                    and isinstance(item.get("file"), dict) and "folder" not in item and "package" not in item
                    and item.get("name") == hint["name"] and item.get("eTag") == hint["eTag"]
                    and type(item.get("size")) is int and item["size"] == hint["size"]):
                confirmed[key] = hint
    return confirmed


def validate(reader, pool, drive, before, events):
    """Ambiguity or a missing file requires the regular post-read ETag check."""
    after = observe(reader, drive, before, events)

    def check(key):
        url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(key)
        if reader.metadata(url + "?$select=eTag").get("eTag") != before[key]["eTag"]:
            raise ValueError("SourceChanged")

    remaining = [key for key in before if key not in after]
    for index in range(0, len(remaining), 4):
        list(pool.map(check, remaining[index:index+4]))
