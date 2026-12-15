"""The existing page owner checkpoints membership and merges closed packages."""
from copy import copy
from time import time,monotonic
from uuid import UUID

from azure.core.exceptions import AzureError,ResourceExistsError,ResourceNotFoundError

import library_package
import job_gate
from copy_timing import timed
import history_packages
import import_clock
import failure_index
import pipeline_buffer as buffer
import pipeline_store as store
from pipeline_steps import selected as selected_members, selection_valid
from revision_diagnostics import refresh_candidates
from staging_names import notebook
from trial_import import TrialError


def can_split(job,row):
    # Only a pre-dispatch fallback writes this suffix. Existing target paths
    # marked serial by the planner never receive it.
    return (row.get("serial") and row.get("workid","").endswith("/serial")
            and "/split/" not in row["workid"] and job.state.get("sync")=="current")


def seed_download(job,progress):
    """Start a current package before processing unrelated folder attributes."""
    batch=progress["batch"]
    if (getattr(job,"pipeline_enabled",False) is not True or job.state.get("sync")!="current"
            or job.state.get("limited") or "package" in progress or "pipeline" in progress
            or progress["outcomes"] or not batch["documents"] or batch.get("seeded")
            or batch.get("processed",0)>=len(batch["folders"])):
        return False
    batch["seeded"]=True
    progress["pipeline"]=[]
    try:
        return refill(job,progress)
    finally:
        if not progress["pipeline"]:
            del progress["pipeline"]


def resume_tail(job,progress):
    """Refill a drained window before the serial tail, without racing a publication."""
    batch=progress["batch"]
    if (getattr(job,"pipeline_enabled",False) is not True or job.state.get("sync")!="current"
            or job.state.get("limited") or "package" in progress or "pipeline" in progress
            or len(batch["documents"])<2000 or "next" not in batch
            or any(r and not r.get("outcome") for r in progress["outcomes"].values())
            or not buffer.extend(job,progress)):
        return False
    progress["pipeline"]=[]
    if refill(job,progress):
        return True
    del progress["pipeline"]
    return False


LONG_DOWNLOAD_BYTES=500_000_000


def reserve_batch(job,pending):
    """Keep the last free download slot useful while large singletons run."""
    if job.state.get("sync")!="current" or buffer.download_limit(job)<2:
        return False
    active=[d for d in pending if d["step"]=="download"]
    if (len(active)!=buffer.download_limit(job)-1
            or sum(d["step"] in ("package","prepared") for d in pending)>=2):
        return False
    for data in active:
        rows=data["local"]["batch"]["documents"]
        if len(rows)!=1 or library_package.volume(rows[0])<LONG_DOWNLOAD_BYTES:
            return False
    return True


def select_package(planner,progress,scratch,rows,limit,skip_existing,*,prefer_batch=False):
    """Measure coordinator selection only, without emitting per-file request logs."""
    stats=None
    if planner.state.get("sync")=="current":
        stats=progress["sync"].setdefault("planning",{})
        stats["attempts"]=stats.get("attempts",0)+1
        # The planner is a shallow copy. Only aggregate counts go into the
        # parent checkpoint, never a listing or a previous absence decision.
        planner.planning_stats=stats
    with timed(stats,"elapsed"):
        if (prefer_batch and rows and library_package.volume(rows[0])>library_package.CURRENT_BYTES):
            ordinary=[row for row in rows if library_package.volume(row)<=library_package.CURRENT_BYTES]
            if ordinary and library_package.start(planner,scratch,ordinary,limit=limit,skip_existing=skip_existing):
                return True
            # All smaller paths may be existing files. Leave them with the
            # serial owner and keep the original singleton eligible.
            rows=rows[:1]
        return library_package.start(planner,scratch,rows,limit=limit,skip_existing=skip_existing)


def check_selection(job,progress,scratch,rows):
    """Check only the tentative group, before persisting any assignment."""
    if job.state.get("sync")!="current" or not progress["sync"].get("sizechecks"):
        return True
    by_id={row["id"]:row for row in rows}
    keys=scratch["package"]["ids"]
    chosen=[by_id[key] for key in keys]
    waiting=refresh_candidates(job,progress,chosen) or set()
    # Keep unchecked candidates unassigned through quota resets. The other
    # files may proceed, even if a different lead now defines the draft ID.
    # A size increase can also put a full draft over the byte limit.
    kept=[]
    size=0
    for row in chosen:
        key=row["id"]
        amount=library_package.volume(row)
        if key in waiting or (kept and size+amount>library_package.CURRENT_BYTES):
            del scratch["outcomes"][key]
            continue
        scratch["outcomes"][key]["import"]["sourceetag"]=row["etag"]
        if "scopeitem" in scratch["outcomes"][key]["import"]:
            scratch["outcomes"][key]["import"]["scopeitem"]["etag"]=row["etag"]
        kept.append(key)
        size+=amount
    if not kept:
        del scratch["package"]
        job.preflight_wait=True
        return False
    if kept[0]!=keys[0]:
        library_package.initialize(job,scratch,[by_id[k] for k in kept])
    else:
        keys[:]=kept
    return True


