"""Reassign old eight-file download failures to the isolating downloader once."""
from uuid import UUID, uuid5

from azure.core.exceptions import ResourceNotFoundError

import pipeline_store as store


def recover(job, progress):
    if (job.state.get("sync")!="current" or progress["sync"]["mode"]!="current"
            or "package" in progress or job.state.get("limited")):
        return
    active={key for group in progress.get("pipeline",[]) for key in group["ids"]}
    rows={r["id"]:r for r in progress["batch"]["documents"]
          if r.get("serial") and r["workid"].endswith("/serial/split/1/serial")
          and r["id"] not in progress["outcomes"] and r["id"] not in active
          and r["id"] not in progress["batch"].get("removed",[])}
    if len(rows)<8:
        return
    from pipeline_worker import bound
    checked=progress["batch"].setdefault("checkedfallback",[])
    probes=0
    for row in rows.values():
        if not row.get("serial") or row["id"] in checked:
            continue
        if probes>=8:
            break
        probes+=1
        key=str(uuid5(UUID(job.job),"package/"+row["workid"].removesuffix("/serial")))
        checked.append(row["id"])
        try:
            data=store.read(store.record(job.blobs,job.job,key))
            local=data["local"]
            work=local["package"]
            state=work["import"]
            if (data["step"]!="fallback" or data.get("error")!="ValueError"
                    or len(work["ids"])!=8 or work.get("deferred")
                    or state["job"]!=key or state["phase"]!="preparing" or state.get("importid")
                    or not bound(job,data,key)):
                continue
            if any(a.get("outcome") or a.get("previous") or a.get("publishing")
                   or a["import"]["phase"]!="preparing" or a["import"].get("importid")
                   for a in local["outcomes"].values()):
                continue
            if any(old["id"] not in rows or not rows[old["id"]].get("serial")
                   or old["workid"]+"/serial"!=rows[old["id"]]["workid"]
                   or any(old[k]!=rows[old["id"]][k] for k in ("path","etag","versions"))
                   for old in local["batch"]["documents"]):
                continue
        except (ResourceNotFoundError,ValueError,TypeError,KeyError,IndexError):
            continue
        for identity in work["ids"]:
            member=rows[identity]
            member["workid"]+="/isolated"
            del member["serial"]
    if probes:
        job.checkpoint(progress)
