"""Bound the working set without advancing a pending synchronization cursor."""
from copy import copy
from time import time

import pipeline_store as store

MAX_PACKAGES=16
# Keep space for downloads and prepared work inside the existing working set.
MAX_IMPORTS=10
MAX_VERIFY=6
STEP_SECONDS=120
WAITING=("ready","prepared","readback")
IN_FLIGHT=("import","status")


def occupied(pending):
    return sum(d["step"] in IN_FLIGHT or (d["step"] in ("readback","verify") and
               d["local"]["package"].get("import",{}).get("phase")=="dispatching") for d in pending)


def capacity(job,cursor,states):
    """Probe acknowledged imports separately from verified publications."""
    window=cursor.setdefault("importwindow",dict(limit=2,success=0))
    verify=cursor.setdefault("verifywindow",dict(limit=2,success=0))
    now=int(time())
    window["limit"]=min(MAX_IMPORTS,window["limit"])
    verify["limit"]=min(MAX_VERIFY,verify["limit"])
    if job.state.get("limited") or any(d.get("limited") for d in states):
        for slot in (window,verify):
            slot.update(limit=1,success=0)
        cursor["probeafter"]=now+300
        return 1
    if job.state.get("sync")!="current":
        verify.update(limit=2,success=0)
        return min(2,window["limit"])
    done=[d for d in states if d["step"]=="done"]
    for data in done:
        local=data["local"]
        if (not local["outcomes"] or any(o.get("outcome")!="created" for o in local["outcomes"].values())
                or local.get("package",{}).get("import",{}).get("partial")):
            # Do not cancel work already accepted by SharePoint.
            window.update(limit=max(1,window["limit"]-1),success=0)
            verify.update(success=0)
            cursor["probeafter"]=now+300
            return window["limit"]
        for slot,key in ((window,"admitted"),(verify,"verifyadmitted")):
            if data.get(key)==slot["limit"]:
                slot["success"]=min(3,slot["success"]+1)
    if now<cursor.get("probeafter",0) or window["limit"]+verify["limit"]>=MAX_PACKAGES-2:
        return window["limit"]
    waiting=any(d["step"]=="readback" for d in states)
    # A full set of independently acknowledged jobs is evidence of admission
    # only. Never count them as completed or infer additional Graph capacity.
    if (not waiting and 2<=window["limit"]<MAX_IMPORTS
            and any(d["step"]=="prepared" for d in states)
            and not any(d.get("error") or d["step"] in ("uncertain","fallback") or
                        d.get("local",{}).get("package",{}).get("import",{}).get("partial")
                        for d in states)):
        accepted=set()
        for d in states:
            if d["step"]!="status":
                continue
            state=d["local"]["package"].get("import",{})
            if (state.get("phase")=="submitted" and state.get("importid")
                    and state.get("lastevent")!="JobError" and d.get("polls",0)<4):
                accepted.add(state["importid"])
        if len(accepted)>=window["limit"]:
            window.update(limit=min(MAX_IMPORTS,MAX_PACKAGES-2-verify["limit"],window["limit"]+2),
                          success=0)
            cursor["probeafter"]=now+60
            return window["limit"]
    if not done:
        return window["limit"]
    slot=verify if waiting else window
    ceiling=MAX_VERIFY if waiting else MAX_IMPORTS
    if slot["success"]>=3 and slot["limit"]<ceiling:
        slot["limit"]+=1
        window["success"]=verify["success"]=0
        cursor["probeafter"]=now+STEP_SECONDS
    return window["limit"]


def extend(job,progress):
    from library_sync import resolve_page
    batch=progress["batch"]
    if (job.state.get("sync")!="current" or "next" not in batch or batch.get("aheadreason")
            or batch.get("ahead",0)>=12 or len(batch["documents"])>=2000):
        return False
    reader=copy(job)
    reader.checkpoint=lambda _: None
    shadow={}
    resolve_page(reader,dict(progress["sync"],link=batch["next"]),shadow)
    page=shadow["batch"]
    old=batch["documents"]+batch["folders"]
    # Delta pages often repeat unchanged ancestors. Keep the original row and
    # its processed flag. Changed identities still require ordered processing.
    for field in ("documents","folders"):
        seen={(r["id"],r["path"],r["etag"]) for r in batch[field] if r.get("etag")}
        page[field]=[r for r in page[field] if (r["id"],r["path"],r.get("etag")) not in seen]
    new=page["documents"]+page["folders"]
    ids={r["id"] for r in old}.union(batch["removed"])
    paths={r["path"].casefold() for r in old}
    if (ids.intersection(page["removed"]) or any(r["id"] in ids or r["path"].casefold() in paths for r in new)
            or page.get("next")==progress["sync"]["link"]):
        # Repeated events require the ordinary ordered page boundary.
        batch["aheadreason"]="overlap"
        job.checkpoint(progress)
        return False
    for field in ("documents","folders","removed"):
        batch[field].extend(page[field])
    del batch["next"]
    key="next" if "next" in page else "end"
    batch[key]=page[key]
    batch["ahead"]=batch.get("ahead",0)+1
    progress.pop("refillblocked",None)
    job.checkpoint(progress)
    return True


def release(job,pending,limit,verify_limit=2):
    """Admit only prepared imports, counting accepted and uncertain submissions."""
    used=occupied(pending)
    verifying=sum(d["step"]=="verify" for d in pending)
    waiting=sum(d["step"]=="readback" for d in pending)
    # First allocate readback capacity. Already submitted jobs can finish even
    # when all verifiers are busy. Keep the readback backlog bounded.
    for data in sorted(pending,key=lambda d:d["step"]!="readback"):
        stage=data["step"]
        if stage=="readback" and verifying>=verify_limit:
            continue
        if stage not in WAITING or (stage=="prepared" and (used>=limit or waiting>=verify_limit)):
            continue
        blob=store.record(job.blobs,job.job,data["key"])
        with store.locked(blob) as lock:
            if not lock:
                continue
            _,save=lock
            current=store.read(blob)
            if current["step"]!=stage:
                continue
            if stage=="readback":
                current.update(step="verify",verifyadmitted=verifying+1)
                verifying+=1
                waiting-=1
            elif stage=="ready":  # Upgrade a staged download from the previous worker.
                current.update(step="package",held=False)
            else:
                used+=1
                current.update(step="import",admitted=used)
            save(current)
            data.update(current)


def sample(job,pending):
    depth=store.download_depth(job.credential)
    now=int(time())
    previous=job.state.get("downloadsample") or "0"
    elapsed=0
    if depth==0 and job.state.get("downloaddepth")=="0" and 0<=now-int(previous)<=150:
        elapsed=int(job.state.get("downloadempty") or 0)+now-int(previous)
    def files(stage):
        return str(sum(len(d["local"]["package"]["ids"]) for d in pending if d["step"]==stage))
    return dict(downloaddepth="" if depth is None else str(depth),downloadsample=str(now),
                downloadfiles=files("download"),downloadready=files("prepared"),downloadempty=str(elapsed))
