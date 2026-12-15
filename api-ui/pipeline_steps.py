"""One bounded queue stage per delivery. No sleeps or credentials in queue payloads."""
from concurrent.futures import ThreadPoolExecutor
from threading import local
from time import time
from urllib.error import HTTPError
from azure.core.exceptions import AzureError, ResourceNotFoundError

from checkpoint import InventoryBlocks
import buffered_content
import download_check
import transfer_pause
import job_gate
from copy_pressure import RECOVERY_SECONDS
from copy_timing import add,timed
from graph_metadata import readers
from import_clock import LONG_WAIT_SECONDS
from library_package import CURRENT_ITEMS, Package, first_publication, publish_ready
from source_inventory import GRAPH,RevisionSizeMismatch,inventory,segment,validate_drive
from trial_import import SMALL_BLOB, TrialError


def download(package):
    source=package.job_owner.source()
    if gate := job_gate.of(package):
        source.read_boundary = gate.check
    mode=package.state["versionmode"]
    work=package.progress["package"]
    pressure=getattr(source,"pressure",None)
    resumed=work.get("downloaded",{})
    paused=work.get("pausedReads",{})
    interrupted={}
    if (not set(resumed).issubset(work["ids"]) or
            not isinstance(paused,dict) or set(paused)-set(work["ids"]) or set(resumed)&set(paused) or
            (paused and (mode!="current" or package.state.get("trustImport") is not True)) or
            any(status not in ("staged",*MEMBER_ERRORS) for status in resumed.values())):
        raise TrialError("InvalidPackageStage")
    scanned = {}
    if mode=="current" and package.job_owner.state.get("sync")=="current":
        if not resumed:
            work["singleRevisionBlobs"]=True
        scanned={row["id"]:row for row in package.progress["batch"]["documents"]
                 if not row.get("omission")}
    trusted=(package.state.get("trustImport") is True
             and all(child.state.get("trustImport") is True for child in package.members))
    buffered=download_check.candidates(scanned,resumed,expand=trusted)
    block_items=set()
    if trusted:
        block_items=download_check.candidates(scanned,resumed,blocks=True)
    projected={}
    first_reads=set()
    if len(package.members)>1:
        validate_drive(source,package.state["sourcesite"],package.state["sourcedrive"])
    thread=local()
    def read_buffered(child, reader, item):
        if not hasattr(thread,"small"):
            thread.small=bind(reader) if bind else reader
        return download_check.read(child,thread.small,scanned[item],projected.get(item))
    def fetch(child):
        child.guard()
        state=child.state
        site,drive,item=(state[k] for k in ("sourcesite","sourcedrive","sourceitem"))
        if not hasattr(thread,"reader"):
            thread.reader=source.independent_reader()
            if metadata is not source:
                thread.reader.metadata=metadata.metadata
        reader=thread.reader
        child.buffer={"remaining":download_check.ITEM_BUFFER,"payloads":{}}
        def revision_blob(index):
            return child.blobs.get_blob_client("content",child.job+"/"+child.job+f"-revision-{index}.dat")
        # A first buffered read still has to publish both immutable records
        # with create-only writes. A collision requires exact agreement.
        if item in first_reads:
            return read_buffered(child,reader,item)
        try:
            rows=child.saved("inventory.json")
        except ResourceNotFoundError:
            if item in paused and (item not in scanned or item in buffered or item in block_items):
                raise TrialError("InvalidPackageStage")
            if item in buffered:
                return read_buffered(child,reader,item)
            blocks=InventoryBlocks(revision_blob(0),child.guard,uploads) if mode=="current" else None
            if item in block_items:
                return download_check.read(child,reader,scanned[item],blocks=blocks)
            if item in paused:
                transfer_pause.restore(child,scanned[item],blocks,paused[item])
            try:
                rows=inventory(reader,site,drive,item,mode=mode,buffer=child.buffer,
                               expected_etag=state["sourceetag"],current_blocks=blocks,scanned=scanned.get(item),
                               trust_import=state.get("trustImport") is True)
            except RevisionSizeMismatch as error:
                if blocks is not None and item not in paused and package.state.get("trustImport") is True:
                    record=transfer_pause.pause(child,scanned.get(item),blocks,error)
                    if record:
                        interrupted[item]=record
                        return "paused"
                raise
            finally:
                if blocks is not None and "first_interruption" in vars(blocks):
                    field="resumedInterruption" if item in paused else "firstInterruption"
                    package.progress["outcomes"][item].setdefault(field,blocks.first_interruption)
                if blocks is not None and "recovery_window" in vars(blocks):
                    package.progress["outcomes"][item]["recoveryWindow"]=blocks.recovery_window
                    package.progress["outcomes"][item]["recoveryParts"]=vars(blocks).get("recovery_parts",0)
            if blocks is not None and getattr(blocks,"source_responses",None):
                package.progress["outcomes"][item]["sourceResponses"]=blocks.source_responses
                if item in paused:
                    package.progress["outcomes"][item]["resumedBytes"]=paused[item]["offset"]
                if getattr(blocks,"direct_ranges",0):
                    package.progress["outcomes"][item]["directRanges"]=blocks.direct_ranges
                    package.progress["outcomes"][item]["reusedRanges"]=blocks.reused_ranges
                if getattr(blocks,"source_resumed",False) is True:
                    package.progress["outcomes"][item]["sourceResumed"]=True
                    package.progress["outcomes"][item]["sourceContinuations"]=blocks.source_continuations
            child.guard()
            child.report("inventory.json",rows)
        if (rows["siteId"],rows["driveId"],rows["itemId"])!=(site,drive,item):
            raise TrialError("PackageIdentityMismatch")
        base=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(item)
        for i,row in enumerate(rows["revisions"]):
            url=base+("/content" if not i else "/versions/"+segment(row["label"])+"/content")
            child.guard()
            blob=revision_blob(i)
            child.stage_private(blob,reader,url,row,site,drive,item,state["destdrive"],package.job)
        child.buffer.clear()
    def isolated(child):
        key=child.state["sourceitem"]
        if key in resumed:
            return resumed[key]
        # Drain the small number of in-flight reads. A soft quota warning is
        # never a failed member, nor permission to submit a partial package.
        if pressure is not None and vars(pressure).get("advisory_until",0)>time():
            return None
        try:
            return fetch(child) or "staged"
        except HTTPError as error:
            if mode!="current" or package.job_owner.state.get("sync")!="current" or len(package.members)<2:
                raise
            return download_check.item_error(error)
        except ValueError as exc:
            code=READ_ERRORS.get(str(exc))
            if not code or mode!="current" or package.job_owner.state.get("sync")!="current":
                raise
            if isinstance(exc,RevisionSizeMismatch):
                package.progress["outcomes"][key]["sizeMismatchAt"]=exc.observation
                if exc.transfer:
                    package.progress["outcomes"][key]["transfer"]=exc.transfer
            return code
    with (readers(source) as metadata, buffered_content.readers(package,source,buffered,scanned) as bind,
            ThreadPoolExecutor(max_workers=3) as uploads):
        lanes=min(5,package.lanes)
        if bind:
            lanes=min(lanes,getattr(package,"buffer_lanes",1))
            work["bufferWidth"]=lanes
        with ThreadPoolExecutor(max_workers=lanes) as pool:
            with timed(package.timing,"versionprojection"):
                listing=bind.listing if bind else None
                hints=download_check.published_versions(package,metadata,scanned,buffered,listing)
            pilots={}
            if hints:
                # Read three actual payloads with the ordinary versions API.
                # Their results retain their original manifest positions.
                keys=list(hints)
                chosen={keys[0],keys[len(keys)//2],keys[-1]}
                children=[m for m in package.members if m.state["sourceitem"] in chosen]
                pilots={child.state["sourceitem"]:result for child,result in
                        zip(children,pool.map(isolated,children),strict=True)}
                if (set(pilots)==chosen and all(isinstance(value,dict)
                        and download_check.compare_version(hints[key],value)=="match"
                        for key,value in pilots.items())):
                    projected={key:value for key,value in hints.items() if key not in pilots}
                    # The three controls ran the normal lookup and all returned
                    # new, independently checked payloads. Never skip a probe
                    # on a resumed read, a block transfer or an ordinary peer.
                    if (vars(package).get("first_download") is True and trusted and not resumed and not paused
                            and len(projected)>=128 and (not pressure or not pressure.low and not pressure.status)):
                        first_reads=buffered.intersection(projected)
                    if listing:
                        listing.activate(chosen)
            if listing and not listing.active:
                listing.clear()
            def remaining(child):
                key=child.state["sourceitem"]
                return pilots[key] if key in pilots else isolated(child)
            results=list(pool.map(remaining,package.members))
            if first_reads:
                # A quota pause can leave eligible children untouched. Count
                # only attempted reads, once, on the ordinary stage save.
                work["inventoryProbesAvoided"]=sum(key in first_reads and result is not None
                    for key,result in zip(work["ids"],results,strict=True))
            if listing:
                listing.clear()
            if (bind and projected and None in results and not interrupted
                    and bind.defer_group(results,hints,projected)):
                # No inventory for the deferred messages exists yet. The next
                # delivery must repeat the pilots and observe live revisions.
                work["downloaded"]={k:v for k,v in zip(work["ids"],results,strict=True) if v=="staged"}
                return max(1,pressure.advisory_until-time())
            download_check.finish(package,metadata,results,pool,projected,hints=hints,
                                  received_before_refusal=bind.received_before_refusal if bind else None)
    if None in results or interrupted:
        work["downloaded"]={k:v for k,v in zip(work["ids"],results,strict=True) if v and v!="paused"}
        pending={k:v for k,v in paused.items() if k not in work["downloaded"]}
        pending.update(interrupted)
        if pending:
            work["pausedReads"]=pending
        else:
            work.pop("pausedReads",None)
        return max(transfer_pause.DELAY_SECONDS if interrupted else 1,
                   getattr(pressure,"advisory_until",0)-time())
    work.pop("downloaded",None)
    work.pop("pausedReads",None)
    if "staged" not in results:
        raise ValueError("No readable members")
    if any(result!="staged" for result in results):
        work["deferred"]={k:e for k,e in zip(work["ids"],results,strict=True) if e!="staged"}
        work["ids"]=[k for k in work["ids"] if k not in work["deferred"]]
        initial=package.progress["outcomes"][work["ids"][0]]["import"]
        work["import"]=dict(initial,job=work["child"],phase="preparing")
    return 0


READ_ERRORS={
    "Source file flagged by provider":"SourceMalwareFlag",
    "Source operation pending":"SourcePendingOperations",
    "Revision size changed or transfer was incomplete":"IncompleteRevision",
    "Source file changed during inventory":"RevisionChanged",
    "Missing or duplicate source revisions":"InvalidRevisionList",
    "IncompleteEnumeration":"IncompleteVersionPage",
    "RevisionIdentityMismatch":"RevisionIdentityMismatch",
    "Invalid source revision timestamp":"InvalidRevisionTimestamp",
    "Invalid content redirect":"InvalidContentRedirect",
}
MEMBER_ERRORS=frozenset(READ_ERRORS.values()) | frozenset(download_check.ITEM_ERRORS.values())


def selection_valid(local,assigned):
    """The original assignment remains locked until the coordinator merges it."""
    work=local["package"]
    deferred=work.get("deferred",{})
    if not deferred:
        return work["ids"]==assigned
    if (not work["ids"] or local["sync"]["mode"]!="current"
            or work["ids"]!=[k for k in assigned if k not in deferred]
            or not set(deferred).issubset(assigned)):
        return False
    for key,code in deferred.items():
        result=local["outcomes"][key]
        if (code not in MEMBER_ERRORS or result.get("outcome") or result.get("publishing")
                or result.get("previous") or result["import"]["phase"]!="preparing"):
            return False
    return True


def selected(local):
    work=local["package"]
    if not work.get("deferred"):
        return local
    # Keep mutable outcome and package dictionaries shared with the durable record.
    batch=local["batch"]
    rows=[r for r in batch["documents"] if r["id"] not in work["deferred"]]
    return dict(local,batch=dict(batch,documents=rows),
                outcomes={k:local["outcomes"][k] for k in work["ids"]})


def prepare(package):
    settings=package.job_owner.settings()
    submitters={}
    saved_maps={}
    history=package.progress["package"].get("historyStaging")
    if history:
        planned={r["id"]:r["versions"] for r in package.progress["batch"]["documents"]}
    for child in package.members:
        child.guard()
        child.submitters=submitters
        evidence=child.prepare_source(None,child.site+"/_api",settings,lambda *_a,**_k:None,saved_maps=saved_maps)
        if history:
            versions=evidence[0]["revisions"]
            fields=("label","bytes","utc","authorId")
            expected=planned[child.state["sourceitem"]]
            if len(versions)!=len(expected) or any(row[k]!=actual[k]
                    for row,actual in zip(expected,versions) for k in fields):
                raise TrialError("SourceChangedSincePreview")


def cleanup_current(job,progress,*,original=None):
    """Only newly staged current packages have exactly one content blob per child.

    The manifest belongs to the package and is cleaned separately. Keep the
    ordinary per-child cleanup on any uncertainty, including partial responses.
    """
    from uuid import UUID,uuid5
    work=progress["package"]
    state=work["import"]
    rows=progress["batch"]["documents"]
    if (work.get("singleRevisionBlobs") is not True or job.state.get("sync")!="current"
            or state.get("phase")!="verified" or not state.get("importid") or state.get("partial")
            or state.get("trustImport") is not True
            or state.get("job")!=work["child"] or state.get("parent")!=job.job
            or not 2<=len(rows)<=CURRENT_ITEMS or [row["id"] for row in rows]!=work["ids"]):
        return
    if work.get("deferred"):
        # The full assignment retains the excluded children's private evidence.
        # Batch only a proven disjoint subset, with no identity shared across it.
        if not original or original["package"] is not work:
            return
        assigned=original["batch"]["documents"]
        keys=[row["id"] for row in assigned]
        if (len(set(keys))!=len(keys) or set(keys)!=original["outcomes"].keys()
                or not selection_valid(original,keys) or set(work["ids"])!=progress["outcomes"].keys()
                or len({row.get("workid") for row in assigned})!=len(keys)
                or any(not row.get("workid") for row in assigned)
                or any(original["outcomes"][k] is not progress["outcomes"][k] for k in work["ids"])
                or any(original["outcomes"][r["id"]].get("child")!=str(uuid5(UUID(job.job),r["workid"]))
                       for r in assigned)):
            return
    children=[]
    names=set()
    for row in rows:
        result=progress["outcomes"][row["id"]]
        child=result["import"]
        key=str(uuid5(UUID(job.job),row["workid"]))
        if (len(row["versions"])!=1 or child.get("phase")!="verified" or child.get("cleaned")
                or child.get("assurance")!="metadata" or child.get("versionmode")!="current"
                or child.get("parent")!=job.job or child.get("package")!=work["child"]
                or child.get("job")!=key or result.get("child")!=key or child.get("sourceitem")!=row["id"]
                or result.get("outcome") or result.get("publishing") or result.get("previous")):
            return
        names.add(key+"/"+key+"-revision-0.dat")
        children.append(child)
    if len(names)!=len(children):
        return
    job.guard()
    container=job.blobs.get_container_client("content")
    try:
        responses=list(container.delete_blobs(*sorted(names),delete_snapshots="include",raise_on_any_failure=False))
    except AzureError:
        return
    if len(responses)!=len(names) or any(r.status_code!=202 for r in responses):
        return
    for child in children:
        child["cleaned"]="yes"
    work["batchedCleanup"]=len(children)


def recover_publication(job,progress,pressure):
    """Recheck elapsed advisories between durable publication groups."""
    import pipeline_store as store
    # An active verifier can reach the last tenth of source quota partway
    # through publishing. Reduce only future groups during this advisory.
    state=progress.get("package",{}).get("import",{})
    if (pressure and not pressure.status and job.state.get("sync")=="current"
            and job.state.get("parallel") in ("2","3")
            and state.get("phase")=="verified" and state.get("trustImport") is True
            and state.get("importid") and not state.get("partial")
            and vars(pressure).get("advisory_until",0)>time()):
        floor=vars(pressure).get("minimum",{}).get("source-info")
        if floor and floor[0]*10<=floor[1]:
            job.state["parallel"]="1"
            job.resume_publication_at=pressure.advisory_until
            progress["package"]["sourceYielded"]=True
    deadline=vars(job).get("resume_publication_at")
    if not deadline or time()<deadline:
        return
    if (job.state.get("sync")!="current" or job.state.get("parallel")!="1"
            or state.get("phase")!="verified" or not state.get("importid")
            or state.get("partial") or state.get("trustImport") is not True
            or not pressure or pressure.status):
        vars(job).pop("resume_publication_at",None)
        return
    # A peer may have extended the original advisory or received a rejection.
    now=time()
    hard=store.deadline(job)
    if hard and now-hard<RECOVERY_SECONDS:
        del job.resume_publication_at
        return
    publication=max(store.deadline(job,"publication-pressure"),pressure.publish_until)
    if publication and now-publication<60:
        if vars(job).get("recovering_target"):
            job.resume_publication_at=publication+60
        else:
            del job.resume_publication_at
        return
    source=max(store.download_pause(job),pressure.advisory_until)
    if source>now:
        job.resume_publication_at=source
        return
    job.state["parallel"]="2"
    del job.resume_publication_at
    progress["package"]["resumedPublication"]=True
    if vars(job).pop("recovering_target",False):
        progress["package"]["resumedTarget"]=True


def publish(job,progress):
    """Only independent tenant GETs can overlap within one publication lane."""
    pressure=getattr(getattr(job,"guard",None),"pressure",None)
    work=progress.get("package",{})
    state=work.get("import",{})
    source=job.state.get("sourcetenant")
    target=job.state.get("desttenant")
    if (source and target and source.casefold()!=target.casefold()
            and job.state.get("sync")=="current" and job.state.get("versionmode")=="current"
            and state.get("phase")=="verified" and state.get("trustImport") is True
            and state.get("versionmode")=="current" and state.get("importid") and not state.get("partial")
            and not work.get("historyStaging") and not work.get("deferred")
            and 64<=len(work.get("ids",[]))<=CURRENT_ITEMS
            and pressure and vars(pressure).get("publishing") is True
            and vars(pressure).get("source_reads") and vars(pressure).get("destination_reads")):
        # One bounded pool for the whole delivery. Never attach it to a
        # resumed item or to the final member responsible for cleanup.
        with ThreadPoolExecutor(max_workers=3) as readers:
            job.publication_reader_pool=readers
            try:
                return publish_groups(job,progress)
            finally:
                del job.publication_reader_pool
    return publish_groups(job,progress)


def single_lane_mail(job,progress,pressure):
    """Keep the one-move limit during recovery. Never borrow an earlier delivery's progress."""
    from import_clock import mail_group
    work=progress.get("package",{})
    state=work.get("import",{})
    return (job.state.get("parallel")=="1" and (not job.state.get("limited") or job.state["limited"]=="HTTP503")
            and vars(job).get("publication_reader_pool") is not None
            and not vars(job).get("resume_publication_at")
            and "paired_reads" not in vars(job) and "publication_times" not in vars(job)
            and pressure and not pressure.status and not pressure.low
            and progress.get("inline") and progress["sync"]["mode"]=="current"
            and state.get("cleaned")=="yes" and state.get("job")==work.get("child")
            and state.get("parent")==job.job and mail_group(progress))


def single_lane_clear(job,pressure):
    """A verifier may have resumed before its owner reported expiry."""
    import json
    import pipeline_store as store
    from job_worker import control_properties
    import job_control
    pressure.check(force=True)
    if vars(pressure).get("publish_until",0)>time():
        return False
    try:
        if store.download_pause(job)>time():
            return False
        if not job.state.get("limited"):
            return True
        # Never clear a pressure marker here. Require a later owner sample
        # with just one publisher and no pending restriction on either side.
        control=job.blobs.get_container_client("spmove-job-"+job.job)
        latest=job_control.control_state(control_properties(job.blobs,control).metadata)
        if (not latest or latest.get("job")!=job.job or latest.get("phase")!="preparing"
                or latest.get("kind")!="library" or latest.get("sync")!="current"
                or latest.get("versionmode")!="current" or latest.get("limited") or latest.get("retryafter")
                or latest.get("flowpause") or (latest.get("pipelinestages") or "").split(",").count("verify")!=1
                or any(not latest.get(k) or latest[k]!=job.state.get(k) for k in
                       ("sourcetenant","desttenant","sourcedrive","destdrive","submitter"))):
            return False
        sample=int(latest["downloadsample"])
        details=json.loads(latest.get("diagnostics") or "{}")
        return (isinstance(details,dict) and not details.get("flowpause")
                and sample>int(job.state["downloadsample"]) and 0<=time()-sample<=150)
    except (AzureError,KeyError,TypeError,ValueError,OSError,job_control.Unavailable):
        return False


def publish_single(job,progress,row,pressure,successes):
    work=progress["package"]
    result=progress["outcomes"][row["id"]]
    child=result.get("import",{})
    if (job.state.get("parallel")!="1" or pressure.low or pressure.status
            or vars(pressure).get("advisory_until",0)>time() or vars(pressure).get("publish_until",0)>time()
            or not row.get("deltaparent") or row.get("serial") or not row["path"].casefold().endswith(".eml")
            or child.get("trustImport") is not True or child.get("cleaned")!="yes"
            or child.get("package")!=work["child"] or result.get("moveobserved") or result.get("retrying")
            or not first_publication(job,progress,row)):
        job.process_document(row,progress)
        return 0
    stats={}
    job.publication_times=stats
    if successes>=24:
        job.paired_reads=job.publication_reader_pool
    try:
        with timed(stats,"elapsed"):
            job.process_document(row,progress)
    finally:
        vars(job).pop("paired_reads",None)
        del job.publication_times
    if result.get("outcome")!="created" or pressure.status or pressure.low:
        return 0
    # Only aggregate timings on the normal package checkpoint. The two
    # GETs join inside publication_reads before the intent or move.
    kind="overlap" if "puboverlap" in stats else "sequential"
    totals=work.setdefault("singleLaneReads",{}).setdefault(kind,{})
    add(totals,"count",1)
    for key in ("elapsed","pubsource","pubpath","puboverlap","pubmove"):
        if key in stats:
            add(totals,key,stats[key])
    return successes+1


def publish_groups(job,progress):
    rows=progress["batch"]["documents"]
    outcomes=progress["outcomes"]
    pressure=getattr(getattr(job,"guard",None),"pressure",None)
    # Read a short run of siblings together while respecting the two or
    # three target lanes and each group's own durable intent checkpoint.
    source_window={}
    work=progress.get("package",{})
    state=work.get("import",{})
    can_pause=(job.state.get("sync")=="current" and state.get("phase")=="verified"
               and state.get("trustImport") is True and state.get("versionmode")=="current"
               and bool(state.get("importid")) and not state.get("partial") and not work.get("historyStaging"))
    successes=0 if single_lane_mail(job,progress,pressure) else None
    for i,row in enumerate(rows):
        if outcomes[row["id"]].get("outcome"):
            continue
        if successes==24 and not single_lane_clear(job,pressure):
            successes=None
        # Respect destination capacity at a durable group boundary. Never
        # interrupt an in-flight conditional move to obey a soft warning.
        until=vars(pressure).get("publish_until",0) if pressure is not None else 0
        if can_pause and pressure and not pressure.status:
            source_until=vars(pressure).get("source_yield_until",0)
            if source_until>time():
                # The last publication group is checkpointed. Resume with
                # fresh source observations under the same package identity.
                work["sourceQuotaPauses"]=work.get("sourceQuotaPauses",0)+1
                until=max(until,source_until)
        if until>time():
            return max(1,until-time())
        recover_publication(job,progress,pressure)
        if publish_ready(job,progress,rows[i:i+10],source_window=source_window):
            successes=None
        elif successes is not None:
            successes=publish_single(job,progress,row,pressure,successes)
        else:
            job.process_document(row,progress)
        job.checkpoint(progress)
    return 0


def first_status_delay(job,data,progress):
    """Avoid a premature first poll followed by a full minute of waiting."""
    work=progress["package"]
    state=work["import"]
    if (job.state.get("sync")!="current" or state.get("trustImport") is not True
            or state.get("versionmode")!="current" or data.get("overlapProbe")
            or data.get("polls") or data.get("attempts") or work.get("historyStaging")):
        return 15
    count=len(work["ids"])
    if count>=180:
        if (data.get("laterMailPoll") is True and data.get("protectNumbers")
                and state.get("phase")=="submitted" and state.get("importid")
                and not data.get("limited") and not data.get("error")):
            from import_clock import mail_group
            if data.get("mailPollDelay")==74:
                # Check the final submitted set after any exclusions.
                return 74 if mail_group(progress) else 68
            if data.get("mailPollDelay")==82 and mail_group(progress,timing_only=True):
                return 82
            if mail_group(progress):
                return 95
        return 68
    if (64<=count<180 and type(data.get("admitted")) is int and data["admitted"]>=2
            and data.get("protectNumbers") and not data.get("reservedPeer")
            and not data.get("limited") and not data.get("error")
            and state.get("phase")=="submitted" and state.get("importid")):
        # Preserve early checks for a sole import and the leader of a pair.
        # A first poll after 15 seconds usually precedes completion for
        # other medium batches too. No change to subsequent polls.
        from import_clock import current_group
        from library_package import CURRENT_BYTES
        if current_group(progress, minimum=64, max_bytes=CURRENT_BYTES):
            return max(50,min(68,10+(count+2)//3))
    if count<64:
        rows=progress["batch"]["documents"]
        size=sum(row["versions"][0]["bytes"] for row in rows)
        if (count==len(rows)==1 and rows[0]["id"]==work["ids"][0] and size>=500_000_000
                and state.get("phase")=="submitted" and state.get("importid")
                and not state.get("error") and not state.get("partial")):
            # Measured service time increases with payload size. Schedule the
            # first observation on the queue, leaving later polls untouched.
            per_second=20_000_000 if size<1_000_000_000 else 16_000_000
            return min(180,10+(size+per_second-1)//per_second)
        if size>=90_000_000:
            return 22
    return 15


def review_due(job,data,state):
    """Spend one scheduled poll on a comparison with the first event page."""
    submitted=data.get("submittedAt")
    diagnosis=data.get("diagnosis") or ""
    return (data["polls"]>=15 and type(submitted) in (float,int) and 0<submitted<=time()-LONG_WAIT_SECONDS
            and bool(diagnosis) and "unavailable" not in diagnosis and "unknown" not in diagnosis
            and "statusReview" not in data and not data.get("error") and not data.get("pollFault")
            and job.state.get("sync")=="current" and state.get("trustImport") is True
            and state.get("versionmode")=="current" and not state.get("partial") and not state.get("error")
            and bool(state.get("importid")) and state.get("cursor") not in (0,"0","",None)
            and state.get("lastevent") in ("JobQueued","JobStart","JobProgress","JobWarning"))


def blob_lanes(job,data,progress):
    """Compare Azure concurrency on small mail while keeping the source read cap."""
    from import_clock import mail_group
    work=progress["package"]
    if (job.state.get("sync")!="current" or job.state.get("limited")
            or not data.get("protectNumbers") or not data.get("stagingOpened")
            or data.get("attempts") or data.get("error") or data.get("limited")
            or data.get("pressurestage") or data.get("downloadFault")
            or type(data.get("admitted")) is not int or not 1<=data["admitted"]<=5
            or not work.get("child") or work.get("singleRevisionBlobs") is not True
            or work.get("pausedReads") or work.get("firstNumber") or not mail_group(progress)
            or any(not row.get("etag") or not 0<=row["versions"][0]["bytes"]<=SMALL_BLOB
                   for row in progress["batch"]["documents"])):
        return 4
    # The package UUID is bound to the immutable assignment in the queue
    # consumer. Compare six and eight transfers only at position three.
    if data["admitted"]<=2 or (data["admitted"]==3 and work["child"][-1] in "02468ace"):
        return 8
    return 6


def advance(job,data,save):
    from job_worker import cleanup
    import selection_scope
    progress=selected(data["local"])
    work=progress["package"]
    fresh=data.pop("newDownload",None) is True and set(work)=={"ids","child"}
    outcomes=progress["outcomes"]
    initial=outcomes[work["ids"][0]]["import"]
    state=work.setdefault("import",dict(initial,job=work["child"],phase="preparing"))
    package=Package(state,job,progress)
    package.prepared_package=True
    package.lanes=min(3,package.lanes) if data["step"]=="verify" else min(5,package.lanes)

    def update(phase,**fields):
        fields.pop("detail",None)
        if phase=="submitted" and fields.get("importid"):
            data.setdefault("submittedAt",time())
        if phase in ("imported","failed") and state["phase"]=="submitted":
            data.setdefault("terminalObservedAt",time())
        state.update(fields,phase=phase)
        save(data)

    step=data["step"]
    if selection_scope.selected(job.state):
        selection_scope.assignment(job,data)
        if step=="download" or step=="import" and state["phase"]=="preparing":
            selection_scope.current_members(job,(outcomes[key]["import"] for key in work["ids"]))
        elif step=="verify":
            selection_scope.load(job,verify=True)
    if work.get("parentPending") and step not in ("download","package"):
        raise TrialError("InvalidPackageStage")
    if step=="download":
        if state["phase"]!="preparing" or work.get("deferred") or state.get("importid"):
            raise TrialError("InvalidPackageStage")
        if (fresh and job.state.get("sync")=="current" and not job.state.get("limited")
                and not any(data.get(k) for k in ("downloadPauses","downloadFault","attempts","error","limited"))):
            from import_clock import mail_group
            if mail_group(progress):
                # Consume the one-use hint under the package lease before any
                # source read. Even a crash before the next save now resumes
                # with the ordinary per-child inventory checks.
                save(data)
                package.first_download=True
        # A previous coordinator may have assigned this download without a
        # pooled reader budget. Keep it bounded during a rolling deployment.
        package.buffer_lanes=data.get("bufferLanes",2)
        if data.get("staggerSmall") is True:
            # The last few files can fall below the pooled reader threshold.
            # Keep their original cap even when using ordinary connections.
            package.lanes=min(package.lanes,package.buffer_lanes)
        with timed(package.timing,"download"):
            delay=download(package)
        if delay:
            return "download",delay
        return "package",0
    if step=="package":
        with timed(package.timing,"prepare"):
            prepare(package)
        if (job.state.get("sync")=="current" and state.get("versionmode")=="current"
                and state.get("trustImport") is True and not work.get("historyStaging")
                and 64<=len(work["ids"])<=CURRENT_ITEMS):
            data["protectNumbers"]=True
        data.setdefault("preparedAt",time())
        return "prepared",0
    if step=="import":
        if state["phase"]=="preparing":
            data.setdefault("uploadStartedAt",time())
            package.blob_lanes=blob_lanes(job,data,progress)
            work.pop("blobLanes",None)
            package.submit(update)
        if state["phase"]=="dispatching":
            # Never repeat a POST with an unknown acknowledgement.
            return "readback",60
        if state["phase"]=="submitted" and state.get("importid"):
            if "firstStatusDelay" not in data:
                data["firstStatusDelay"]=first_status_delay(job,data,progress)
            return "status",data["firstStatusDelay"]
        raise TrialError("MissingImportId")
    if step=="status":
        if state["phase"]=="submitted":
            package.status_only=True
            package.service_clock=data.setdefault("serviceClock",{})
            package.service_report=data.setdefault("serviceReport",{})
            rows=progress["batch"]["documents"]
            package.section_status=(not data.get("terminalObservedAt") and job.state.get("sync")=="current"
                                    and state.get("trustImport") is True
                                    and state.get("versionmode")=="current" and len(rows)==1
                                    and rows[0]["path"].casefold().endswith(".one")
                                    and work["ids"]==[rows[0]["id"]] and not work.get("deferred")
                                    and not work.get("historyStaging"))
            data["polls"]=data.get("polls",0)+1
            if review_due(job,data,state):
                # Do not advance the real cursor or interpret this as an acknowledgement.
                data["statusReview"]=diagnose_wait(package)
                data["lastPollAt"]=time()
                return "status",60
            package.verify(update)
            if state["phase"]=="submitted":
                data["lastPollAt"]=time()
        if state["phase"]=="submitted":
            if data["polls"]>=4 and not data.get("diagnosis"):
                data["diagnosis"]=diagnose_wait(package)
            return "status",60
        if state["phase"]=="failed":
            # SharePoint reports package totals. Only JobEnd with a positive
            # partial count permits independent checks of new current files.
            files=str(state.get("files",""))
            if (not state.get("trustImport") and state.get("error")=="ImportErrors" and state.get("operation")=="migration-service"
                    and files.isdecimal() and 0<int(files)<len(outcomes)
                    and job.state.get("sync")=="current" and state.get("versionmode")=="current"
                    and all(not item.get("previous") for item in outcomes.values())):
                update("imported",partial=True)
                return "readback",0
            for result in outcomes.values():
                result["import"].update(phase="failed")
                result.update(outcome="failed",reason=state.get("error","PackageImportFailed"))
            return "done",0
        if state["phase"]!="imported":
            raise TrialError("UnexpectedPackageState")
        from section_lock import initial_delay, observe_section
        delay=initial_delay(job,data,progress,time())
        if delay and vars(package).get("section_status") is True:
            observe_section(package,data,time)
            delay=max(0,data["sectionReadyAt"]-time())
        return "readback",delay
    if step!="verify":
        raise TrialError("InvalidPackageStage")
    if data.get("sectionReadyAt",0)>time():
        return "readback",max(0,data["sectionReadyAt"]-time())
    if not state.get("trustImport") and state["phase"]=="imported" and not any(r.get("omission") for r in progress["batch"]["documents"]):
        import sample_check
        if sample_check.prepare(job,package,data,save)=="retry":
            return "verify",30
    if state.get("partial"):
        for member in package.members:
            member.partial_import=True
    elif (state["phase"]=="imported" and state.get("importid") and state.get("trustImport") is True
            and state.get("versionmode")=="current" and job.state.get("sync")=="current"
            and data.get("terminalObservedAt") and data.get("serviceClock",{}).get("JobEnd")
            and not data["serviceClock"].get("ambiguous") and not state.get("error")
            and not work.get("historyStaging")
            and all(not o.get("previous") and not o.get("publishing") and not o.get("moveobserved")
                    and o["import"].get("trustImport") is True for o in outcomes.values())):
        for member in package.members:
            member.confirmed_current_import=True
        if (len(package.members)==1 and data.get("sectionReadyAt")
                and data.get("serviceReport",{}).get("sectionFiles")==1
                and not data.get("sectionLock") and not data.get("attempts")
                and progress["batch"]["documents"][0]["path"].casefold().endswith(".one")):
            package.members[0].section_versions=True
    if state["phase"] in ("imported","dispatching"):
        with timed(package.timing,"verifyread"):
            package.read_back(update,recovering=state["phase"]=="dispatching")
    if state["phase"]!="verified":
        raise TrialError("IncompletePackageReadback")
    for pos,key in enumerate(work["ids"]):
        child=outcomes[key]["import"]
        if child["phase"] not in ("failed","mismatch","verified"):
            raise TrialError("IncompletePackageReadback")
        if child["phase"]=="failed" and child.get("error")=="StagedItemNotFound":
            outcomes[key].update(outcome="failed",reason="StagedItemNotFound")
        child["lastInPackage"]=pos==len(work["ids"])-1
    if not state.get("cleaned") and not state.get("partial"):
        job.guard()
        with timed(package.timing,"verifycleanup"):
            cleanup(job.blobs,state["job"])
            cleanup_current(job,progress,original=data["local"])
        update("verified",cleaned="yes")
    if work.get("historyStaging"):
        # Existing destination identities and conditional swaps stay with
        # the parent. Queue verification never publishes an upgrade.
        if (job.state.get("sync")!="history" or state.get("versionmode")!="history"
                or not state.get("importid") or state.get("partial")):
            raise TrialError("InvalidPackageStage")
        return "staged",0
    with timed(package.timing,"verifypublish"):
        from staging_index import publication_index
        job.publication_index=publication_index(package,progress)
        if (job.state.get("sync")=="current" and state.get("versionmode")=="current"
                and state.get("importid") and state.get("trustImport") is True and not state.get("partial")
                and state.get("cleaned")=="yes" and len(work["ids"])>=64):
            from threading import Lock
            job.version_probe=(Lock(),work.setdefault("expandedCheck",{}))
        import section_lock
        if section_lock.eligible(job,data,progress):
            job.section_delivery=data
            try:
                remaining=data.get("sectionLock",{}).get("until",0)-time()
                if remaining>0:
                    return "readback",remaining
                delay=publish(job,progress)
            except section_lock.LockedMove:
                return "readback",max(0,data["sectionLock"]["until"]-time())
            finally:
                del job.section_delivery
        elif data.get("sectionLock") and not all(item.get("outcome") for item in outcomes.values()):
            raise TrialError("InvalidPackageStage")
        else:
            delay=publish(job,progress)
        if delay:
            return "verify",delay
    # Inspect the actual record sent to storage, including filtered packages.
    # Never replay a move or announce completion without all terminal results.
    if any(not data["local"]["outcomes"][key].get("outcome") for key in work["ids"]):
        return "uncertain",0
    return "done",0


def observed_members(package):
    """Bound the diagnostic to one package, rejecting incomplete or foreign pages."""
    from uuid import UUID,uuid5
    from source_inventory import children_page
    drive=package.state["destdrive"]
    folder=package.saved("folder.json")["id"]
    root=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(folder)+"/children"
    url=root+"?$select=id,parentReference,sharepointIds&$top=249"
    expected={str(uuid5(UUID(child.job),child.state["file"])) for child in package.members}
    if len(expected)!=len(package.members) or len(expected)>CURRENT_ITEMS:
        raise ValueError("InvalidPackageMembers")
    seen,found,items=set(),set(),set()
    for _ in range(3):
        if not children_page(root,url) or url in seen:
            break
        seen.add(url)
        page=package.request("import-members",url)
        if not isinstance(page.get("value"),list):
            break
        for item in page["value"]:
            ref=item.get("parentReference") or {}
            identity=str(UUID(item["sharepointIds"]["listItemUniqueId"]))
            if (ref.get("driveId")!=drive or ref.get("id")!=folder
                    or not item.get("id") or item["id"] in items or identity in found
                    or identity not in expected):
                raise ValueError("UnexpectedStagingMember")
            found.add(identity)
            items.add(item["id"])
        if "@odata.nextLink" not in page:
            return f"present{len(found)}of{len(expected)}"
        url=page["@odata.nextLink"]
    raise ValueError("IncompleteStagingObservation")


def diagnose_wait(package):
    """Classify a long-running import. Never publish from observations alone."""
    import json
    from uuid import UUID
    import re
    job_id=str(UUID(package.state["importid"]))
    flags=set()
    reading_events=True
    try:
        result=package.request("migration-progress",package.site+
            f"/_api/site/GetMigrationJobProgress(jobId='{job_id}',nextToken=0)")
        reading_events=False
        payload=result.get("GetMigrationJobProgress",result)
        logs=payload["Logs"]
        if isinstance(logs,dict):
            logs=logs["results"]
        for raw in logs:
            event=json.loads(raw) if isinstance(raw,str) else raw
            kind=event.get("Event")
            if str(UUID(str(event.get("JobId"))))!=job_id:
                raise ValueError("UnexpectedMigrationJob")
            if kind in ("JobQueued","JobStart","JobProgress","JobEnd","JobWarning","JobError","JobFatalError","JobPostponed"):
                flags.add(kind)
            if kind in ("JobWarning","JobError","JobFatalError"):
                message=str(event.get("Message") or event.get("ErrorMessage") or "").lower()
                message=re.sub(r"https?://\S+|\S+@\S+"," ",message)
                for word in ("version","author","permission","duplicate","already exists","throttl",
                             "timeout","retry","content type","user","field","onenote","locked","checkout",
                             "schema","conflict","not found","size","metadata","virus","invalid","mapping"):
                    if word in message:
                        flags.add(word.replace(" ","-"))
                code=str(event.get("ErrorCode",""))
                if re.fullmatch(r"-?\d{1,10}",code):
                    flags.add("code"+code)
        flags.add(observed_members(package))
    except (TrialError,HTTPError) as error:
        if error.code in (429,503,"HTTP429","HTTP503") or (reading_events and error.code in (500,"HTTP500")):
            raise
        if isinstance(error,HTTPError):
            error.close()
        flags.add("unavailable")
    except (ValueError,TypeError,KeyError,AttributeError,OSError,ResourceNotFoundError):
        flags.add("unknown")
    return "+".join(sorted(flags))[:240]
