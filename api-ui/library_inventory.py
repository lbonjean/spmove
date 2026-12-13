"""Read-only, deterministic library selection. No source mutation methods exist here."""
from source_inventory import GRAPH, segment, utc_instant, revision_identity, version_pages


def options(mode, limit):
    if mode not in ("history", "current"):
        raise ValueError("Kies alle versies of alleen de huidige versie.")
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("De documentlimiet moet een positief geheel getal zijn.")
    return mode, limit


def pages(graph, url):
    seen = set()
    while url:
        if not url.startswith(GRAPH + "/") or url in seen:
            raise ValueError("IncompleteEnumeration")
        seen.add(url)
        page = graph.metadata(url)
        if not isinstance(page.get("value"), list):
            raise ValueError("IncompleteEnumeration")
        yield from page["value"]
        url = page.get("@odata.nextLink")


def component(name):
    if (not isinstance(name, str) or not name or name in (".", "..")
            or any(c in name for c in "/\\") or any(ord(c) < 32 for c in name)):
        raise ValueError("InvalidLibraryPath")
    return name


def start_scan(drive):
    return {"base": GRAPH + "/drives/" + segment(drive), "pending": [["root", "", []]],
            "next": None, "seen": [], "documents": 0, "parts": []}


def scan_page(graph, scan):
    """Advance the private traversal cursor only after validating a complete page."""
    parent, prefix, ancestors = scan["pending"][-1]
    url = scan["next"] or (scan["base"] + "/" + parent +
                           "/children?$select=id,name,eTag,file,folder,remoteItem,size")
    if not url.startswith(GRAPH + "/") or url in scan["seen"]:
        raise ValueError("IncompleteEnumeration")
    page = graph.metadata(url)
    if not isinstance(page.get("value"), list):
        raise ValueError("IncompleteEnumeration")
    next_url = page.get("@odata.nextLink")
    if "@odata.nextLink" in page and (not isinstance(next_url, str) or not next_url.startswith(GRAPH + "/")
                                      or next_url == url or next_url in scan["seen"]):
        raise ValueError("IncompleteEnumeration")
    rows, children = [], []
    for item in page["value"]:
        path = prefix + component(item["name"])
        identity = item.get("id")
        if not isinstance(identity, str) or not identity or identity in ancestors or item.get("remoteItem"):
            raise ValueError("AmbiguousLibraryContents")
        if ("folder" in item) == ("file" in item) or ("file" in item and not item.get("eTag")):
            raise ValueError("UnsupportedLibraryItem")
        if "folder" in item:
            children.append(["items/" + segment(identity), path + "/", ancestors + [identity]])
        rows.append([identity, path, item.get("eTag"), "folder" in item])
    scan["pending"].pop()
    scan["pending"].extend(children)
    if next_url:
        scan["pending"].append([parent, prefix, ancestors])
        scan["seen"].append(url)
    else:
        scan["seen"] = []
    scan["next"] = next_url
    scan["documents"] += len(rows) - len(children)
    return rows


def scan_group(graph, scan, pool):
    """Advance up to four independent folder cursors as one transaction."""
    pending = scan["pending"]
    if scan["next"] or (len(pending) == 1 and len(pending[-1]) == 3):
        return scan_page(graph, scan)
    group = pending[-4:]

    def read(entry):
        cursor = dict(base=scan["base"], pending=[entry[:3]], documents=0,
                      next=entry[3] if len(entry) == 5 else None,
                      seen=list(entry[4]) if len(entry) == 5 else [])
        rows = scan_page(graph, cursor)
        if cursor["next"]:
            cursor["pending"][-1].extend([cursor["next"], cursor["seen"]])
        return rows, cursor["pending"], cursor["documents"]

    # No shared progress changes until every response has passed validation.
    results = list(pool.map(read, group))
    del pending[-len(group):]
    rows = []
    for page, children, count in results:
        pending.extend(children)
        scan["documents"] += count
        rows.extend(page)
    return rows


def select_tree(rows, limit):
    """Validate identities across all pages before applying a deterministic cap."""
    documents, folders, ids, paths = [], [], set(), set()
    for identity, path, etag, folder in rows:
        key = path.casefold()
        if identity in ids or key in paths:
            raise ValueError("AmbiguousLibraryContents")
        ids.add(identity)
        paths.add(key)
        (folders if folder else documents).append({"id":identity, "path":path, "etag":etag})
    del ids, paths
    documents.sort(key=lambda row: (row["path"], row["id"]))
    total = len(documents)
    if limit is not None:
        documents = documents[:limit]
        ancestors = set()
        for row in documents:
            parent = row["path"].rpartition("/")[0]
            while parent and parent not in ancestors:
                ancestors.add(parent)
                parent = parent.rpartition("/")[0]
        folders = [folder for folder in folders if folder["path"] in ancestors]
    folders.sort(key=lambda row: (row["path"].count("/"), row["path"], row["id"]))
    return {"documents":documents, "folders":folders, "available":total}


def tree(graph, drive, limit=None):
    scan = start_scan(drive)

    def rows():
        while scan["pending"]:
            yield from scan_page(graph, scan)

    return select_tree(rows(), limit)


def revision_metadata(graph, drive, row, mode):
    base = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(row["id"])
    versions = list(version_pages(graph, base + "/versions"))
    if not versions:
        raise ValueError("NoRevisionsReturned")
    if len({v["id"] for v in versions}) != len(versions):
        raise ValueError("DuplicateRevisionLabel")
    versions.sort(key=lambda v: tuple(int(n) for n in v["id"].split(".")), reverse=True)
    if mode == "current":
        versions = versions[:1]
    selected = []
    for version in versions:
        author = revision_identity(graph, base, version)
        if type(version.get("size")) is not int or version["size"] < 0:
            raise ValueError("RevisionSizeUnavailable")
        selected.append({"label":version["id"], "bytes":version["size"], **author,
                         "utc":utc_instant(version["lastModifiedDateTime"])})
    return selected


def revisions(graph, drive, row, mode):
    selected = revision_metadata(graph, drive, row, mode)
    base = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(row["id"])
    if graph.metadata(base + "?$select=eTag")["eTag"] != row["etag"]:
        raise ValueError("SourceChanged")
    return selected


def compatible(documents, settings, mode="history"):
    if not settings["EnableVersioning"] or settings.get("ForceCheckout"):
        return False
    if mode == "current":
        return True
    return all(sum(v["label"].endswith(".0") for v in row["versions"]) <= int(settings["MajorVersionLimit"])
               and (settings["EnableMinorVersions"] or all(v["label"].endswith(".0") for v in row["versions"]))
               for row in documents)