def choose_order(job,progress,group):
    """Test a fixed number of new groups before changing the normal order."""
    cursor=progress["sync"]
    limits=vars(job).get("transfer_limits",{})
    if (job.state.get("sync")!="current" or cursor.get("mode")!="current"
            or limits.get("trustImport") is not True or limits.get("upload",1)<2
            or "upgrades" in group or not 64<=len(group["ids"])<=library_package.CURRENT_ITEMS
            or cursor.get("orderStopped")):
        return
    probes=cursor.setdefault("orderProbes",{})
    if len(probes)<3:
        probes.setdefault(group["child"],"waiting")
    if probes.get(group["child"])=="waiting" or (len(probes)==3 and set(probes.values())=={"confirmed"}):
        group["highestFirst"]=True
        return
    # A previous package may advance SharePoint's list counter while the
    # next one is being prepared. Test separation independently of the
    # original order gate, only after an observed occupied file number.
    error=cursor.get("lastimporterror",{})
    if (len(probes)==3 and "held" in probes.values() and "waiting" not in probes.values()
            and group["child"] not in probes and error.get("checked") and error.get("errors")==1
            and error.get("absent")==1 and error.get("number")=="file"
            and error.get("position")==1 and error.get("files")==error.get("matched")
            and type(error.get("matched")) is int and error["matched"]>0
            and error.get("members")==error["matched"]+1):
        trial=cursor.setdefault("spacingProbes",{})
        if len(trial)<3:
            trial.setdefault(group["child"],"waiting")
        if trial.get(group["child"])=="waiting":
            group.update(highestFirst=True,spacedOrder=True)


def observe_order(cursor,data):
    """A missing or reassigned pilot ID prevents wider use in this job."""
    local=data["local"]
    work=local["package"]
    probes=cursor.get("orderProbes",{})
    key=data["key"]
    spaced=cursor.get("spacingProbes",{})
    if key in spaced:
        probes=spaced
    if key not in probes and not work.get("highestFirst"):
        return
    state=work.get("import",{})
    clock=data.get("serviceClock",{})
    if (data["step"]!="done" or state.get("phase")!="verified" or not state.get("importid")
            or state.get("error") or state.get("partial") or not clock.get("JobEnd")
            or clock.get("ambiguous") or work.get("highestFirst") is not True):
        cursor["orderStopped"]=True
    if key in probes:
        clean=(not cursor.get("orderStopped") and type(work.get("renumbered")) is int
               and work["renumbered"]==0 and not work.get("deferred")
               and (key not in spaced or work.get("numberGap")==buffer.MAX_PACKAGES)
               and (not clock.get("issue") or clock.get("notices")=={"warning+none":1})
               and state.get("trustImport") is True and work["child"]==key
               and len(work["ids"])==len(local["outcomes"])>=64
               and set(work["ids"])==local["outcomes"].keys()
               and all(o.get("outcome")=="created" and o.get("contentverified")=="metadata"
                       and not o.get("previous") for o in local["outcomes"].values()))
        probes[key]="confirmed" if clean else "held"


