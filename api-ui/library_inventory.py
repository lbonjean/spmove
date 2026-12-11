"""Read-only, deterministic library selection. No source mutation methods exist here."""
from source_inventory import GRAPH, segment, utc_instant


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


def tree(graph, drive, limit=None):
    """Finish enumeration before selecting the first N by relative path and stable ID."""
    base = GRAPH + "/drives/" + segment(drive)
    stack, documents, folders, ids, paths = [("root", "")], [], [], set(), set()
    while stack:
        parent, prefix = stack.pop()
        for item in pages(graph, base + "/" + parent + "/children?$select=id,name,eTag,file,folder,remoteItem,size"):
            path = prefix + component(item["name"])
            if item["id"] in ids or path.casefold() in paths or item.get("remoteItem"):
                raise ValueError("AmbiguousLibraryContents")
            ids.add(item["id"])
            paths.add(path.casefold())
            row = {"id":item["id"], "path":path, "etag":item.get("eTag")}
            if "folder" in item:
                folders.append(row)
                stack.append(("items/" + segment(item["id"]), path + "/"))
            elif "file" in item and item.get("eTag"):
                documents.append(row)
            else:
                raise ValueError("UnsupportedLibraryItem")
    documents.sort(key=lambda row: (row["path"], row["id"]))
    total = len(documents)
    if limit is not None:
        documents = documents[:limit]
        folders = [folder for folder in folders if any(doc["path"].startswith(folder["path"] + "/") for doc in documents)]
    folders.sort(key=lambda row: (row["path"].count("/"), row["path"], row["id"]))
    return {"documents":documents, "folders":folders, "available":total}


def revisions(graph, drive, row, mode):
    base = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(row["id"])
    versions = list(pages(graph, base + "/versions"))
    if not versions or len({v["id"] for v in versions}) != len(versions):
        raise ValueError("IncompleteRevisionInventory")
    versions.sort(key=lambda v: tuple(int(n) for n in v["id"].split(".")), reverse=True)
    if mode == "current":
        versions = versions[:1]
    selected = []
    for version in versions:
        author = (version.get("lastModifiedBy") or {}).get("user", {}).get("id")
        if not author or type(version.get("size")) is not int or version["size"] < 0:
            raise ValueError("IncompleteRevisionInventory")
        selected.append({"label":version["id"], "bytes":version["size"], "authorId":author,
                         "utc":utc_instant(version["lastModifiedDateTime"])})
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
