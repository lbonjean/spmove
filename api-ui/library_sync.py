"""One-pass library processing. Graph continuations stay in private storage."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, unquote

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError

import copy_timing
from copy_pressure import width
import folder_metadata
import failure_index
import history_exclusions
import history_packages
import history_snapshot
from parser_trial import prepare_history
import import_clock
import job_gate
import graph_metadata
import library_document
import library_package
import sync_recovery
import pipeline_parent
import pipeline_buffer
import selection_scope
import selection_pages
from library_inventory import component, compatible, revision_metadata, revisions
from library_job import DestinationReader, claim_destination
from source_inventory import GRAPH, segment
from trial_import import TrialError

MODES = ("current", "changes", "history")
COUNTS = ("created", "updated", "skipped", "conflicted", "failed")


def cursor_blob(job):
    if selection_scope.selected(job.state):
        raise TrialError("InvalidSelection")
    pair = [job.state[k] for k in ("sourcetenant","sourcesite","sourcedrive","desttenant","destsite","destdrive")]
    key = sha256(json.dumps(pair).encode()).hexdigest()
    return job.blobs.get_blob_client("jobs", "library-delta/" + key + ".json")


def checked_link(drive, link):
    if not isinstance(link, str) or not link.startswith(GRAPH + "/") or "#" in link:
        raise TrialError("InvalidDeltaLink")
    path = unquote(urlsplit(link).path)
    prefix = "/v1.0/drives/" + drive + "/"
    route = path.removeprefix(prefix).split("(", 1)[0].lower()
    if not path.startswith(prefix) or route not in ("root/delta", "root/microsoft.graph.delta") or "/../" in path:
        raise TrialError("InvalidDeltaLink")
    return link


def start(job):
    state = job.state
    if state["sync"] not in MODES:
        raise TrialError("InvalidSyncMode")
    if selection_scope.selected(state):
        return dict(link=selection_pages.start(job),mode=state["versionmode"],scopedigest=state["scopedigest"],
                    page=0,deleted=0,folders=0,warnings=0,closedIds={},writtenbytes=0,**dict.fromkeys(COUNTS,0))
    drive = state["sourcedrive"]
    try:
        snapshot = cursor_blob(job).download_blob()
        checkpoint = json.loads(snapshot.readall())
        etag = snapshot.properties.etag
    except ResourceNotFoundError:
        checkpoint, etag = {}, None
    if state["sync"] == "changes":
        if not checkpoint:
            raise TrialError("FullSyncRequired")
        link = checked_link(drive, checkpoint["link"])
        mode = checkpoint["mode"]
    else:
        mode = state["sync"]
        link = GRAPH + "/drives/" + segment(drive) + "/root/delta"
    if mode not in ("current","history"):
        raise TrialError("InvalidSyncMode")
    return dict(link=link, mode=mode, prior=etag, page=0, deleted=0, folders=0, warnings=0,closedIds={},
                writtenbytes=0, **dict.fromkeys(COUNTS, 0))


def promote(job, cursor):
    if cursor["failed"] or cursor["conflicted"] or cursor.get("blockedfolders"):
        return False
    if selection_scope.selected(job.state):
        from selection_feed import promote as promote_profile
        return promote_profile(job,cursor)
    job.guard()
    value = {"link":checked_link(job.state["sourcedrive"],cursor["end"]), "mode":cursor["mode"], "job":job.job}
    blob = cursor_blob(job)
    try:
        current = blob.download_blob()
        if json.loads(current.readall()) == value:
            return True
        if current.properties.etag != cursor["prior"]:
            raise TrialError("DeltaCheckpointChanged")
    except ResourceNotFoundError:
        if cursor["prior"] is not None:
            raise TrialError("DeltaCheckpointChanged") from None
    if gate := job_gate.of(job):
        gate.completing("completed", promote=True)
    kwargs = (dict(overwrite=True,etag=cursor["prior"],match_condition=MatchConditions.IfNotModified)
              if cursor["prior"] is not None else dict(overwrite=False))
    try:
        blob.upload_blob(json.dumps(value).encode(), **kwargs)
    except (ResourceExistsError, ResourceModifiedError):
        # A retry of the original conditional write can race a lost response.
        try:
            if json.loads(blob.download_blob().readall()) == value:
                return True
        except ResourceNotFoundError:
            pass
        raise TrialError("DeltaCheckpointChanged") from None
    return True


def read_delta(source, drive, cursor, *, files=None):
    try:
        page = source.metadata(checked_link(drive,cursor["link"]))
    except HTTPError as error:
        if error.code != 410:
            raise
        error.close()
        raise TrialError("DeltaExpiredFullSyncRequired") from None
    keys = [k for k in ("@odata.nextLink","@odata.deltaLink") if k in page]
    if len(keys) != 1 or not isinstance(page.get("value"),list):
        raise TrialError("IncompleteDelta")
    link = checked_link(drive,page[keys[0]])
    if keys[0] == "@odata.nextLink" and link == cursor["link"]:
        raise TrialError("IncompleteDelta")
    # Only the last event per ID can supply an observation. Never persist
    # arbitrary delta fields such as preauthenticated download URLs.
    events = {}
    for item in page["value"]:
        if not item.get("id"):
            raise TrialError("IncompleteDelta")
        events[item["id"]] = "deleted" in item
        if files is not None:
            files.pop(item["id"],None)
            ref=item.get("parentReference") or {}
            if (not any(k in item for k in ("deleted","folder","root","remoteItem","package"))
                    and isinstance(item.get("file"),dict) and isinstance(ref,dict)
                    and ref.get("driveId")==drive and isinstance(ref.get("id"),str) and ref["id"]
                    and isinstance(item.get("name"),str) and item["name"]
                    and isinstance(item.get("eTag"),str) and item["eTag"]
                    and type(item.get("size")) is int and item["size"]>=0):
                files[item["id"]]=dict(id=item["id"], name=item["name"], eTag=item["eTag"],
                                       size=item["size"], file={}, parentReference={"id":ref["id"]})
    return events, ("next" if keys[0]=="@odata.nextLink" else "end"), link


def resolve_page(job, cursor, progress):
    job_gate.check(job, force=True)
    if selection_scope.selected(job.state) or "scopedigest" in cursor:
        return selection_pages.resolve(job,cursor,progress)
    source, drive = job.source(), job.state["sourcedrive"]
    history = cursor["mode"]=="history" and job.state.get("sync")=="history"
    current=cursor["mode"]=="current" and job.state.get("sync")=="current"
    files = {} if history or current else None
    events, key, link = read_delta(source, drive, cursor, files=files)
    for identity in list(events):
        if not events[identity] and identity in cursor.get("closedIds",{}):
            del events[identity]
    closed=history_exclusions.exclude(cursor,events,progress)
    base = GRAPH + "/drives/" + segment(drive) + "/items/"
    parents = {}
    observed_parent = {}
    child_counts = {}
    pressure=getattr(source,"pressure",None) if current and vars(job).get("lookahead") else None

    def fetch(reader, identity):
        if files and identity in files:
            return files[identity]
        item = reader.metadata(base + segment(identity) + "?$select=id,name,parentReference,eTag,file,folder,remoteItem,root,size")
        if (item.get("id") != identity or item.get("remoteItem") or
                item.get("parentReference",{}).get("driveId",drive) != drive):
            raise TrialError("UnexpectedSourceIdentity")
        return item

    def parent_count(reader, identity):
        # This is the same live read used to build the path below. A stale
        # parent hint must not prevent a file from resolving in a new folder.
        if identity in files or identity in (".", ".."):
            return None
        try:
            item = fetch(reader,identity)
        except HTTPError as error:
            if error.code not in (400,403,404,410,414):
                raise
            error.close()
            return None
        if (isinstance(item.get("folder"),dict)
                and not any(k in item for k in ("file","package","deleted","remoteItem"))):
            observed_parent[identity] = item
            return item["folder"].get("childCount")

    def parent_path(identity, seen):
        if not identity or identity in seen:
            raise TrialError("InvalidSourceParent")
        if identity not in parents:
            folder = observed_parent.pop(identity,None) or fetch(source,identity)
            if "folder" not in folder:
                raise TrialError("InvalidSourceParent")
            count = (folder["folder"] or {}).get("childCount")
            if type(count) is int and count>=0:
                child_counts[identity]=count
            parents[identity] = "" if "root" in folder else (
                parent_path(folder["parentReference"]["id"],seen | {identity}) + component(folder["name"]) + "/")
        return parents[identity]

    def remember_folder(item,path):
        # A folder returned by the independent item GET can also be the
        # parent of later rows in this page. Never trust a delta path.
        if (current and item["id"] not in parents and isinstance(item.get("folder"),dict)
                and "file" not in item and not item.get("remoteItem")):
            parents[item["id"]]=path
            count=item["folder"].get("childCount")
            if type(count) is int and count>=0:
                child_counts[item["id"]]=count

    items = [i for i,deleted in events.items() if not deleted]
    documents, folders = [], []
    with graph_metadata.readers(source) as reader, ThreadPoolExecutor(max_workers=4) as pool:
        if history:
            files = history_snapshot.observe(reader,drive,files,events,parent_count=parent_count)
        for index in range(0,len(items),4):
            job_gate.check(job)
            group=items[index:index+4]
            if pressure and vars(pressure).get("source_yield_until",0)>time.time() and not pressure.status:
                # Cached delta files whose parents are known need no further request.
                if any(i not in files or files[i]["parentReference"]["id"] not in parents for i in group):
                    return False
            for item in pool.map(lambda identity: fetch(reader,identity),group):
                if "root" in item:
                    remember_folder(item,"")
                    continue
                path = parent_path(item["parentReference"]["id"],set()) + component(item["name"])
                row = dict(id=item["id"],path=path,etag=item.get("eTag"),workid=str(cursor["page"])+"/"+item["id"])
                if "folder" in item:
                    remember_folder(item,path+"/")
                    folders.append(row)
                elif "file" in item and row["etag"] and type(item.get("size")) is int and item["size"] >= 0:
                    row["versions"] = [{"bytes":item["size"]}]
                    if files and item["id"] in files:
                        parent=item["parentReference"]["id"]
                        if not history:
                            row["deltaparent"]=parent
                        elif parent in child_counts:
                            # A scheduling hint only. History candidates stay
                            # separate from the current-version delta shortcut.
                            row["historyparent"]=parent
                        if parent in child_counts:
                            row["parentcount"]=child_counts[parent]
                    documents.append(row)
                else:
                    raise TrialError("UnsupportedLibraryItem")
        if cursor["mode"] == "history":
            # Use the same bounded readers and retain delta order. No partial
            # page can be checkpointed if a version list or final ETag fails.
            def read_history(row):
                job_gate.check(job)
                if files and row["id"] in files:
                    return revision_metadata(reader,drive,row,"history")
                return revisions(reader,drive,row,"history")

            history_snapshot.read_versions(pool,documents,read_history,vars(source).get("pressure"),
                                           refill=history and not job.state.get("limited"))
            job_gate.check(job)
            if history and files:
                history_snapshot.validate(reader,pool,drive,files,events)
    progress["batch"] = {"documents":documents+closed,"folders":folders,"removed":[i for i in events if events[i]],key:link}
    job.checkpoint(progress)


def ensure_folder(job, progress, path):
    if path in progress["folders"]:
        return
    parent = path.rpartition("/")[0]
    ensure_folder(job,progress,parent)
    try:
        if progress["folders"][parent].get("blocked"):
            progress["folders"][path] = {"blocked":True}
        elif not job.prepare_folder(progress,path):
            raise TrialError("HTTP503")
    except TrialError as error:
        if error.code not in ("HTTP403","HTTP400","DestinationParentMismatch"):
            raise
        progress["folders"][path] = {"blocked":True}
        progress["warnings"][path+":access"] = error.code
    if progress["folders"][path].get("blocked"):
        progress["sync"]["blockedfolders"] = progress["sync"].get("blockedfolders",0)+1
        progress["warnings"][path+":folder"] = "DestinationFolderConflict"
    if progress["folders"][path].get("created"):
        # Persist ownership before any attribute write. Existing folders are read-only.
        job.checkpoint(progress)


def apply_folders(job, progress, deadline, save):
    batch = progress["batch"]
    if batch.get("processed",0) == len(batch["folders"]):
        return True
    def paused():
        return progress.get("pipeline") and (vars(job).get("destination_paused") or vars(job).get("download_paused"))
    if paused():
        return False
    source = job.source()
    schemas = []
    for graph, side in ((source,"source"),(DestinationReader(job),"dest")):
        try:
            schemas.append(folder_metadata.schema(graph,job.state[side+"site"],job.state[side+"drive"]))
        except (TrialError, ValueError, OSError):
            schemas.append({})
            folder_metadata.warning(progress["warnings"], "", "*", side, "FolderSchemaUnavailable")
    last_report = time.monotonic()
    def snapshot(folder):
        warnings = {}
        if folder.get("shell"):
            return {},warnings
        values = folder_metadata.snapshot(reader,job.state["sourcedrive"],folder,schemas[0],warnings)
        return values,warnings

    with graph_metadata.readers(source) as reader, ThreadPoolExecutor(max_workers=4) as pool:
        for index in range(batch.get("processed",0),len(batch["folders"]),4):
            job_gate.check(job)
            if time.monotonic() >= deadline or paused():
                job.checkpoint(progress)
                report(save,progress)
                return False
            group = batch["folders"][index:index+4]
            for folder in group:
                selection_scope.member(job,folder,folder=True)
            for folder,(values,warnings) in zip(group,pool.map(snapshot,group)):
                path = folder["path"]
                ensure_folder(job,progress,path)
                target = progress["folders"][path]
                if not target.get("blocked") and not folder.get("shell"):
                    progress["warnings"].update(warnings)
                    folder["attributes"] = values
                    folder_metadata.apply(job,job.state["destdrive"],folder,target,schemas[1],progress["warnings"])
                batch["processed"] = batch.get("processed",0)+1
            if time.monotonic()-last_report >= 20 or batch["processed"] == len(batch["folders"]):
                job.checkpoint(progress)
                report(save,progress)
                last_report = time.monotonic()
    return True


def field_warnings(warnings):
    return sum(isinstance(entry,dict) and "attribute" in entry for entry in warnings.values())


def report(save, progress, phase="preparing", **extra):
    cursor = progress["sync"]
    extra["servicehour"]=import_clock.hour(cursor)
    results = list(progress["outcomes"].values())
    if "exclusions" in cursor:
        extra["previouslyclosed"]=str(len(cursor["exclusions"].get("seen",{})))
    totals = {k:cursor[k]+sum(o.get("outcome")==k for o in results) for k in COUNTS}
    # A queued retry still represents an unresolved failure until its outcome is durable.
    for o in results:
        if o.get("retrying") and not o.get("outcome"):
            totals["conflicted" if o["retrying"]=="conflicted" else "failed"] += 1
    written = cursor["writtenbytes"]+sum(o.get("written",0) for o in results if o.get("outcome") in ("created","updated"))
    metadata=[o for o in results if o.get("outcome") in ("created","updated") and o.get("contentverified")=="metadata"]
    extra.update(sampledstopped=cursor.get("sampledstopped",""),metadataonly=str(cursor.get("metadataonly",0)+len(metadata)),
                 metadatabytes=str(cursor.get("metadatabytes",0)+sum(o.get("written",0) for o in metadata)),
                 sampled=str(cursor.get("sampled",0)+sum(bool(o.get("sampled")) and o.get("outcome")=="created" for o in results)))
    batch = progress.get("batch", {})
    processed = batch.get("processed",0)
    package = progress.get("package", {})
    errors = sorted({o.get("reason","") for o in results if o.get("outcome") in ("failed","conflicted")})
    safe = [e for e in errors if e in failure_index.ISSUE_CODES]
    if errors:
        if issue:=failure_index.package_summary(cursor,results):
            extra["packageissue"]=issue
        cursor["difffields"] = sync_recovery.differences(progress)
        cursor["issue"] = ",".join(safe) or "Other"
    checks = ",".join(f"{key}={value}" for key,value in sorted(cursor.get("stagechecks",{}).items()))
    if cursor.get("lastimporterror"):
        extra["lastimporterror"] = cursor["lastimporterror"]
    extra.setdefault("pipelinestages","")
    if not extra["pipelinestages"]:
        extra.update(downloadsample="",downloaddepth="",downloadempty="",downloadfiles="",downloadready="")
    extra.setdefault("importevent",package.get("import",{}).get("lastevent",""))
    extra.update(queuedpackages=str(cursor.get("queuedpackages",0)),queuedpolls=str(cursor.get("queuedpolls",0)))
    if held:=pipeline_buffer.withheld(cursor):
        extra["withheldfiles"]=str(sum(r["count"] for r in held))
        extra["withheldslots"]=str(len(held))
    save(phase,stage="sync",notebookfailed=failure_index.count(progress,totals["failed"]),stagechecks=checks,timing=copy_timing.summary(cursor),solo=copy_timing.summary(cursor,"solo"),blockedfolders=str(cursor.get("blockedfolders",0)),syncpage=str(cursor["page"]),pagedocs=str(len(batch.get("documents",[]))),
         pagefolders=str(len(batch.get("folders",[]))), packagephase=package.get("import",{}).get("phase",""),
         difffields=cursor.get("difffields",""),issue=cursor.get("issue",""),versionmode=cursor["mode"], scanned=str(sum(totals.values())),
         fieldwarnings=str(cursor.get("fieldwarnings",0)+field_warnings(progress["warnings"])),
         writtenbytes=str(written),warnings=str(cursor["warnings"]+len(progress["warnings"])),
         deleted=str(cursor["deleted"]),scannedfolders=str(cursor["folders"]+processed),retries="0",retryafter="",
         **{k:str(v) for k,v in totals.items()},**extra)


def close_results(job,cursor,batch,outcomes,warnings):
    """Write an immutable result page and account for its terminal members."""
    job.report(f"sync/results/{cursor['page']}.json",dict(outcomes=pipeline_buffer.complete_results(job,outcomes), warnings=warnings,
                removed=batch["removed"], documents=batch["documents"], folders=batch["folders"]))
    index = cursor["review"]
    if not index.get("incomplete") and index["next"] == cursor["page"]:
        failure_index.record(index,batch["documents"],outcomes)
    failure_index.remember_closed(cursor,outcomes)
    retained=[result for result in outcomes.values() if result.get("import") and not result["import"].get("cleaned")]
    if len(retained)>8:
        # Only independent, immutable private retention markers. Join all
        # writes before the parent can checkpoint any counters or cursor.
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda value:library_document.retain(job,value),retained))
    else:
        for result in retained:
            library_document.retain(job,result)
    for outcome in outcomes.values():
        cursor[outcome["outcome"]] += 1
        if outcome["outcome"] in ("created","updated"):
            if outcome.get("contentverified")=="metadata":
                cursor["metadataonly"]=cursor.get("metadataonly",0)+1
                cursor["metadatabytes"]=cursor.get("metadatabytes",0)+outcome["written"]
            if outcome.get("sampled"):
                cursor["sampled"]=cursor.get("sampled",0)+1
            cursor["writtenbytes"] += outcome.get("written",0)
    cursor["folders"] += len(batch["folders"])
    cursor["deleted"] += len(batch["removed"])
    cursor["fieldwarnings"] += field_warnings(warnings)
    cursor["warnings"] += len(warnings)
    cursor["page"] += 1


def run(job, save):
    job_gate.check(job, force=True)
    if selection_scope.selected(job.state) and not vars(job).get("scope"):
        selection_scope.load(job,verify=True)
    claim_destination(job.blobs,job.state)
    if job.state.get("sealedpackage"):
        from parser_trial import continue_parser
        continue_parser(job,save)
    if getattr(job,"pipeline_enabled",False) is True:
        import transfer_limits
        job.transfer_limits=transfer_limits.load(job.blobs,job.job)[0]
    progress = job.progress()
    if "sync" not in progress:
        root = job.optional_item("")
        if not root or "folder" not in root:
            raise TrialError("DestinationRootUnavailable")
        progress.update(sync=start(job), inline=True, outcomes={}, folders={"":{"id":root["id"],"created":False}})
        if job.state["sync"]=="history":
            index=history_exclusions.latest(job)
            if index:
                progress["sync"]["exclusions"]=index
        job.checkpoint(progress)
    cursor = progress["sync"]
    if (cursor.get("scopedigest")!=job.state.get("scopedigest")
            or selection_scope.selected(job.state) and cursor["mode"]!=job.state["versionmode"]):
        raise TrialError("InvalidSelection")
    if selection_scope.selected(job.state) and "batch" in progress:
        for row in progress["batch"]["documents"]:
            selection_scope.member(job,row)
        for row in progress["batch"]["folders"]:
            selection_scope.member(job,row,folder=True)
    job.state["versionmode"] = cursor["mode"]
    if not history_exclusions.load(job,progress):
        report(save,progress)
        return
    if job.state.get("sync")=="history" and ("pipeline" in progress or "package" in progress
            or job.state.get("parsercontinuation")=="starting"):
        prepare_history(job,save,progress)
    if not failure_index.restore_closed(job,progress):
        return
    if (getattr(job,"pipeline_enabled",False) is True and "pipeline" not in progress
            and job.state.get("limited") and not job.state.get("retryafter")):
        from pipeline_store import deadline as shared_deadline
        until=shared_deadline(job)
        if until>time.time():
            return
        if until:
            cursor["importwindow"]=dict(limit=1,success=0)
            job.state.update(limited="",parallel="2")
            save("preparing",limited="",parallel="2")
    pipeline_buffer.seal_creations(job,progress)
    from pipeline_window import roll_window
    roll_window(job,progress,close_results)
    pipeline_parent.adopt(job,progress)
    if "pipeline" in progress and pipeline_parent.reconcile(job,progress,save):
        return
    if (held:=pipeline_buffer.withheld(cursor)) and len(held)>=job.transfer_limits["upload"]:
        report(save,progress)
        return
    failure_index.catch_up(job,cursor)
    stats = cursor.setdefault("timing",{})
    cursor.setdefault("solo",{})
    job.state["versionmode"] = cursor["mode"]
    if "fieldwarnings" not in cursor:
        cursor["fieldwarnings"] = 0
        if cursor["page"] == 1 and cursor["warnings"]:
            cursor["fieldwarnings"] = field_warnings(job.saved("sync/results/0.json")["warnings"])
        job.checkpoint(progress)
    if job.state.get("parserrestore") == "pending" and job.state.get("sync")!="history":
        from parser_trial import parser
        parser(job, True)
    if (not vars(job).get("transfer_limits",{}).get("trustImport") and not job.state.get("notebookroots") and "onetoc2=" in job.state.get("difffields","")
            and job.state.get("sync") == "current"):
        from notebook_check import check
        try:
            page = (job.saved("sync/results/0.json") if cursor["page"] else
                    dict(documents=progress["batch"]["documents"],outcomes=progress["outcomes"]))
            status = check(job,page)
        except HTTPError as error:
            if error.code in (429,503):
                raise
            error.close()
            status = "unknown"
        except (KeyError,ValueError,ResourceNotFoundError,TimeoutError,URLError):
            status = "unknown"
        save("preparing",notebookroots=status)
    if (not vars(job).get("transfer_limits",{}).get("trustImport") and job.state.get("sync") == "current" and cursor["page"] and "package" not in progress
            and "tagged=" in job.state.get("notebookroots","") and not job.state.get("notebookrest")):
        from notebook_check import sample
        try:
            rest = bool(job.state.get("notebookreads"))
            reads = sample(job,job.saved("sync/results/0.json"),rest=rest)
        except (KeyError,ValueError,ResourceNotFoundError,TimeoutError,URLError):
            reads = "unknown"
        save("preparing",**{"notebookrest" if rest else "notebookreads":reads})
    settings = job.settings()
    if not compatible([],settings,cursor["mode"]) or not int(settings["EffectiveBasePermissions"]["Low"]) & (1<<30):
        raise TrialError("DestinationSettingsInvalid")
    deadline = time.monotonic()+100
    job.read_deadline = deadline
    last_report = time.monotonic()
    while "end" not in cursor:
        if time.monotonic() >= deadline:
            job.continue_ready = "package" not in progress
            return
        if "batch" not in progress:
            job.operation = "read-delta"
            with copy_timing.timed(stats,"delta"):
                resolve_page(job,cursor,progress)
            report(save,progress)
        batch, outcomes = progress["batch"], progress["outcomes"]
        if pipeline_parent.seed_download(job,progress):
            pipeline_parent.reconcile(job,progress,save)
            return
        with copy_timing.timed(stats,"folders"):
            if not apply_folders(job,progress,deadline,save):
                if job.state.get("sync")=="history" and "package" not in progress:
                    job.continue_ready=True
                return
        if pipeline_parent.resume_tail(job,progress):
            pipeline_parent.reconcile(job,progress,save)
            return
        if batch.get("processed",0)<len(batch["folders"]):
            # A folder-only continuation still requires the normal metadata pass.
            continue
        for position, row in enumerate(batch["documents"]):
            job_gate.check(job)
            if time.monotonic() >= deadline:
                report(save,progress)
                job.continue_ready = "package" not in progress
                return
            identity = row["id"]
            if "package" in progress and not library_package.advance(job,progress):
                report(save,progress)
                return
            if outcomes.get(identity,{}).get("outcome") == "indeterminate":
                report(save,progress,"indeterminate",error=outcomes[identity].get("reason","ChildImportUncertain"))
                return
            if outcomes.get(identity,{}).get("outcome"):
                continue
            ensure_folder(job,progress,row["path"].rpartition("/")[0])
            if not compatible([row],settings,cursor["mode"]):
                outcomes[identity] = dict(outcome="failed",reason="VersionSettingsIncompatible")
            elif identity not in outcomes:
                with copy_timing.timed(stats,"targetlookup"):
                    remaining = batch["documents"][position:]
                    if history_packages.plan(job,progress,remaining,settings):
                        prepare_history(job,save,progress)
                        pipeline_parent.reconcile(job,progress,save)
                        return
                    if outcomes.get(identity,{}).get("outcome")=="skipped":
                        job.checkpoint(progress)
                        if time.monotonic()-last_report >= 20:
                            report(save,progress)
                            last_report=time.monotonic()
                        continue
                    if job.state.get("sync")=="history":
                        prepare_history(job,save,progress)
                    if pipeline_parent.plan(job,progress,remaining):
                        pipeline_parent.reconcile(job,progress,save)
                        return
                    if vars(job).get("preflight_wait"):
                        # A source pause held the entire draft. Do not send
                        # the same rows down the unguarded serial path.
                        job.checkpoint(progress)
                        report(save,progress)
                        return
                    started = library_package.start(job,progress,remaining)
                if started and not library_package.advance(job,progress):
                    report(save,progress)
                    return
            grouped = outcomes.get(identity,{}).get("import",{}).get("package")
            with copy_timing.timed(stats,"publish" if grouped else "single"):
                if not library_package.publish_ready(job,progress,batch["documents"][position:position+width(job.state)]):
                    if not outcomes.get(identity,{}).get("outcome"):
                        job.process_document(row,progress)
            job.checkpoint(progress)
            result = outcomes[identity].get("outcome")
            if result == "indeterminate":
                report(save,progress,"indeterminate",error=outcomes[identity].get("reason","ChildImportUncertain"))
                return
            if not result or time.monotonic()-last_report >= 20:
                report(save,progress)
                last_report = time.monotonic()
            if not result:
                return
        if any(o.get("outcome") == "indeterminate" for o in outcomes.values()):
            report(save, progress, "indeterminate", error="ChildImportUncertain")
            return
        close_results(job,cursor,batch,outcomes,progress["warnings"])
        if "end" in batch:
            cursor["end"] = batch["end"]
        else:
            cursor["link"] = batch["next"]
        del progress["batch"]
        progress.update(outcomes={}, warnings={}, folders={"":progress["folders"][""]})
        job.checkpoint(progress)
        report(save,progress)
    finish(job, progress, save)


def finish(job, progress, save):
    """Replay only the final conditional checkpoint after an interrupted completion."""
    cursor = progress["sync"]
    if "end" not in cursor or any(key in progress for key in ("pipeline", "batch", "package")):
        raise TrialError("IncompleteDelta")
    gate = job_gate.of(job)
    if gate and gate.value["status"] != "completing":
        gate.check(force=True)
        if (gate.value["pending"] or cursor.get("withheldImports") or cursor.get("withheldDispatches")
                or job.state.get("unconfirmed") not in (None, "", "0")):
            report(save, progress, "review", checkpoint="retained", error="ImportConfirmationRequired",
                   remaining="unknown")
            return
    if selection_scope.selected(job.state):
        selection_scope.load(job)
        if not job.scope_profile:
            report(save,progress,"completed",checkpoint="")
            return
    try:
        advanced = promote(job,cursor)
    except TrialError as error:
        if not gate or gate.value["status"] != "completing" or error.code != "DeltaCheckpointChanged":
            raise
        gate.rejected_checkpoint()
        save("failed", **gate.value["result"]["changes"])
        return
    report(save,progress,"completed",checkpoint="saved" if advanced else "retained")
