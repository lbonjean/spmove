"""One private singleton after a terminal, single-member omission."""
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid5

from azure.core.exceptions import ResourceNotFoundError

import pipeline_store as store
from staging_recheck import inspect
from document_import import ImportFailure


def closed(job,progress,row,result):
    state=result["import"]
    group=str(UUID(state["package"]))
    record=store.read(store.record(job.blobs,job.job,group))
    work=record["local"]["package"]
    summary=work["import"]
    ids=work["ids"]
    key=row["id"]
    peer=record["local"]["outcomes"][key]
    if (record["step"]!="done" or record["key"]!=group or record["parent"]!=job.job
            or work["child"]!=group or summary["job"]!=group or summary["parent"]!=job.job
            or summary.get("operation")!="migration-service" or summary.get("error")!="ImportErrors"
            or summary.get("errors")!="1" or summary.get("files")!=str(len(ids)-1)
            or not summary.get("importid") or not UUID(summary["importid"]).int
            or not (summary["phase"]=="failed" or (summary["phase"]=="verified" and summary.get("partial")))
            or any(summary.get(k)!=job.state.get(k) for k in ("site","destdrive","sourcedrive","submitter"))
            or len(ids)<2 or len(set(ids))!=len(ids) or key not in ids
            or peer.get("child")!=result["child"] or peer.get("reason")!="ImportErrors"
            or peer.get("publishing") or peer.get("previous")
            or any(progress["outcomes"].get(k,{}).get("outcome")!="created" for k in ids if k!=key)):
        return False
    return True


def schedule(job,progress):
    if (getattr(job,"pipeline_enabled",False) is not True or job.state.get("sync")!="current"
            or progress["sync"]["mode"]!="current" or job.state.get("limited") or "package" in progress):
        return False
    active={key for group in progress.get("pipeline",[]) for key in group["ids"]}
    rows=progress["batch"]["documents"]
    outcomes=progress["outcomes"]
    for row in rows:
        key=row["id"]
        result=outcomes.get(key,{})
        state=result.get("import",{})
        if (result.get("outcome")!="failed" or result.get("reason")!="ImportErrors"
                or row.get("omission") or result.get("omissionchecked") or result.get("publishing") or result.get("previous")
                or state.get("phase")!="failed" or state.get("error") not in (None,"ImportErrors")
                or not state.get("package") or state.get("destinationetag")
                or not row["path"].casefold().endswith((".jpg",".jpeg"))
                or key in active or key in progress["batch"].get("removed",[])):
            continue
        parent=progress["folders"].get(row["path"].rpartition("/")[0],{})
        if (not parent.get("id") or parent.get("blocked")
                or any(r["id"]!=key and r["path"].casefold()==row["path"].casefold() for r in rows)):
            continue
        try:
            if not closed(job,progress,row,result):
                continue
            status=inspect(job,row,result,missing_only=True)
            if status!="missing":
                result["omissionchecked"]=status
                job.checkpoint(progress)
                continue
        except (ImportFailure,HTTPError) as error:
            if error.code in ("HTTP429","HTTP503",429,503):
                raise
            if isinstance(error,HTTPError):
                error.close()
            continue
        except (ValueError,TypeError,KeyError,ResourceNotFoundError,URLError,TimeoutError):
            continue
        # The old package remains immutable. Persist the new assignment under
        # the parent lease before the normal outbox can emit a notification.
        old=str(UUID(result["child"]))
        row.update(omission=old,workid=row["workid"]+"/missing")
        child=str(uuid5(UUID(job.job),"package/"+row["workid"]))
        outcomes[key]={"retrying":"failed"}
        progress.setdefault("pipeline",[]).append(dict(ids=[key],child=child))
        job.checkpoint(progress)
        return True
    return False