def plan(job,progress,rows):
    """Choose disjoint chunks before any worker can publish. Existing targets stay serial."""
    if (not getattr(job,"pipeline_enabled",False) or "package" in progress or "pipeline" in progress
            or not rows or job.state.get("limited")):
        return False
    job_gate.check(job)
    if rows[0].get("serial"):
        if not can_split(job,rows[0]) or rows[0]["id"] in progress["outcomes"]:
            return False
        # The last sibling may have finished while the abandoned group was
        # waiting. Restart the queue from unclaimed members only.
        progress["pipeline"]=[]
        if refill(job,progress):
            return True
        del progress["pipeline"]
        return False
    planner=copy(job)
    planner.checkpoint=lambda data: None
    scratch=dict(outcomes=dict(progress["outcomes"]),folders=progress["folders"])
    selected=[]
    prefer_batch=False
    used=set()
    current=job.state.get("sync")=="current"
    limit=library_package.CURRENT_ITEMS
    if not current:
        limit=min(250,(len(rows)+1)//2) if len(rows)>=48 else min(len(rows),250)
    for _ in range(min(2,buffer.download_limit(job))):
        available=[]
        names=set()
        for row in rows:
            path=row["path"].casefold()
            name=path.rsplit("/",1)[-1]
            if row.get("serial") or path in used or name in names or row["id"] in scratch["outcomes"]:
                continue
            names.add(name)
            if row["path"].rpartition("/")[0] not in progress["folders"]:
                if current:
                    continue
                break
            available.append(row)
            if not current and len(available)>=limit:
                break
        if not select_package(planner,progress,scratch,available,limit,current,prefer_batch=prefer_batch):
            break
        if not check_selection(job,progress,scratch,available):
            break
        group=scratch.pop("package")
        selected.append(group)
        prefer_batch=(current and buffer.download_limit(job)==2 and group["ids"]==[available[0]["id"]]
                      and library_package.volume(available[0])>=LONG_DOWNLOAD_BYTES)
        used.update(row["path"].casefold() for row in available if row["id"] in scratch["outcomes"])
        rows=[r for r in rows if r["id"] not in scratch["outcomes"]]
        if not rows:
            break
    if not selected:
        return False
    for group in selected:
        choose_order(job,progress,group)
    progress["pipeline"]=selected
    job.checkpoint(progress)
    return True


def adopt(job,progress):
    """Move a previously acknowledged import to status without submitting it again."""
    work=progress.get("package",{})
    state=work.get("import",{})
    if (getattr(job,"pipeline_enabled",False) is not True or "pipeline" in progress
            or state.get("phase")!="submitted" or not state.get("importid")
            or job.state.get("limited")):
        return
    from trial_import import Trial
    from pipeline_worker import bound
    UUID(state["importid"])
    group=dict(ids=work["ids"],child=work["child"])
    if state["job"]!=group["child"] or state.get("parent")!=job.job:
        raise TrialError("PackageIdentityMismatch")
    data=initial(job,progress,group)
    data["step"]="status"
    data["local"]["package"]=work
    data["local"]["outcomes"]={k:progress["outcomes"][k] for k in group["ids"]}
    if not bound(job,data,group["child"]):
        raise TrialError("PackageIdentityMismatch")
    target=Trial(state,job.blobs,job.credential).saved("target.json")
    store.reserve(job,int(target["itemNumber"])+len(group["ids"]),0)
    # The existing page is the outbox until the status record has been created.
    progress["adopted"]=data
    progress["pipeline"]=[group]
    del progress["package"]
    for key in group["ids"]:
        del progress["outcomes"][key]
    job.checkpoint(progress)


def reserve_ordinary(pending):
    """Keep regular work available alongside isolated notebook components."""
    isolated=False
    ready=0
    for data in pending:
        rows=data["local"]["batch"]["documents"]
        if len(rows)==1 and notebook(rows[0]["path"]):
            isolated=True
        elif data["step"] in ("download","package","prepared"):
            ready+=1
    return isolated and ready<2


def refill(job,progress,*,look_ahead=False,pending=()):
    """Fill a free slot without touching the parent cursor or a peer's staging."""
    from library_sync import ensure_folder
    job_gate.check(job, force=True)
    if any("upgrades" in group for group in progress["pipeline"]):
        return False
    prepared=duplicates=unprepared=oversize=0
    active={key for group in progress["pipeline"] for key in group["ids"]}
    rows=progress["batch"]["documents"]
    paths={row["path"].casefold() for row in rows if row["id"] in active}
    large_active=sum(row["id"] in active and library_package.volume(row)>library_package.CURRENT_BYTES
                     for row in rows)
    # Grow singleton preparation only after confirmed large-file publications.
    large_limit=min(progress["sync"].get("importwindow",{}).get("limit",2),
                    2+progress["sync"].get("largesuccess",0)//2)
    available=[]
    names=set()
    splitting=False
    for row in rows:
        path=row["path"].casefold()
        if row["id"] in active or row["id"] in progress["outcomes"] or path in paths:
            continue
        split=bool(can_split(job,row))
        if (row.get("serial") and not split) or (available and splitting!=split):
            continue
        name=path.rsplit("/",1)[-1]
        if name in names:
            duplicates+=1
            continue
        if library_package.volume(row)>library_package.CURRENT_BYTES:
            oversize+=1
            if job.state.get("sync")!="current" or large_active>=large_limit or available:
                continue
        parent=row["path"].rpartition("/")[0]
        if parent not in progress["folders"] and prepared<12 and not vars(job).get("defer_folders"):
            ensure_folder(job,progress,parent)
            prepared+=1
            if vars(job).get("destination_paused"):
                return False
        folder=progress["folders"].get(parent)
        if not folder or folder.get("blocked"):
            unprepared+=1
            continue
        paths.add(path)
        names.add(name)
        splitting=split
        available.append(row)
        if splitting and len(available)>=64:
            break
    progress["batch"]["selection"]=dict(eligible=len(available),duplicates=duplicates,
                                        unprepared=unprepared,oversize=oversize)
    if not available:
        if unprepared and vars(job).get("defer_folders"):
            from staging_allocation import resume_parents
            if resume_parents(job,pending):
                return refill(job,progress,look_ahead=look_ahead,pending=pending)
        return False
    if (not splitting and job.state.get("sync")=="current" and notebook(available[0]["path"])
            and reserve_ordinary(pending)):
        ordinary=[row for row in available if not notebook(row["path"])]
        if ordinary:
            available=ordinary
        elif look_ahead and buffer.extend(job,progress,pending):
            return True
        elif vars(job).get("download_paused"):
            return False
    planner=copy(job)
    planner.checkpoint=lambda data: None
    scratch=dict(outcomes={},folders=progress["folders"])
    # Keep protected paths with the serial owner without cutting a package
    # short or probing the same existing file on every refill.
    limit=library_package.CURRENT_ITEMS if job.state.get("sync")=="current" else 100
    can_extend=(look_ahead and not splitting and job.state.get("sync")=="current"
                and not notebook(available[0]["path"]))
    if (can_extend and len(available)<limit
            and sum(map(library_package.volume,available))<library_package.FILL_TARGET):
        # Even if every path is absent, this page cannot fill the package.
        # Do not spend destination quota probing a plan we will discard.
        if buffer.extend(job,progress,pending):
            return True
        if vars(job).get("download_paused"):
            return False
        can_extend=False
    if splitting:
        # A fresh work ID cannot reopen an abandoned package, even after a crash.
        # Mark the attempt before the normal absence check. Existing targets
        # remain serial. Never mix these rows with fresh work.
        for row in available:
            row["workid"]+="/split/1"
            row.pop("serial")
    started=select_package(planner,progress,scratch,available,limit,True,
                           prefer_batch=not splitting and reserve_batch(job,pending))
    if splitting:
        for row in available:
            if row["id"] not in scratch["outcomes"] and not row.get("serial"):
                row["workid"]=row["workid"].removesuffix("/split/1")
                row["serial"]=True
    if not started:
        return False
    if not splitting and not check_selection(job,progress,scratch,available):
        return False
    if can_extend:
        selected=set(scratch["package"]["ids"])
        chosen=[row for row in available if row["id"] in selected]
        if (len(selected)<limit and not notebook(chosen[0]["path"])
                and sum(map(library_package.volume,chosen))<library_package.FILL_TARGET
                and buffer.extend(job,progress,pending)):
            # The scratch plan has no durable ID or notification yet. Replan
            # against the enlarged batch and recheck all destination paths.
            return True
        if vars(job).get("download_paused"):
            return False
    # A previous scan may have been empty while singletons were in flight.
    # A successful selection invalidates that result for the next refill.
    progress.pop("refillblocked",None)
    if not splitting:
        choose_order(job,progress,scratch["package"])
    progress["pipeline"].append(scratch["package"])
    job.checkpoint(progress)
    return True


def stagger_small(data,active):
    """Keep one small-file package ahead of two peers through shared resets."""
    from download_check import candidates
    local=data["local"]
    keys=local["package"]["ids"]
    rows=local.get("batch",{}).get("documents",[])
    if (len(keys)<180 or len(rows)!=len(keys) or len(active)>=3
            or any(peer.get("bufferLanes") not in (1,2,3) for peer in active)
            or any(local["outcomes"][k]["import"].get("trustImport") is not True for k in keys)
            or any(r.get("omission") or library_package.volume(r)>4*1024*1024 for r in rows)):
        return False
    small=candidates({r["id"]:r for r in rows},{})
    if len(small)*2<len(keys):
        return False
    # Never promote a peer in flight. A live two-reader assignment from
    # the previous layout also occupies the lead until it finishes.
    lanes=1 if any(peer["bufferLanes"]>1 for peer in active) else 3
    data.update(bufferLanes=lanes,resumeReaders=lanes,staggerSmall=True)
    return True


def reserve_readers(job,data,states):
    """Choose reader budgets once for each immutable download assignment."""
    if job.state.get("sync")!="current":
        return
    limit=buffer.download_limit(job)
    active=[peer for peer in states if peer["step"]=="download"]
    if limit==3 and stagger_small(data,active):
        return
    # Reusing sockets makes a burst of tiny files much cheaper locally.
    # Share the previous single-package width across dense transfers. Each
    # admitted package retains at least one lane. Sparse groups stay unchanged.
    if len(data["local"]["package"]["ids"])>=64:
        width={1:5,2:3,3:2}.get(limit,1)
        used=sum(d.get("bufferLanes",2) for d in active)
        data["bufferLanes"]=max(1,min(width,5-used))
    if limit!=2:
        return
    if not active:
        if len(data["local"]["package"]["ids"])>=100:
            data["resumeReaders"]=3
    elif (len(active)==1 and type(active[0].get("resumeReaders")) is int
          and active[0]["resumeReaders"] in (1,3)):
        data["resumeReaders"]=4-active[0]["resumeReaders"]


def initial(job,progress,group):
    by_id={row["id"]:row for row in progress["batch"]["documents"]}
    rows=[by_id[key] for key in group["ids"]]
    parents={row["path"].rpartition("/")[0] for row in rows}
    if group.get("downloadAhead"):
        from download_ahead import candidate
        if (len(rows)!=1 or job.state.get("sync")!="current" or "upgrades" in group
                or not candidate(rows[0],progress["sync"])):
            raise TrialError("PackageIdentityMismatch")
        parents=set()
    local=dict(inline=True,folders={p:progress["folders"][p] for p in parents},
               batch=dict(documents=rows),outcomes={},warnings={},
               sync=dict(mode=progress["sync"]["mode"],timing={}))
    library_package.initialize(history_packages.planner(job,group),local,rows)
    if len(rows)==1 and rows[0].get("omission"):
        local["outcomes"][rows[0]["id"]]["retrying"]="failed"
    if local["package"] != dict(ids=group["ids"],child=group["child"]):
        raise TrialError("PackageIdentityMismatch")
    if group.get("downloadAhead"):
        local["package"]["parentPending"]=True
    elif "upgrades" in group:
        local["package"]["historyStaging"]=True
    elif progress["sync"].get("orderTrial")==group["child"] and job.state.get("sync")=="current":
        local["package"]["orderTrial"]=True
    elif group.get("highestFirst") is True and job.state.get("sync")=="current":
        local["package"]["preferredOrder"]=True
        if group.get("spacedOrder") is True and group["child"] in progress["sync"].get("spacingProbes",{}):
            local["package"]["spacedOrder"]=True
    data=dict(parent=job.job,key=group["child"],step="download",due=0,local=local)
    # Only a new assignment gets this hint. The coordinator creates its
    # record conditionally and never adds the hint when reloading one.
    if (job.state.get("sync")=="current" and 228<=len(rows)<=library_package.CURRENT_ITEMS
            and vars(job).get("transfer_limits",{}).get("trustImport") is True
            and set(local["package"])=={"ids","child"}):
        data["newDownload"]=True
    return data


def check_preparation(job,pending,limit,started):
    """A ready notification can arrive while a long coordinator still owns the lease."""
    if (job.state.get("sync")!="current" or job.state.get("limited")
            or vars(job).get("pipeline_continue") or monotonic()-started<4
            or buffer.occupied(pending)>=limit):
        return
    for data in pending:
        if data["step"]!="package":
            continue
        fresh=store.read(store.record(job.blobs,job.job,data["key"]))
        if (fresh["step"]=="prepared" and fresh["parent"]==job.job and fresh["key"]==data["key"]
                and not fresh.get("limited") and not fresh.get("error")):
            # Re-enter through the normal owner and admission checks after
            # release. Never send an import from this stale view of capacity.
            job.pipeline_continue=True
            job.continue_ready=True
            job.prepared_notice=True
            return


def schedule_probe(job,progress,pending):
    """Recheck a sole acknowledged import at the next permitted probe."""
    cursor=progress["sync"]
    due=cursor.get("probeafter",0)
    now=time()
    remaining=due-now
    if (job.state.get("sync")!="current" or job.state.get("limited")
            or not due or not -90<=remaining<=60 or cursor.get("scheduledProbe")==due
            or cursor["importwindow"]["limit"]!=1 or buffer.occupied(pending)!=1
            or vars(job).get("transfer_limits",{}).get("upload",1)<2
            or vars(job).get("destination_paused") or vars(job).get("download_paused")
            or sum(d["step"]=="prepared" for d in pending)<2
            or any(d.get("error") or d.get("limited") for d in pending)):
        return
    active=next((d for d in pending if d["step"]=="status"),None)
    if not active or active.get("polls",0)>=4:
        return
    state=active["local"]["package"].get("import",{})
    if (state.get("phase")!="submitted" or not state.get("importid") or state.get("lastevent")=="JobError"
            or state.get("partial") or state.get("error")):
        return
    delay=4
    waiting=[d for d in pending if d["step"]=="readback"]
    if len(waiting)>=cursor["verifywindow"]["limit"]:
        # A newly admitted verifier can pass 24 durable creations between
        # timer ticks. Allow one parent review, never a new service poll.
        verifying=[d for d in pending if d["step"]=="verify"]
        if (cursor["verifywindow"]["limit"]!=1 or len(verifying)!=1
                or cursor.get("verifyprobeafter",0)>max(due,now)
                or job.transfer_limits.get("trustImport") is not True
                or not active.get("protectNumbers") or state.get("trustImport") is not True
                or verifying[0].get("verifyadmitted")!=1
                or not all(buffer.readback_ready(d,now) for d in waiting)
                or not all(d.get("protectNumbers") and buffer.clean_import(d,now)
                           and import_clock.mail_group(d["local"]) for d in waiting+verifying)):
            return
        delay=20
    elif remaining<=0:
        return
    # This wake-up carries only the parent ID. It cannot grant an import
    # reservation or alter the status poll interval. Timer recovery remains.
    cursor["scheduledProbe"]=due
    job.checkpoint(progress)
    store.send(job.credential,job.job,delay=max(delay,due-time()))


def schedule_range_review(job,progress,pending,limit,verify_limit):
    """Revisit a held list range once. Leave the service poll schedule alone."""
    data=next((d for d in pending if d["step"]=="status" and d.get("rangeReview")=="pending"),None)
    if not data:
        from staging_allocation import mail_review
        cursor=progress["sync"]
        latest=mail_review(job,pending,limit,verify_limit,time(),cursor.get("mailReviewAfter",0))
        if latest:
            cursor["mailReviewAfter"]=latest
            cursor["mailReviews"]=cursor.get("mailReviews",0)+1
            job.checkpoint(progress)
            delay=latest+68-time()
            if delay>0:
                try:
                    store.send(job.credential,job.job,delay=delay)
                except AzureError:
                    # This hint is optional. The ordinary poll and timer remain due.
                    pass
        return
    if data.get("polls")!=1:
        return
    cursor=progress["sync"]
    limits=vars(job).get("transfer_limits",{})
    if (cursor.get("rangeReviewed")==data["key"] or limit<2
            or job.state.get("sync")!="current" or job.state.get("limited")
            or limits.get("trustImport") is not True or limits.get("upload",1)<2
            or not vars(job).get("defer_folders") or vars(job).get("destination_paused")
            or vars(job).get("download_paused") or buffer.occupied(pending)!=1
            or not any(d["step"]=="prepared" for d in pending)
            or sum(d["step"]=="readback" for d in pending)>=verify_limit
            or any(d.get("error") or d.get("limited") for d in pending)):
        return
    from pipeline_worker import range_progress
    if not range_progress(data,fresh=True):
        return
    work=data["local"]["package"]
    first=work["firstNumber"]
    observed=vars(job).get("observed_list_id")
    now=time()
    polled=data["lastPollAt"]
    if (type(first) is not int or type(observed) is not int or not 0<first<=observed<first+len(work["ids"])-1
            or not 0<=now-polled<=42 or not 15<=data.get("due",0)-now<=60):
        return
    # Persist only the deduplication marker. Delivery loss still leaves the
    # regular status and timer untouched. The next lease must query the list.
    cursor["rangeReviewed"]=data["key"]
    job.checkpoint(progress)
    store.send(job.credential,job.job,delay=max(4,polled+30-time()))


def folder_slice(job,progress,pending,deadline):
    """Finish mandatory folder work without delaying the next ready assignment."""
    from library_sync import apply_folders
    from pipeline_window import settling_sections
    active=any(d["step"] in ("import","status","verify") for d in pending)
    if not active and not settling_sections(job,progress,pending,time()):
        return
    batch=progress["batch"]
    before=batch.get("processed",0)
    apply_folders(job,progress,min(deadline,monotonic()+6),lambda *args,**kwargs:None)
    if (not active and batch.get("processed",0)>before and not vars(job).get("destination_paused")
            and not vars(job).get("download_paused")):
        # A new owner lease must recheck the complete window and section
        # deadlines. Leave all assignments, their due times and the cursor alone.
        job.pipeline_continue=True
        job.continue_ready=True


def reconcile(job,progress,save,*,pages_read=0,deadline=None):
    """Only the coordinator writes the parent. A missed send is retried by the timer."""
    from library_sync import report
    from library_document import retain
    job_gate.check(job, force=True)
    import selection_scope
    started=monotonic()
    first_pass=deadline is None
    if first_pass:
        deadline=started+20
    states=[]
    busy=set()
    visible=dict(progress,outcomes=dict(progress["outcomes"]))
    for group in progress["pipeline"]:
        key=group["child"]
        blob=store.record(job.blobs,job.job,key)
        try:
            data=store.read(blob,busy=busy)
        except ResourceNotFoundError:
            adopted=progress.get("adopted")
            if adopted and adopted["key"]==key:
                data=adopted
            else:
                data=initial(job,progress,group)
                reserve_readers(job,data,states)
            store.expect_delivery(data)
            try:
                blob.upload_blob(store.encoded(data),overwrite=False)
            except ResourceExistsError:
                data=store.read(blob,busy=busy)
        if (data["parent"]!=job.job or data["key"]!=key
                or bool(data["local"]["package"].get("historyStaging"))!=("upgrades" in group)
                or (data["step"] in ("download","package","prepared")
                    and bool(data["local"]["package"].get("parentPending"))!=bool(group.get("downloadAhead")))
                or not selection_valid(data["local"],group["ids"])):
            raise TrialError("PackageIdentityMismatch")
        selection_scope.assignment(job,data,progress)
        if data["step"]=="uncertain" and job.state.get("dispatchseal"):
            from package_continuation import withhold_index
            withhold_index(job,progress,data)
        if data["step"]=="uncertain" and job.state.get("readbackseal"):
            from package_continuation import resume_staging
            data=resume_staging(job,blob,data)
            if data is None:
                return True
        if data["step"]=="uncertain" and job.state.get("statusseal") and data.get("pollFault")!="HTTP500":
            from package_continuation import resume_poll
            data=resume_poll(job,blob,data)
            if data is None:
                # Another delivery still holds the lease. Leave the parent
                # preparing for the next timer delivery.
                return True
        states.append(data)
        if data["step"]!="fallback":
            visible["outcomes"].update(data["local"]["outcomes"])
    if any(d["step"]=="uncertain" and d.get("pollFault")=="HTTP500" for d in states):
        from package_continuation import withhold_failed_status
        withhold_failed_status(job,progress,states)
    stages=",".join(d["step"] for d in states)
    job_gate.release(job, *(d["key"] for d in states if d["step"] in ("done", "staged")))
    import_clock.record(progress["sync"],states)
    signals=[d["limited"] for d in states if d.get("limited")]
    until=store.deadline(job)
    cooling=until>time()
    if first_pass:
        job.download_paused=store.download_pause(job)>time()
        if job.state.get("sync")=="current" and vars(job).get("pipeline_enabled") is True:
            job.queue_coordinator=True
            job.destination_paused=store.deadline(job,"publication-pressure")>time()
    download_paused=vars(job).get("download_paused",False)
    if cooling:
        job.state.update(limited=next(iter(signals),"quota"),parallel="2")
    elif until and job.state.get("limited"):
        job.state.update(limited="",parallel="2")
        progress["sync"]["importwindow"]=dict(limit=1,success=0)
        progress.pop("refillblocked",None)
    details=dict(pipelineerrors=",".join(d.get("error","") or "-" for d in states))
    details["pipelinecheck"]=",".join(d.get("diagnosis","-") for d in states)[:500]
    details["packagepolls"]=",".join(str(d.get("polls",0)) for d in states)
    details["importevent"]=",".join(d["local"]["package"].get("import",{}).get("lastevent","-") for d in states)
    if until:
        details.update(limited=job.state.get("limited",""),parallel=job.state.get("parallel","2"))
    details["pressurestage"]=",".join(sorted({d["pressurestage"] for d in states if d.get("pressurestage")}))
    pending=[d for d in states if d["step"] in (*store.STAGES,*buffer.WAITING)]
    if not any(d["step"] in store.STAGES for d in pending) and any(d["step"]=="uncertain" for d in states):
        report(save,visible,"indeterminate",error="ChildImportUncertain",pipelinestages=stages,**details)
        return True
    cursor=progress["sync"]
    if cursor.get("sampledstopped")=="yes" and any(d["step"]=="done" for d in states):
        from sample_check import disabled
        if not disabled(job):
            cursor.pop("sampledstopped",None)
    previous_limit=cursor.get("importwindow",{}).get("limit",2)
    previous_verify=cursor.get("verifywindow",{}).get("limit",2)
    limit=buffer.capacity(job,cursor,states,shared_until=until)
    verify_limit=cursor["verifywindow"]["limit"]
    merged=False
    for data in states:
        if data["step"] in (*store.STAGES,*buffer.WAITING,"uncertain"):
            continue
        merged=True
        local=data["local"]
        observe_order(cursor,data)
        if local["package"].get("sampleFailure"):
            cursor["sampledstopped"]="yes"
        retain(job,local["package"])
        for key,reason in local["package"].get("deferred",{}).items():
            retain(job,local["outcomes"][key])
            progress["outcomes"][key]=dict(local["outcomes"][key],outcome="failed",reason=reason)
            visible["outcomes"][key]=progress["outcomes"][key]
        local=selected_members(local)
        if data["step"]=="withheld":
            reason="DispatchUnconfirmed" if data.get("dispatchUnconfirmed") else "ImportStatusUnavailable"
            failure_index.package_issue(cursor,"service",reason,len(local["outcomes"]))
            for key,result in local["outcomes"].items():
                retain(job,result)
                progress["outcomes"][key]=dict(result,outcome="failed",reason=reason)
                visible["outcomes"][key]=progress["outcomes"][key]
        elif data["step"]=="fallback":
            # The worker exhausted preparation without any dispatch. Preserve
            # this attempt and never manufacture a second identity for a retry.
            failure_index.package_issue(cursor,data.get("failedStage","preparing"),data.get("error"),len(local["outcomes"]))
            for key,result in local["outcomes"].items():
                retain(job,result)
                progress["outcomes"][key]=dict(result,outcome="failed",reason=data.get("error") or "PreparationFailed")
                visible["outcomes"][key]=progress["outcomes"][key]
        elif data["step"]=="staged":
            history_packages.merge(job,progress,data)
        elif data["step"]=="done":
            if any(not item.get("outcome") for item in local["outcomes"].values()):
                from package_continuation import close_unconfirmed
                close_unconfirmed(job,data)
            import_clock.remember_mail(cursor,data)
            state=local["package"].get("import",{})
            if state.get("phase")=="failed" and state.get("operation")=="migration-service":
                failure_index.package_issue(cursor,"service",state.get("error"),len(local["outcomes"]))
            if len(local["outcomes"])==1:
                result=next(iter(local["outcomes"].values()))
                if result.get("outcome")=="created" and result.get("written",0)>library_package.CURRENT_BYTES:
                    cursor["largesuccess"]=cursor.get("largesuccess",0)+1
            progress["outcomes"].update(local["outcomes"])
            progress["warnings"].update(local["warnings"])
        else:
            raise TrialError("UnexpectedPackageState")
        cursor["queuedpackages"]=cursor.get("queuedpackages",0)+1
        cursor["queuedpolls"]=cursor.get("queuedpolls",0)+data.get("polls",0)
    if pending:
        remaining={d["key"] for d in states if d["step"] in (*store.STAGES,*buffer.WAITING,"uncertain")}
        progress["pipeline"]=[g for g in progress["pipeline"] if g["child"] in remaining]
        if merged and "notified" in progress:
            progress["notified"]={k:v for k,v in progress["notified"].items() if k in remaining}
        if merged or limit!=previous_limit or verify_limit!=previous_verify:
            job.checkpoint(progress)
        if not cooling and len(remaining)==len(pending):
            buffer.release(job,pending,limit,verify_limit,progress=progress)
        # Notify new work before spending time resolving another page.
        notified=progress.setdefault("notified",{})
        job_gate.check(job, force=True)
        for data in pending:
            stage,key=data["step"],data["key"]
            if stage in store.STAGES and data["due"]<=time() and (key,stage) not in busy:
                previous=notified.get(key,{})
                if previous.get("stage")!=stage or time()-previous["at"]>=60:
                    store.send(job.credential,job.job,key,stage)
                    notified[key]=dict(stage=stage,at=time())
        if not cooling and len(remaining)==len(pending):
            schedule_probe(job,progress,pending)
            schedule_range_review(job,progress,pending,limit,verify_limit)
        if first_pass and not cooling and not job.state.get("limited") and not vars(job).get("destination_paused"):
            from import_diagnostics import review
            from notebook_check import inspect_stopped_section
            review(job,progress)
            if not vars(job).get("transfer_limits",{}).get("trustImport"):
                inspect_stopped_section(job,progress)
            from publication_audit import audit, inspect_metadata
            inspect_metadata(job,progress)
            if not vars(job).get("transfer_limits",{}).get("trustImport"):
                audit(job,progress)
            if not download_paused:
                from revision_diagnostics import inspect_closed,inspect_deferred
                inspect_closed(job,progress)
                if not vars(job).get("transfer_limits",{}).get("trustImport"):
                    inspect_deferred(job,progress)
        if (not vars(job).get("download_paused") and not vars(job).get("destination_paused")
                and len(remaining)<buffer.MAX_PACKAGES and sum(d["step"]=="download" for d in pending)<buffer.download_limit(job)
                and sum(d["step"]=="package" for d in pending)<3
                and not cooling and not job.state.get("limited") and len(remaining)==len(pending)):
            from download_ahead import plan as download_ahead
            if first_pass and monotonic()<deadline and download_ahead(job,progress,pending):
                return reconcile(job,progress,save,pages_read=pages_read,deadline=deadline)
            reserved=(buffer.reserve_source_capacity(pending,limit) or vars(job).get("destination_paused")
                      or vars(job).get("download_paused"))
            if not reserved and monotonic()>=deadline:
                # A previous iteration added durable work. Publish a sample and
                # yield the lease before resolving another page or package.
                job.pipeline_continue=True
                job.continue_ready=True
            # One page can supply an empty backlog, a second can fill the gap
            # between the Graph page size and the package limit.
            elif (not reserved and (not progress.get("refillblocked") or merged)
                  and refill(job,progress,look_ahead=pages_read<2,pending=pending)):
                grew=len(progress["pipeline"])==len(remaining)
                return reconcile(job,progress,save,pages_read=pages_read+int(grew),deadline=deadline)
            elif vars(job).get("destination_paused") or vars(job).get("download_paused") or vars(job).get("preflight_wait"):
                # Leave unchecked work eligible at the next admission.
                progress.pop("refillblocked",None)
                if vars(job).get("preflight_wait"):
                    job.checkpoint(progress)
            elif not reserved and pages_read==0 and buffer.extend(job,progress,pending):
                return reconcile(job,progress,save,pages_read=1,deadline=deadline)
            elif (not reserved and not progress.get("refillblocked") and not vars(job).get("defer_folders")
                  and not vars(job).get("download_paused")):
                progress["refillblocked"]=True
                job.checkpoint(progress)
        batch=progress["batch"]
        # The coordinator is the sole folder writer. Spend only a short slice
        # on attributes after notifying every eligible stage and refilling.
        if (not vars(job).get("download_paused") and not vars(job).get("destination_paused") and not vars(job).get("defer_folders")
                and job.state.get("sync")=="current" and not cooling and not job.state.get("limited")
                and len(remaining)==len(pending) and batch.get("processed",0)<len(batch["folders"])
                and monotonic()+2<deadline):
            folder_slice(job,progress,pending,deadline)
        details.update(selection=dict(batch.get("selection",{}),folderhold=bool(vars(job).get("defer_folders"))),
                       packagefiles=[len(d["local"]["package"]["ids"]) for d in pending],
                       packagebytes=[sum(v["bytes"] for r in d["local"]["batch"]["documents"]
                                         if r["id"] not in d["local"]["package"].get("deferred",{})
                                         for v in r["versions"]) for d in pending])
        details.update(importactive=str(buffer.occupied(pending)),importlimit=str(limit),
                       importwaiting=str(sum(d["step"]=="prepared" for d in pending)),
                       aheadreason=batch.get("aheadreason","end" if "end" in batch else ""),
                       aheadpages=str(batch.get("ahead",0)))
        details.update(buffer.sample(job,pending))
        details["importidle"]=None
        if (details["importactive"]=="0" and details["importwaiting"]!="0"
                and len(remaining)==len(pending)):
            details["importidle"]=import_clock.idle_sample(job.state,int(details["downloadsample"]))
        details["importwait"]=import_clock.oldest(pending,time())
        details["flowpause"]=("shared" if cooling else "destination" if vars(job).get("destination_paused")
                              else "source" if vars(job).get("download_paused") else "")
        if not cooling:
            check_preparation(job,pending,limit,started)
        report(save,visible,pipelinestages=",".join(d["step"] for d in pending),**details)
        return True
    progress.pop("notified",None)
    progress.pop("refillblocked",None)
    progress.pop("adopted",None)
    del progress["pipeline"]
    job.queue_coordinator=False
    if not cooling and not job.state.get("limited"):
        from import_diagnostics import review
        review(job,progress)
    job.checkpoint(progress)
    report(save,progress,pipelinestages="",**details)
    return False
