"""Bound the working set without advancing a pending synchronization cursor."""
from copy import copy
from time import time

import pipeline_store as store

MAX_PACKAGES=16
MAX_IMPORTS=3
MAX_VERIFY=2
WAITING=("ready","prepared","readback")
IN_FLIGHT=("import","status")


def occupied(pending):
    return sum(d["step"] in IN_FLIGHT or (d["step"] in ("readback","verify") and
               d["local"]["package"].get("import",{}).get("phase")=="dispatching") for d in pending)


def capacity(job,cursor,states):
    """Probe one more slot only after verified work at a saturated limit."""
    window=cursor.setdefault("importwindow",dict(limit=2,success=0))
    window["limit"]=min(MAX_IMPORTS,window["limit"])
    if job.state.get("limited") or any(d.get("limited") for d in states):
        window.update(limit=1,success=0)
    elif job.state.get("sync")=="current":
        for data in states:
            if data["step"]=="done" and data.get("admitted")==window["limit"]:
                outcomes=data["local"]["outcomes"].values()
                if all(o.get("outcome")=="created" for o in outcomes):
                    window["success"]+=1
                else:
                    window["success"]=0
        if window["success"]>=3 and window["limit"]<MAX_IMPORTS:
            window.update(limit=window["limit"]+1,success=0)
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


def release(job,pending,limit):
    """Admit only prepared imports, counting accepted and uncertain submissions."""
    used=occupied(pending)
    verifying=sum(d["step"]=="verify" for d in pending)
    waiting=sum(d["step"]=="readback" for d in pending)
    # First allocate readback capacity. Already submitted jobs can finish even
    # when both verifiers are busy, without launching a third verifier.
    for data in sorted(pending,key=lambda d:d["step"]!="readback"):
        stage=data["step"]
        if stage=="readback" and verifying>=MAX_VERIFY:
            continue
        if stage not in WAITING or (stage=="prepared" and (used>=limit or waiting>=MAX_VERIFY)):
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
                current.update(step="verify")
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
