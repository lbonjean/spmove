"""The existing page owner checkpoints membership and merges closed packages."""
from copy import copy
from time import time,monotonic
from uuid import UUID

from azure.core.exceptions import ResourceExistsError,ResourceNotFoundError

import library_package
import pipeline_buffer as buffer
import pipeline_store as store
from trial_import import TrialError


def plan(job,progress,rows):
    """Choose disjoint chunks before any worker can publish. Existing targets stay serial."""
    if (not getattr(job,"pipeline_enabled",False) or "package" in progress or "pipeline" in progress
            or not rows or job.state.get("limited") or rows[0].get("serial")):
        return False
    planner=copy(job)
    planner.checkpoint=lambda data: None
    scratch=dict(outcomes=dict(progress["outcomes"]),folders=progress["folders"])
    selected=[]
    used=set()
    current=job.state.get("sync")=="current"
    limit=library_package.CURRENT_ITEMS
    if not current:
        limit=min(250,(len(rows)+1)//2) if len(rows)>=48 else min(len(rows),250)
    for _ in range(2):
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
        if not library_package.start(planner,scratch,available,limit=limit,skip_existing=current):
            break
        group=scratch.pop("package")
        selected.append(group)
        used.update(row["path"].casefold() for row in available if row["id"] in scratch["outcomes"])
        rows=[r for r in rows if r["id"] not in scratch["outcomes"]]
        if not rows:
            break
    if not selected:
        return False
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


def refill(job,progress,*,look_ahead=False):
    """Fill a free slot without touching the parent cursor or a peer's staging."""
    from library_sync import ensure_folder
    prepared=duplicates=unprepared=oversize=0
    active={key for group in progress["pipeline"] for key in group["ids"]}
    rows=progress["batch"]["documents"]
    paths={row["path"].casefold() for row in rows if row["id"] in active}
    large_active=sum(row["id"] in active and library_package.volume(row)>library_package.CURRENT_BYTES
                     for row in rows)
    available=[]
    names=set()
    for row in rows:
        path=row["path"].casefold()
        if row["id"] in active or row["id"] in progress["outcomes"] or row.get("serial") or path in paths:
            continue
        name=path.rsplit("/",1)[-1]
        if name in names:
            duplicates+=1
            continue
        if library_package.volume(row)>library_package.CURRENT_BYTES:
            oversize+=1
            if job.state.get("sync")!="current" or large_active>=2 or available:
                continue
        parent=row["path"].rpartition("/")[0]
        if parent not in progress["folders"] and prepared<12:
            ensure_folder(job,progress,parent)
            prepared+=1
        folder=progress["folders"].get(parent)
        if not folder or folder.get("blocked"):
            unprepared+=1
            continue
        paths.add(path)
        names.add(name)
        available.append(row)
    progress["batch"]["selection"]=dict(eligible=len(available),duplicates=duplicates,
                                        unprepared=unprepared,oversize=oversize)
    if not available:
        return False
    planner=copy(job)
    planner.checkpoint=lambda data: None
    scratch=dict(outcomes={},folders=progress["folders"])
    # Keep protected paths with the serial owner without cutting a package
    # short or probing the same existing file on every refill.
    limit=library_package.CURRENT_ITEMS if job.state.get("sync")=="current" else 100
    if not library_package.start(planner,scratch,available,limit=limit,skip_existing=True):
        return False
    if look_ahead and job.state.get("sync")=="current":
        selected=set(scratch["package"]["ids"])
        used=sum(library_package.volume(row) for row in available if row["id"] in selected)
        if len(selected)<limit and used<library_package.FILL_TARGET and buffer.extend(job,progress):
            # The scratch plan has no durable ID or notification yet. Replan
            # against the enlarged batch and recheck all destination paths.
            return True
    progress["pipeline"].append(scratch["package"])
    job.checkpoint(progress)
    return True


def initial(job,progress,group):
    by_id={row["id"]:row for row in progress["batch"]["documents"]}
    rows=[by_id[key] for key in group["ids"]]
    parents={row["path"].rpartition("/")[0] for row in rows}
    local=dict(inline=True,folders={p:progress["folders"][p] for p in parents},
               batch=dict(documents=rows),outcomes={},warnings={},
               sync=dict(mode=progress["sync"]["mode"],timing={}))
    library_package.initialize(job,local,rows)
    if local["package"] != dict(ids=group["ids"],child=group["child"]):
        raise TrialError("PackageIdentityMismatch")
    return dict(parent=job.job,key=group["child"],step="download",due=0,local=local)


def reconcile(job,progress,save,*,expanded=False,deadline=None):
    """Only the coordinator writes the parent. A missed send is retried by the timer."""
    from library_sync import report
    from library_document import retain
    first_pass=deadline is None
    if first_pass:
        deadline=monotonic()+20
    states=[]
    visible=dict(progress,outcomes=dict(progress["outcomes"]))
    for group in progress["pipeline"]:
        key=group["child"]
        blob=store.record(job.blobs,job.job,key)
        try:
            data=store.read(blob)
        except ResourceNotFoundError:
            adopted=progress.get("adopted")
            if adopted and adopted["key"]==key:
                data=adopted
            else:
                data=initial(job,progress,group)
            try:
                blob.upload_blob(store.encoded(data),overwrite=False)
            except ResourceExistsError:
                data=store.read(blob)
        if (data["parent"]!=job.job or data["key"]!=key
                or data["local"]["package"]["ids"]!=group["ids"]):
            raise TrialError("PackageIdentityMismatch")
        states.append(data)
        if data["step"]!="fallback":
            visible["outcomes"].update(data["local"]["outcomes"])
    stages=",".join(d["step"] for d in states)
    signals=[d["limited"] for d in states if d.get("limited")]
    until=store.deadline(job)
    cooling=until>time()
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
    limit=buffer.capacity(job,cursor,states)
    verify_limit=cursor["verifywindow"]["limit"]
    rows={r["id"]:r for r in progress["batch"]["documents"]}
    merged=False
    for data in states:
        if data["step"] in (*store.STAGES,*buffer.WAITING,"uncertain"):
            continue
        merged=True
        local=data["local"]
        retain(job,local["package"])
        if data["step"]=="fallback":
            for result in local["outcomes"].values():
                retain(job,result)
            # Never reuse an abandoned staging identity or submit a partially prepared manifest.
            for key in local["package"]["ids"]:
                row=rows[key]
                row.update(serial=True,workid=row["workid"]+"/serial")
        elif data["step"]=="done":
            if any(not item.get("outcome") for item in local["outcomes"].values()):
                raise TrialError("IncompletePackage")
            progress["outcomes"].update(local["outcomes"])
            progress["warnings"].update(local["warnings"])
        else:
            raise TrialError("UnexpectedPackageState")
        cursor["queuedpackages"]=cursor.get("queuedpackages",0)+1
        cursor["queuedpolls"]=cursor.get("queuedpolls",0)+data.get("polls",0)
    if pending:
        remaining={d["key"] for d in states if d["step"] in (*store.STAGES,*buffer.WAITING,"uncertain")}
        progress["pipeline"]=[g for g in progress["pipeline"] if g["child"] in remaining]
        if merged:
            job.checkpoint(progress)
        if not cooling and len(remaining)==len(pending):
            buffer.release(job,pending,limit,verify_limit)
        # Notify new work before spending time resolving another page.
        notified=progress.setdefault("notified",{})
        for data in pending:
            stage,key=data["step"],data["key"]
            if stage in store.STAGES and data["due"]<=time():
                previous=notified.get(key,{})
                if previous.get("stage")!=stage or time()-previous["at"]>=60:
                    store.send(job.credential,job.job,key,stage)
                    notified[key]=dict(stage=stage,at=time())
        if first_pass and not cooling and not job.state.get("limited"):
            from import_diagnostics import review
            review(job,progress)
        if (first_pass and not cooling and not job.state.get("limited") and len(remaining)==len(pending)
                and sum(d["step"] in ("readback","verify") for d in pending)<verify_limit
                and monotonic()<deadline):
            from staging_recheck import recover_idle
            # Drain legacy package-wide failures within a bounded spare interval.
            # Do not delay new admission or hold the coordinator for a large file.
            recovery_deadline=min(deadline,monotonic()+7)
            for _ in range(6):
                if monotonic()>=recovery_deadline:
                    break
                recovered=recover_idle(job,progress)
                if recovered is None:
                    break
                visible["outcomes"][recovered]=progress["outcomes"][recovered]
        if (len(remaining)<buffer.MAX_PACKAGES and sum(d["step"]=="download" for d in pending)<2
                and sum(d["step"]=="package" for d in pending)<3
                and not cooling and not job.state.get("limited") and len(remaining)==len(pending)):
            if monotonic()>=deadline:
                # A previous iteration added durable work. Publish a sample and
                # yield the lease before resolving another page or package.
                job.pipeline_continue=True
                job.continue_ready=True
            elif (not progress.get("refillblocked") or merged) and refill(job,progress,look_ahead=not expanded):
                grew=len(progress["pipeline"])==len(remaining)
                return reconcile(job,progress,save,expanded=expanded or grew,deadline=deadline)
            elif not expanded and buffer.extend(job,progress):
                return reconcile(job,progress,save,expanded=True,deadline=deadline)
            elif not progress.get("refillblocked"):
                progress["refillblocked"]=True
                job.checkpoint(progress)
        batch=progress["batch"]
        details.update(selection=batch.get("selection",{}),
                       packagefiles=[len(d["local"]["package"]["ids"]) for d in pending],
                       packagebytes=[sum(v["bytes"] for r in d["local"]["batch"]["documents"]
                                         for v in r["versions"]) for d in pending])
        details.update(importactive=str(buffer.occupied(pending)),importlimit=str(limit),
                       importwaiting=str(sum(d["step"]=="prepared" for d in pending)),
                       aheadreason=batch.get("aheadreason","end" if "end" in batch else ""),
                       aheadpages=str(batch.get("ahead",0)))
        details.update(buffer.sample(job,pending))
        report(save,visible,pipelinestages=",".join(d["step"] for d in pending),**details)
        return True
    progress.pop("notified",None)
    progress.pop("refillblocked",None)
    progress.pop("adopted",None)
    del progress["pipeline"]
    if not cooling and not job.state.get("limited"):
        from import_diagnostics import review
        review(job,progress)
    job.checkpoint(progress)
    report(save,progress,pipelinestages="",**details)
    return False
