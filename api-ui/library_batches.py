"""Bound the working set of large inventories and keep their evidence immutable."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import time
import urllib.error

from azure.core.exceptions import ResourceNotFoundError
import folder_metadata
import graph_metadata
import library_document
import library_package
import selection_scope
from selection_rules import digest
from library_inventory import revisions, revision_metadata, compatible
from source_inventory import GRAPH, segment
from document_import import ImportFailure

SIZE = 64
KINDS = ("documents", "folders")


def partition(job, selection):
    if sum(len(selection[k]) for k in KINDS) <= SIZE:
        return selection
    # Store many source pages per selection blob. The immutable revision evidence
    # stays separate so a retry needs to recover only one small transaction.
    block = SIZE * 64
    index = {"pageSize": SIZE, "blockSize": block, "available": selection["available"]}
    for kind in KINDS:
        rows = selection[kind]
        index[kind] = len(rows)
        for offset in range(0, len(rows), block):
            job.check_cancel()
            if getattr(job, "guard", None):
                job.guard()
            job.report(f"blocks/{kind}/{offset}.json", rows[offset:offset + block])
    return index


def accepts(frozen, settings, mode):
    if "pageSize" not in frozen:
        return compatible(frozen["documents"], settings, mode)
    return (compatible([], settings, mode) and
            (mode == "current" or (frozen["major"] <= int(settings["MajorVersionLimit"])
                                   and (not frozen["minor"] or settings["EnableMinorVersions"]))))


def preview_versions(source, drive, row, mode):
    """Allow one fresh read before freezing a page, only at the original path."""
    try:
        return revisions(source, drive, row, mode)
    except ValueError as error:
        if str(error) != "SourceChanged":
            raise
    return refreshed_versions(source, drive, row, mode)


def refreshed_versions(source, drive, row, mode):
    path = "/".join(segment(part) for part in row["path"].split("/"))
    url = GRAPH + "/drives/" + segment(drive) + "/root:/" + path + "?$select=id,eTag,file,remoteItem"
    item = source.metadata(url)
    if (item.get("id") != row["id"] or not item.get("eTag") or "file" not in item
            or item.get("remoteItem") is not None):
        raise ValueError("SourceChanged")
    current = dict(row, etag=item["eTag"])
    versions = revisions(source, drive, current, mode)
    row["etag"] = current["etag"]
    return versions


def dense_folders(rows):
    groups = {}
    for row in rows:
        groups.setdefault(row["path"].rpartition("/")[0], []).append(row)
    return {path:group for path, group in groups.items() if len(group) >= 8}


def verify_group(source, drive, parent, group, mode, check_cancel, progress=None):
    """Match post-read ETags by exact ID and name. Never infer absence from a partial list."""
    root = GRAPH + "/drives/" + segment(drive) + "/root"
    if parent:
        root += ":/" + "/".join(segment(part) for part in parent.split("/")) + ":"
    first = root + "/children?$select=id,name,eTag,file,remoteItem&$orderby=name"
    # Retain a paging hint only. Always refetch after the version reads.
    hint = (progress or {}).get("folderhint", {})
    url = hint.get("url") if hint.get("parent") == parent else None
    if not url or not url.startswith(GRAPH + "/"):
        url = first
    best, hits = None, 0
    remaining = {row["id"]:row for row in group}
    # A very large folder can cost more to enumerate than direct checks.
    for _ in range(3):
        check_cancel()
        try:
            page = source.metadata(url)
        except urllib.error.HTTPError as error:
            if error.code not in (400, 404, 410, 414):
                raise
            error.close()
            if url != first:
                url = first
                continue
            break
        before = len(remaining)
        for item in page["value"]:
            row = remaining.get(item.get("id"))
            if not row:
                continue
            if (item.get("name") != row["path"].rsplit("/", 1)[-1] or "file" not in item
                    or item.get("remoteItem") or not item.get("eTag")):
                raise ValueError("SourceChanged")
            if item["eTag"] != row["etag"]:
                row["versions"] = refreshed_versions(source, drive, row, mode)
            del remaining[row["id"]]
        matched = before - len(remaining)
        if matched and matched >= hits:
            best, hits = url, matched
        url = page.get("@odata.nextLink")
        if not remaining or not url or not url.startswith(GRAPH + "/"):
            break
    if progress is not None:
        resume = best or url
        progress.pop("folderhint", None)
        if resume and resume != first and resume.startswith(GRAPH + "/"):
            progress["folderhint"] = {"parent":parent, "url":resume}
    return list(remaining.values())


def verify_single(source, drive, row, mode):
    url = GRAPH + "/drives/" + segment(drive) + "/items/" + segment(row["id"]) + "?$select=eTag"
    if source.metadata(url)["eTag"] != row["etag"]:
        row["versions"] = refreshed_versions(source, drive, row, mode)
    return {}


def read_page(job, source, index, kind, offset, columns, pool, progress):
    name = f"inventory/{kind}/{offset}.json"
    try:
        page = job.saved(name)
    except ResourceNotFoundError:
        drive = job.state["sourcedrive"]
        block = index.get("blockSize")
        if block:
            base = offset - offset % block
            key = f"blocks/{kind}/{base}.json"
            if getattr(job, "_block_key", None) != key:
                job._block = job.saved(key)
                job._block_key = key
            rows = job._block[offset - base:offset - base + index["pageSize"]]
        else:
            rows = job.saved(f"selection/{kind}/{offset}.json")

        warnings = {}
        partial = progress.get("partial", {})
        if partial.get("name") == name:
            for i, row in enumerate(rows):
                previous = partial["rows"].get(row["id"])
                if previous and previous["path"] == row["path"]:
                    rows[i] = previous
        # A collection read for a dense set of isolated files could enumerate
        # siblings beneath an explicit exclusion. Check those files by ID.
        groups = dense_folders(rows) if kind=="documents" and not selection_scope.selected(job.state) else {}
        mode = job.state["versionmode"]

        def read(row):
            warnings = {}
            selection_scope.member(job,row,folder=kind=="folders")
            if kind == "documents":
                if row["path"].rpartition("/")[0] in groups:
                    row["versions"] = revision_metadata(source, drive, row, mode)
                else:
                    row["versions"] = preview_versions(source, drive, row, mode)
            elif not row.get("shell"):
                row["attributes"] = folder_metadata.snapshot(source, drive, row, columns, warnings)
            return warnings

        pending = iter(row for row in rows if kind != "documents" or not row.get("versions"))
        running = set()
        def process(pending, action):
            nonlocal running
            while True:
                job.check_cancel()
                while len(running) < 4:
                    row = next(pending, None)
                    if row is None:
                        break
                    running.add(pool.submit(action, row))
                if not running:
                    break
                finished, running = wait(running, return_when=FIRST_COMPLETED)
                for task in finished:
                    warnings.update(task.result())
        try:
            process(pending, read)
            missing = []
            for parent, group in groups.items():
                missing.extend(verify_group(source, drive, parent, group, mode, job.check_cancel, progress))
            if missing:
                process(iter(missing), lambda row: verify_single(source, drive, row, mode))
            if groups:
                group_count = sum(len(group) for group in groups.values())
                grouped = group_count - len(missing)
                progress["groupverified"] = progress.get("groupverified", 0) + grouped
                progress["groupdirect"] = progress.get("groupdirect", 0) + len(missing)
        except (OSError, ImportFailure):
            if running:
                wait(running)
            if kind == "documents":
                progress["partial"] = {"name":name, "rows":{r["id"]:r for r in rows if r.get("versions")}}
                job.checkpoint(progress)
            raise
        page = {"rows": rows, "warnings": warnings}
        job.report(name, page)
    if len(page["rows"]) != min(index["pageSize"], index[kind] - offset):
        raise ImportFailure("IncompleteEnumeration")
    progress.pop("partial", None)
    return page


def selected_rows(rows, mode):
    if mode == "current":
        return [dict(row, versions=row["versions"][:1]) for row in rows]
    return rows


def preview(job, source, index, progress, save):
    totals = progress.setdefault("inventory", dict(documents=0, folders=0, versions=0,
        bytes=0, major=0, minor=False, warnings=0))
    deadline = time.monotonic() + 100
    # Resume inventories started before current-only totals were recorded.
    if "currentbytes" not in totals:
        amount = 0
        for offset in range(0, totals["documents"], index["pageSize"]):
            job.check_cancel()
            rows = job.saved(f"inventory/documents/{offset}.json")["rows"]
            amount += sum(row["versions"][0]["bytes"] for row in rows)
        totals["currentbytes"] = amount
    columns = None
    with graph_metadata.readers(source) as metadata, ThreadPoolExecutor(max_workers=4) as pool:
        for kind in KINDS:
            while totals[kind] < index[kind]:
                job.check_cancel()
                if time.monotonic() >= deadline:
                    return
                job.operation = "source-revisions" if kind == "documents" else "source-folder-fields"
                if kind == "folders" and columns is None:
                    try:
                        columns = folder_metadata.schema(source, job.state["sourcesite"], job.state["sourcedrive"])
                    except (ImportFailure, ValueError, OSError):
                        columns = {}
                        folder_metadata.warning(progress["warnings"], "", "*", "schema", "SourceFolderSchemaUnavailable")
                page = read_page(job, metadata, index, kind, totals[kind], columns, pool, progress)
                if selection_scope.selected(job.state):
                    totals.setdefault("inventorypages",{})[f"{kind}/{totals[kind]}"] = digest(page["rows"])
                if kind == "documents":
                    for row in page["rows"]:
                        versions = row["versions"]
                        totals["currentbytes"] += versions[0]["bytes"]
                        major = sum(v["label"].endswith(".0") for v in versions)
                        totals["major"] = max(totals["major"], major)
                        totals["minor"] |= major != len(versions)
                        totals["versions"] += len(versions)
                        totals["bytes"] += sum(v["bytes"] for v in versions)
                totals[kind] += len(page["rows"])
                totals["warnings"] += len(page["warnings"])
                job.checkpoint(progress)
                save("inventorying", stage="versions" if kind == "documents" else "folders",
                     scanned=str(totals["documents"]), scannedfolders=str(totals["folders"]),
                     selected=str(index["documents"]), available=str(index["available"]),
                     foldercount=str(index["folders"]), versioncount=str(totals["versions"]),
                     groupverified=str(progress.get("groupverified", 0)), groupdirect=str(progress.get("groupdirect", 0)),
                     currentbytes=str(totals["currentbytes"]), selectedbytes=str(totals["bytes"]), retries="0", retryafter="")
    settings = job.settings()
    if not int(settings["EffectiveBasePermissions"]["Low"]) & (1 << 30):
        raise ImportFailure("DestinationFullControlRequired")
    frozen = dict(index, **totals)
    job.report("library-inventory.json", frozen)
    save("preview", stage="preview", **selection_scope.inventory_marker(job,frozen),
         scanned=str(index["documents"]), selected=str(index["documents"]),
         available=str(index["available"]), foldercount=str(index["folders"]),
         selectedbytes=str(totals["bytes"]), versioncount=str(totals["versions"]),
         warnings=str(totals["warnings"] + len(progress["warnings"])),
         currentbytes=str(totals["currentbytes"]), currentcompatible="yes" if accepts(frozen, settings, "current") else "no",
         compatible="yes" if accepts(frozen, settings, job.state["versionmode"]) else "no")


def folder_key(path):
    from hashlib import sha256
    return "folders/" + sha256(path.encode()).hexdigest() + ".json"


def parent_target(job, progress, path):
    parent = path.rpartition("/")[0]
    if parent not in progress["folders"]:
        progress["folders"][parent] = job.saved(folder_key(parent))
    return progress["folders"][parent]


def inventory_rows(job, frozen, kind, offset):
    rows = job.saved(f"inventory/{kind}/{offset}.json")["rows"]
    if len(rows) != min(frozen["pageSize"], frozen[kind] - offset):
        raise ImportFailure("IncompleteEnumeration")
    if selection_scope.selected(job.state):
        if frozen.get("inventorypages",{}).get(f"{kind}/{offset}")!=digest(rows):
            raise ImportFailure("InvalidSelection")
        for row in rows:
            selection_scope.member(job,row,folder=kind=="folders")
    return rows


def prepare_folders(job, frozen, progress, save, deadline, reader):
    from source_inventory import GRAPH, segment
    from job_gate import check
    cursor = progress["copy"]
    if "" not in progress["folders"]:
        root = job.optional_item("")
        if not root or "folder" not in root:
            raise ImportFailure("DestinationRootUnavailable")
        progress["folders"][""] = {"id": root["id"], "created": False}
        job.checkpoint(progress)
    if cursor["folders"] == frozen["folders"]:
        return True
    source = job.source()
    try:
        columns = folder_metadata.schema(reader, job.state["destsite"], job.state["destdrive"])
    except (ImportFailure, ValueError):
        columns = {}
        folder_metadata.warning(progress["warnings"], "", "*", "schema", "DestinationFolderSchemaUnavailable")
    while cursor["folders"] < frozen["folders"]:
        check(job, force=True)
        offset = cursor["folders"]
        rows = inventory_rows(job,frozen,"folders",offset)
        for i, folder in enumerate(rows):
            if i < cursor.get("within", 0):
                continue
            if time.monotonic() >= deadline:
                return False
            path = folder["path"]
            selection_scope.member(job,folder,folder=True,current=vars(job).get("scope_source"))
            parent_target(job, progress, path)
            found = source.metadata(GRAPH + "/drives/" + segment(job.state["sourcedrive"]) +
                                    "/items/" + segment(folder["id"]) + "?$select=eTag")
            if found["eTag"] != folder["etag"]:
                raise ImportFailure("SourceFolderChangedSincePreview")
            if path not in progress["folders"]:
                if not job.prepare_folder(progress, path):
                    return False
                job.checkpoint(progress)
            target = progress["folders"][path]
            if not target.get("blocked") and not folder.get("shell"):
                folder_metadata.apply(job, job.state["destdrive"], folder, target, columns, progress["warnings"])
            job.report(folder_key(path), target)
            cursor["within"] = i + 1
            job.checkpoint(progress)
            if i % 8 == 0 or i + 1 == len(rows):
                save("preparing", stage="folders", scannedfolders=str(offset + i + 1), retries="0")
        cursor["folders"] += len(rows)
        cursor["within"] = 0
        archive(job, progress, "folders", offset)
    return True


def archive(job, progress, kind, offset):
    cursor = progress["copy"]
    outcomes = progress.get("outcomes", {})
    job.report(f"results/{kind}/{offset}.json", {"outcomes": outcomes, "warnings": progress["warnings"]})
    for result in outcomes.values():
        library_document.retain(job, result)
        cursor[result["outcome"]] += 1
        cursor["writtenbytes"] += result.get("written", 0)
    cursor["warnings"] += len(progress["warnings"])
    progress.update(folders={"":progress["folders"][""]}, outcomes={}, warnings={})
    job.checkpoint(progress)


def copy(job, frozen, progress, save, reader):
    from job_gate import check
    deadline = time.monotonic() + 100
    progress["inline"] = True
    cursor = progress.setdefault("copy", dict(documents=0, folders=0, created=0, skipped=0,
        conflicted=0, failed=0, writtenbytes=0, warnings=frozen["warnings"]))
    if not prepare_folders(job, frozen, progress, save, deadline, reader):
        return
    outcomes = progress.setdefault("outcomes", {})
    while cursor["documents"] < frozen["documents"]:
        check(job, force=True)
        offset = cursor["documents"]
        rows = inventory_rows(job,frozen,"documents",offset)
        rows = selected_rows(rows, job.state["versionmode"])
        for position, row in enumerate(rows):
            check(job)
            if "package" in progress:
                if not library_package.advance(job, progress, reviewed=rows):
                    job.summary(save, frozen, progress)
                    return
            if outcomes.get(row["id"], {}).get("outcome") == "indeterminate":
                job.summary(save, frozen, progress)
                return
            if outcomes.get(row["id"], {}).get("outcome"):
                continue
            if time.monotonic() >= deadline:
                return
            selection_scope.member(job,row,current=vars(job).get("scope_source"))
            parent_target(job, progress, row["path"])
            if row["id"] not in outcomes and library_package.start(job, progress, rows[position:]):
                if not library_package.advance(job, progress, reviewed=rows):
                    job.summary(save, frozen, progress)
                    return
                if outcomes[row["id"]].get("outcome"):
                    continue
            job.process_document(row, progress)
            job.checkpoint(progress)
            if not outcomes[row["id"]].get("outcome") or outcomes[row["id"]]["outcome"] == "indeterminate":
                job.summary(save, frozen, progress)
                return
            if offset + position + 1 < frozen["documents"]:
                job.summary(save, frozen, progress)
        cursor["documents"] += len(rows)
        archive(job, progress, "documents", offset)
        outcomes = progress["outcomes"]
    job.summary(save, frozen, progress)
