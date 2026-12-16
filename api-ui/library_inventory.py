"""Read-only, deterministic library selection. No source mutation methods exist here."""
from source_inventory import GRAPH, children_page, segment, utc_instant, revision_identity, version_pages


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


def start_scan(drive, rules=None):
    scan = {"base": GRAPH + "/drives/" + segment(drive), "pending": [["root", "", []]],
            "next": None, "seen": [], "documents": 0, "parts": []}
    if rules is not None:
        from selection_rules import digest
        # A re-inclusion is an independent root. No children read is needed
        # for the excluded folder that contains it.
        scan.update(scope=digest(rules.rules),identities={},paths={},
                    pending=[dict(id=r["id"],seed=True) for r in reversed(rules.rules) if r["include"]])
    return scan


def selected_page(source, scan, rules):
    """Read one selected folder page or a bounded group of isolated files."""
    from selection_rules import FIELDS, digest
    from document_import import ImportFailure
    if (scan.get("scope")!=digest(rules.rules) or source.base!=scan["base"]
            or source.drive!=rules.drive):
        raise ImportFailure("InvalidSelection")
    pending = scan["pending"]
    rows, children, additions, paths = [], [], {}, {}

    def admit(entry, shell=False):
        if not entry["path"]:
            return False
        key, path = entry["id"], "/".join(entry["path"])
        signature = digest([path,entry["ancestors"],entry["kind"],entry["etag"]])
        previous = additions.get(key) or scan["identities"].get(key)
        occupied = paths.get(path.casefold()) or scan["paths"].get(path.casefold())
        if previous and previous!=signature or occupied and occupied!=key:
            raise ImportFailure("AmbiguousLibraryContents")
        if previous:
            return False
        if not entry["etag"]:
            raise ImportFailure("IncompleteEnumeration")
        additions[key], paths[path.casefold()] = signature,key
        details = {"ancestors":entry["ancestors"]}
        if shell:
            details["shell"] = True
        if entry["kind"]=="file":
            details["size"] = entry.get("size")
        rows.append([key,path,entry["etag"],entry["kind"]=="folder",details])
        return True

    consumed = 0
    next_link, seen = None, []
    for head in reversed(pending):
        entry = source.resolve(head["id"])
        if consumed and entry["kind"]!="file":
            break
        if not rules.matches(entry):
            raise ImportFailure("SelectionReviewRequired")
        if head.get("seed"):
            for key in entry["ancestors"]:
                ancestor = source.resolve(key)
                admit(ancestor, shell=not rules.matches(ancestor))
            admit(entry)
        elif head["path"]!=entry["path"] or head["ancestors"]!=entry["ancestors"]:
            raise ImportFailure("SelectionReviewRequired")
        consumed += 1
        if entry["kind"]=="file":
            if not head.get("seed") or scan.get("next"):
                raise ImportFailure("InvalidSelection")
            if consumed==100:
                break
            continue

        route = source.base + "/items/" + segment(entry["id"]) + "/children"
        url = scan["next"] or route + "?$select=" + FIELDS + "&$top=100"
        if not children_page(route,url) or url in scan["seen"]:
            raise ImportFailure("IncompleteEnumeration")
        reply = source.read(url)
        if not isinstance(reply.get("value"),list) or len(reply["value"])>100:
            raise ImportFailure("IncompleteEnumeration")
        for item in reply["value"]:
            child = source.child(entry,item)
            if rules.matches(child) and admit(child) and child["kind"]=="folder":
                children.append(dict(id=child["id"],path=child["path"],ancestors=child["ancestors"]))
        if "@odata.nextLink" in reply:
            next_link = reply["@odata.nextLink"]
            seen = [*scan["seen"],url]
            if not children_page(route,next_link) or next_link in seen:
                raise ImportFailure("IncompleteEnumeration")
            children.append(dict(id=entry["id"],path=entry["path"],ancestors=entry["ancestors"]))
        break
    # Keep the caller's cursor intact until the complete page is safe.
    del pending[-consumed:]
    pending.extend(children)
    scan.update(next=next_link,seen=seen)
    scan["identities"].update(additions)
    scan["paths"].update(paths)
    scan["documents"] += sum(not row[3] for row in rows)
    return rows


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
    for identity, path, etag, folder, *extra in rows:
        key = path.casefold()
        if identity in ids or key in paths:
            raise ValueError("AmbiguousLibraryContents")
        ids.add(identity)
        paths.add(key)
        row = dict(id=identity,path=path,etag=etag)
        if extra:
            row.update(extra[0])
        (folders if folder else documents).append(row)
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
