"""Continue untouched work after an older filtered package lost a terminal result."""
import json
from uuid import UUID

from azure.core import MatchConditions
from library_job import LibraryJob, claim_key
from pipeline_buffer import digest, MAX_PACKAGES
from pipeline_store import read, record
from pipeline_worker import bound
from trial_import import TrialError


def eligible(state):
    return (state.get("kind")=="library" and state.get("sync")=="current"
            and state.get("phase")=="failed" and state.get("error")=="IncompletePackage"
            and state.get("stage")=="sync" and state.get("versionmode")=="current" and state.get("ended")
            and not state.get("cleaned") and not state.get("sealedpackage"))


def missing_results(job,data):
    local=data["local"]
    work=local["package"]
    state=work["import"]
    if (data["step"]!="done" or not work.get("deferred") or work.get("historyStaging")
            or state.get("job")!=data["key"] or state.get("parent")!=job.job
            or state.get("phase")!="verified" or state.get("cleaned")!="yes"
            or state.get("trustImport") is not True or state.get("partial") or not state.get("importid")
            or state.get("versionmode")!="current" or not bound(job,data,data["key"])):
        raise TrialError("IncompletePackage")
    missing=[]
    for key in work["ids"]:
        result=local["outcomes"][key]
        child=result["import"]
        if (result.get("previous") or child.get("trustImport") is not True
                or child["phase"] not in ("verified","mismatch","failed")):
            raise TrialError("IncompletePackage")
        if not result.get("outcome"):
            if "written" in result or result.get("reason"):
                raise TrialError("IncompletePackage")
            missing.append(key)
        elif result["outcome"] not in ("failed","created","conflicted"):
            raise TrialError("IncompletePackage")
    return missing


def check_dispatch(job,data,acknowledged):
    """Keep accepted imports on the status or verification path across a restart."""
    stage=data["step"]
    service=data["local"]["package"].get("import",{})
    if stage=="download" and not service and not data.get("submittedAt"):
        return
    phase=service.get("phase")
    if (service.get("job")!=data["key"] or service.get("parent")!=job.job
            or any(service.get(k)!=job.state[k] for k in ("site","sourcedrive","destdrive","versionmode"))):
        raise TrialError("IncompletePackage")
    if phase=="preparing" and stage in ("download","package","ready","prepared","import","fallback"):
        if service.get("importid") or data.get("submittedAt"):
            raise TrialError("IncompletePackage")
        return
    # A worker can persist the service response before changing its queue stage.
    allowed={"import":("submitted",),"status":("submitted","imported","failed"),
             "readback":("imported",),"verify":("imported","verified"),"done":("verified","failed")}
    if phase not in allowed.get(stage,()):
        raise TrialError("IncompletePackage")
    try:
        identity=UUID(str(service.get("importid")))
    except ValueError:
        raise TrialError("IncompletePackage") from None
    if not identity.int or identity in acknowledged:
        raise TrialError("IncompletePackage")
    acknowledged.add(identity)


def inspect(job):
    """Check the existing claim and exact membership. Never dispatch or write a package."""
    owner=json.loads(job.blobs.get_blob_client("jobs",claim_key(job.state)).download_blob().readall())
    if owner.get("job")!=job.job:
        raise PermissionError
    progress=job.progress()
    groups=progress.get("pipeline",[])
    if (not progress.get("inline") or progress.get("package") or progress["sync"]["mode"]!="current"
            or not 1<=len(groups)<=MAX_PACKAGES):
        raise TrialError("IncompletePackage")
    documents=progress["batch"]["documents"]
    rows={r["id"]:r for r in documents}
    if len(rows)!=len(documents):
        raise TrialError("IncompletePackage")
    seen=set(progress["outcomes"])
    acknowledged=set()
    seal=None
    for group in groups:
        data=read(record(job.blobs,job.job,group["child"]))
        local=data["local"]
        ids=group["ids"]
        if (not bound(job,data,group["child"]) or seen.intersection(ids) or "upgrades" in group
                or local["batch"]["documents"]!=[rows[key] for key in ids]):
            raise TrialError("IncompletePackage")
        check_dispatch(job,data,acknowledged)
        seen.update(ids)
        if data["step"]=="done" and any(not local["outcomes"][k].get("outcome") for k in local["package"]["ids"]):
            if seal:
                raise TrialError("IncompletePackage")
            seal=(digest(data),len(missing_results(job,data)))
    if not seal or not seal[1]:
        raise TrialError("IncompletePackage")
    return seal


def close_unconfirmed(job,data):
    """Only the coordinator's in-memory copy changes. Retain the original sealed record."""
    if not job.state.get("sealedpackage") or digest(data)!=job.state["sealedpackage"]:
        raise TrialError("IncompletePackage")
    for key in missing_results(job,data):
        data["local"]["outcomes"][key].update(outcome="failed",reason="UnconfirmedPublication")


def continue_remaining(blobs,credential,account,payload):
    from job_worker import control_properties
    if not isinstance(payload,dict) or set(payload)!={"job"} or not isinstance(payload["job"],str):
        raise PermissionError
    key=str(UUID(payload["job"]))
    control=blobs.get_container_client("spmove-job-"+key)
    props=control_properties(blobs,control)
    state=props.metadata
    if state.get("job")!=key or state.get("submitter")!=account["id"]:
        raise PermissionError
    if not eligible(state):
        raise TrialError("IncompletePackage")
    with control.acquire_lease(lease_duration=60) as lease:
        job=LibraryJob(state,blobs,credential)
        fingerprint,count=inspect(job)
        # A stale request or expired lease cannot overwrite a concurrent transition.
        updated=dict(state,phase="preparing",sealedpackage=fingerprint,unconfirmed=str(count),
                     error="",ended="",retryafter="",retries="0")
        control.set_container_metadata(updated,lease=lease,etag=props.etag,match_condition=MatchConditions.IfNotModified)
    return dict(job=key,unconfirmed=count)
