"""Owner-controlled continuations for sealed results and acknowledged status checks."""
import json
from urllib.parse import quote
from uuid import UUID

from azure.core import MatchConditions
import job_control
from library_job import LibraryJob, claim_key
from pipeline_buffer import digest, MAX_PACKAGES
from pipeline_store import read, record
from pipeline_worker import bound
from document_import import ImportFailure


def eligible(state):
    if state.get("copyflow"):
        return False  # Never close unconfirmed files as failures.
    return after_review(state) or (state.get("kind")=="library" and state.get("sync")=="current"
            and state.get("phase")=="failed" and state.get("error")=="IncompletePackage"
            and state.get("stage")=="sync" and state.get("versionmode")=="current" and state.get("ended")
            and not state.get("cleaned") and not state.get("sealedpackage"))


def stopped_poll(state):
    stages=(state.get("pipelinestages") or "").split(",")
    return (state.get("kind")=="library" and state.get("sync")=="current"
            and state.get("phase")=="indeterminate" and state.get("error")=="ChildImportUncertain"
            and state.get("stage")=="sync" and state.get("versionmode")=="current"
            and state.get("ended") and not state.get("cleaned")
            and state.get("parserrestore")!="pending" and stages.count("uncertain")==1
            and set(stages)<={"uncertain","readback","prepared","done","fallback"})


def after_review(state):
    return bool(stopped_poll(state) and state.get("statusseal"))


def status_eligible(state):
    return bool(stopped_poll(state) and not state.get("statusseal"))


def pollable(data,*,withhold=False):
    """Only GET status for a unique confirmed submission before any publication."""
    local=data["local"]
    work=local["package"]
    service=work["import"]
    return (data["step"]=="uncertain" and data.get("submittedAt",0)>0 and data.get("polls",0)>0
            and not data.get("terminalObservedAt") and (withhold or not data.get("statusReview"))
            and (data.get("pollFault")=="HTTP500")==withhold
            and not work.get("historyStaging") and not work.get("sampleFailure")
            and service.get("phase")=="submitted" and service.get("trustImport") is True
            and not service.get("partial") and not service.get("cleaned") and not service.get("error")
            and not data.get("serviceClock",{}).get("JobEnd")
            and all(result["import"].get("phase")=="preparing" and not result.get("previous")
                    and not result.get("outcome") and not result.get("publishing")
                    and not result.get("reason") and "written" not in result
                    for result in local["outcomes"].values()))


def withhold_failed_status(job,progress,states):
    """Keep acknowledged but unverifiable imports private and charged to the ceiling."""
    cursor=progress["sync"]
    if job.state.get("copyflow") or job.state.get("sync")!="current" or cursor.get("mode")!="current":
        return
    failed=[d for d in states if d["step"]=="uncertain" and d.get("pollFault")=="HTTP500"]
    if not failed:
        return
    held=cursor.setdefault("withheldImports",{})
    rows={r["id"]:r for r in progress["batch"]["documents"]}
    acknowledged=set(held)
    if len(rows)!=len(progress["batch"]["documents"]):
        raise ImportFailure("PackageIdentityMismatch")
    for data in states:
        service=data["local"]["package"].get("import",{})
        if service.get("importid"):
            identity=str(UUID(service["importid"]))
            if identity in acknowledged:
                raise ImportFailure("PackageIdentityMismatch")
            acknowledged.add(identity)
    for data in failed:
        local=data["local"]
        service=local["package"]["import"]
        if (not pollable(data,withhold=True) or not bound(job,data,data["key"])
                or any(r!=rows.get(r["id"]) or r["id"] in progress["outcomes"]
                       for r in local["batch"]["documents"])):
            continue
        check_dispatch(job,data,set(),status_only=True)
        seal=digest(data)
        if job.state.get("withheldseal","").startswith(data["key"]+"/") and (
                job.state["withheldseal"]!=data["key"]+"/"+seal):
            raise ImportFailure("IncompletePackage")
        # Only the parent copy changes. Never edit or enqueue the package
        # record, publish a member or use an unconfirmed file as a baseline.
        held[str(UUID(service["importid"]))]=dict(key=data["key"],seal=seal,count=len(local["package"]["ids"]))
        data["step"]="withheld"


def resume_poll(job,blob,data):
    """The owner approved one exact record. Keep the ID, cursor and poll evidence."""
    from pipeline_store import locked
    import time
    seal=job.state.get("statusseal")
    if not seal or data["step"]!="uncertain" or not seal.startswith(data["key"]+"/"):
        return data
    if data.get("statusReview"):
        return data
    if (seal!=data["key"]+"/"+digest(data) or not pollable(data) or not bound(job,data,data["key"])):
        raise ImportFailure("IncompletePackage")
    with locked(blob) as lease:
        if not lease:
            return None
        _,persist=lease
        if read(blob)!=data:
            raise ImportFailure("IncompletePackage")
        job.guard()
        data["statusReview"]=dict(seal=digest(data),attempts=data.get("attempts",0),
                                  polls=data["polls"],error=data.get("error",""))
        data.update(step="status",attempts=0,error="",due=time.time())
        persist(data)
    return data


def missing_staging(data):
    """Only for a closed current import interrupted during the first staging read."""
    local=data["local"]
    work=local["package"]
    service=work["import"]
    clock=data.get("serviceClock",{})
    if (data["step"]!="uncertain" or data.get("error")!="HTTP404" or data.get("attempts")!=1
            or not data.get("verifyadmitted") or not data.get("polls") or not data.get("submittedAt")
            or not data.get("terminalObservedAt") or data["terminalObservedAt"]<data["submittedAt"]
            or not clock.get("JobEnd") or clock.get("ambiguous") or data.get("pollFault")
            or data.get("statusReview") or data.get("readbackReview")
            or work.get("historyStaging") or work.get("sampleFailure")
            or service.get("phase")!="imported" or service.get("sync")!="current"
            or service.get("versionmode")!="current" or service.get("trustImport") is not True
            or service.get("error") or service.get("partial") or service.get("cleaned")):
        raise ImportFailure("IncompletePackage")
    missing=[]
    verified=set()
    for key in work["ids"]:
        result=local["outcomes"][key]
        child=result["import"]
        if (result.get("outcome") or result.get("reason") or result.get("previous")
                or result.get("publishing") or result.get("moveobserved") or "written" in result
                or child.get("trustImport") is not True or child.get("cleaned") or child.get("error")):
            raise ImportFailure("IncompletePackage")
        if (child.get("phase")=="verified" and child.get("assurance")=="metadata"
                and child.get("destinationetag") and child.get("stagedid") and child["stagedid"] not in verified):
            verified.add(child["stagedid"])
        elif child.get("phase")=="preparing" and not child.get("stagedid") and not child.get("destinationetag"):
            missing.append(key)
        else:
            raise ImportFailure("IncompletePackage")
    if not missing or not verified:
        raise ImportFailure("IncompletePackage")
    return missing


def resume_staging(job,blob,data):
    """Preserve the exact evidence and only release previously verified siblings."""
    from pipeline_store import locked
    import time
    seal=job.state.get("readbackseal","")
    if data["step"]!="uncertain" or not seal.startswith(data["key"]+"/"):
        return data
    if seal!=data["key"]+"/"+digest(data) or not bound(job,data,data["key"]):
        raise ImportFailure("IncompletePackage")
    check_dispatch(job,dict(data,step="readback"),set(),status_only=True)
    missing=missing_staging(data)
    with locked(blob) as lease:
        if not lease:
            return None
        _,persist=lease
        if read(blob)!=data:
            raise ImportFailure("IncompletePackage")
        job.guard()
        job.report("sync/unconfirmed/"+seal+".json",data)
        data["readbackReview"]=dict(seal=digest(data),count=len(missing),error="HTTP404")
        for key in missing:
            result=data["local"]["outcomes"][key]
            result["import"].update(phase="failed",error="StagingUnconfirmed")
            result.update(outcome="failed",reason="StagingUnconfirmed")
        data.update(step="readback",attempts=0,error="",due=time.time())
        persist(data)
    return data


def missing_results(job,data):
    local=data["local"]
    work=local["package"]
    state=work["import"]
    if (data["step"]!="done" or not work.get("deferred") or work.get("historyStaging")
            or state.get("job")!=data["key"] or state.get("parent")!=job.job
            or state.get("phase")!="verified" or state.get("cleaned")!="yes"
            or state.get("trustImport") is not True or state.get("partial") or not state.get("importid")
            or state.get("versionmode")!="current" or not bound(job,data,data["key"])):
        raise ImportFailure("IncompletePackage")
    missing=[]
    for key in work["ids"]:
        result=local["outcomes"][key]
        child=result["import"]
        if (result.get("previous") or child.get("trustImport") is not True
                or child["phase"] not in ("verified","mismatch","failed")):
            raise ImportFailure("IncompletePackage")
        if not result.get("outcome"):
            if "written" in result or result.get("reason"):
                raise ImportFailure("IncompletePackage")
            missing.append(key)
        elif result["outcome"] not in ("failed","created","conflicted"):
            raise ImportFailure("IncompletePackage")
    return missing


def check_context(job,data,*,strict):
    service=data["local"]["package"].get("import",{})
    if (service.get("job")!=data["key"] or service.get("parent")!=job.job
            or any(service.get(k)!=job.state[k] for k in ("site","sourcedrive","destdrive","versionmode"))):
        raise ImportFailure("IncompletePackage")
    if strict and any(service.get(k)!=job.state.get(k) for k in
                           ("submitter","sourcesite","destsite","sourcetenant","desttenant")):
        raise ImportFailure("IncompletePackage")


def check_index(job,data):
    """Only isolate a single new, never published index with no service acknowledgement."""
    local=data["local"]
    work=local["package"]
    rows=local["batch"]["documents"]
    service=work["import"]
    check_context(job,data,strict=True)
    if (job.state.get("sync")!="current" or local["sync"]["mode"]!="current" or not local.get("inline")
            or data["step"]!="uncertain" or data.get("error")!="StageError" or data.get("attempts")!=4
            or not data.get("verifyadmitted") or not data.get("admitted") or not data.get("uploadStartedAt")
            or any(k in data for k in ("submittedAt","polls","pollFault","serviceClock","terminalObservedAt",
                                       "statusReview","readbackReview","sectionLock","protectNumbers"))
            or set(work)-{"ids","child","import","firstNumber","singleRevisionBlobs"}
            or len(rows)!=1 or not rows[0]["path"].casefold().endswith(".onetoc2")
            or len(rows[0]["versions"])!=1 or rows[0].get("omission") or "priorpage" in rows[0]
            or work["ids"]!=[rows[0]["id"]] or not bound(job,data,data["key"])):
        raise ImportFailure("IncompletePackage")
    result=local["outcomes"][rows[0]["id"]]
    child=result["import"]
    if (set(result)!={"child","import"} or child.get("phase")!="preparing"
            or child.get("kind")!="library-document" or child.get("trustImport") is not True
            or child.get("sync")!="current" or child.get("versionmode")!="current"
            or child.get("encodedfile")!="yes" or child.get("file")!=quote(rows[0]["path"].split("/")[-1],safe="")
            or any(child.get(k)!=job.state.get(k) for k in ("sourceclient","destclient","upn"))
            or any(k in child for k in ("importid","cursor","lastevent","error","partial","cleaned",
                                        "stagedid","destinationetag","assurance"))
            or service!=dict(child,job=data["key"],phase="dispatching")):
        raise ImportFailure("IncompletePackage")


def withhold_index(job,progress,data):
    """Apply the exact owner's seal to the parent's copy only. No status request or resubmission."""
    seal=job.state.get("dispatchseal","")
    if not seal.startswith(data["key"]+"/"):
        return
    check_index(job,data)
    cursor=progress["sync"]
    row=data["local"]["batch"]["documents"][0]
    fingerprint=digest(data)
    if (seal!=data["key"]+"/"+fingerprint or cursor["mode"]!="current" or not progress.get("inline")
            or [r for r in progress["batch"]["documents"] if r["id"]==row["id"]]!=[row]
            or row["id"] in progress["outcomes"] or cursor.get("withheldDispatches")
            or any(v.get("key")==data["key"] for v in cursor.get("withheldImports",{}).values())
            or [g["child"] for g in progress["pipeline"] if row["id"] in g["ids"]]!=[data["key"]]):
        raise ImportFailure("IncompletePackage")
    cursor["withheldDispatches"]={data["key"]:dict(seal=fingerprint,count=1)}
    data.update(step="withheld",dispatchUnconfirmed=True)


def locked_peer(job,data):
    """A refused, verified section move stays on its existing bounded wait."""
    from section_lock import eligible
    local=data["local"]
    lock=data.get("sectionLock",{})
    if (data["step"]!="readback" or lock.get("count") not in (1,2)
            or data.get("sectionRefusal")!="resourceLocked" or not data.get("submittedAt")
            or not data.get("polls") or data.get("pollFault") or not eligible(job,data,local)):
        return False
    row=local["batch"]["documents"][0]
    child=local["outcomes"][row["id"]]["import"]
    proof=lock.get("proof",{})
    return (child.get("assurance")=="metadata" and proof.get("item")==child["stagedid"]
            and proof.get("etag")==child["destinationetag"] and proof.get("size")==row["versions"][0]["bytes"]
            and all(proof.get(k) for k in ("ctag","guid","folder","parent")))


def check_dispatch(job,data,acknowledged,*,status_only=False,allow_locked=False):
    """Keep accepted imports on the status or verification path across a restart."""
    stage=data["step"]
    service=data["local"]["package"].get("import",{})
    if stage=="download" and not service and not data.get("submittedAt"):
        return
    phase=service.get("phase")
    check_context(job,data,strict=status_only or allow_locked)
    if phase=="preparing" and stage in ("download","package","ready","prepared","import","fallback"):
        if service.get("importid") or data.get("submittedAt"):
            raise ImportFailure("IncompletePackage")
        return
    # A worker can persist the service response before changing its queue stage.
    allowed={"import":("submitted",),"status":("submitted","imported","failed"),
             "readback":("imported",),"verify":("imported","verified"),"done":("verified","failed")}
    if status_only:
        allowed={"uncertain":("submitted",),"readback":("imported",)}
    elif allow_locked and phase=="verified" and locked_peer(job,data):
        allowed["readback"]=("verified",)
    if phase not in allowed.get(stage,()):
        raise ImportFailure("IncompletePackage")
    try:
        identity=UUID(str(service.get("importid")))
    except ValueError:
        raise ImportFailure("IncompletePackage") from None
    if not identity.int or identity in acknowledged:
        raise ImportFailure("IncompletePackage")
    acknowledged.add(identity)


def inspect(job,*,status_only=False,withhold=False):
    """Check the existing claim and exact membership. Never dispatch or write a package."""
    owner=json.loads(job.blobs.get_blob_client("jobs",claim_key(job.state)).download_blob().readall())
    if owner.get("job")!=job.job:
        raise PermissionError
    progress=job.progress()
    groups=progress.get("pipeline",[])
    if (not progress.get("inline") or progress.get("package") or progress["sync"]["mode"]!="current"
            or not 1<=len(groups)<=MAX_PACKAGES):
        raise ImportFailure("IncompletePackage")
    documents=progress["batch"]["documents"]
    rows={r["id"]:r for r in documents}
    if len(rows)!=len(documents):
        raise ImportFailure("IncompletePackage")
    seen=set(progress["outcomes"])
    acknowledged={UUID(k) for k in progress["sync"].get("withheldImports",{})}
    seal=None
    for group in groups:
        data=read(record(job.blobs,job.job,group["child"]))
        local=data["local"]
        ids=group["ids"]
        if (not bound(job,data,group["child"]) or seen.intersection(ids) or "upgrades" in group
                or local["batch"]["documents"]!=[rows[key] for key in ids]):
            raise ImportFailure("IncompletePackage")
        if status_only and data["step"] not in ("uncertain","prepared","readback","done","fallback"):
            raise ImportFailure("IncompletePackage")
        if (status_only and withhold and data["step"]=="uncertain"
                and local["package"]["import"].get("phase")=="dispatching"):
            if (seal or job.state.get("dispatchseal") or progress["sync"].get("withheldDispatches")
                    or any(v.get("key")==data["key"] for v in progress["sync"].get("withheldImports",{}).values())):
                raise ImportFailure("IncompletePackage")
            check_index(job,data)
            seal=("dispatch/"+data["key"]+"/"+digest(data),1)
            seen.update(ids)
            continue
        staging=(status_only and withhold and data["step"]=="uncertain" and data.get("error")=="HTTP404")
        check_dispatch(job,dict(data,step="readback") if staging else data,acknowledged,
                       status_only=status_only and data["step"]=="uncertain",
                       allow_locked=status_only and withhold and data["step"]=="readback")
        seen.update(ids)
        if staging:
            if seal or job.state.get("readbackseal"):
                raise ImportFailure("IncompletePackage")
            seal=("readback/"+data["key"]+"/"+digest(data),len(missing_staging(data)))
        elif status_only and data["step"]=="uncertain":
            if (seal or not pollable(data,withhold=withhold) or (withhold and
                    job.state.get("statusseal")!=data["key"]+"/"+data.get("statusReview",{}).get("seal",""))):
                raise ImportFailure("IncompletePackage")
            seal=(data["key"]+"/"+digest(data),len(local["package"]["ids"]))
        if data["step"]=="done" and any(not local["outcomes"][k].get("outcome") for k in local["package"]["ids"]):
            if seal or status_only:
                raise ImportFailure("IncompletePackage")
            seal=(digest(data),len(missing_results(job,data)))
    if not seal or not seal[1]:
        raise ImportFailure("IncompletePackage")
    return seal


def close_unconfirmed(job,data):
    """Only the coordinator's in-memory copy changes. Retain the original sealed record."""
    if not job.state.get("sealedpackage") or digest(data)!=job.state["sealedpackage"]:
        raise ImportFailure("IncompletePackage")
    for key in missing_results(job,data):
        data["local"]["outcomes"][key].update(outcome="failed",reason="UnconfirmedPublication")


def continue_remaining(blobs,credential,account,payload):
    from job_worker import control_properties
    import selection_scope
    if (not isinstance(payload,dict) or set(payload) not in ({"job"},{"job","statusOnly"})
            or ("statusOnly" in payload and payload["statusOnly"] is not True)
            or not isinstance(payload["job"],str)):
        raise PermissionError
    key=str(UUID(payload["job"]))
    control=blobs.get_container_client("spmove-job-"+key)
    props=control_properties(blobs,control)
    state=job_control.control_state(props.metadata)
    if state.get("job")!=key or state.get("submitter")!=account["id"]:
        raise PermissionError
    status_only=status_eligible(state)
    if bool(status_only)!=payload.get("statusOnly",False) or not (eligible(state) or status_only):
        raise ImportFailure("IncompletePackage")
    decision=job_control.load(blobs,state)
    if decision["stop"] or decision["archived"] or decision["status"] not in ("open","review"):
        raise ImportFailure("IncompletePackage")
    with control.acquire_lease(lease_duration=60) as lease:
        job=LibraryJob(state,blobs,credential)
        if selection_scope.paused(blobs,state):
            raise ImportFailure("SelectionUnavailable")
        selection_scope.load(job, verify=True)
        withhold=after_review(state)
        fingerprint,count=inspect(job,status_only=status_only or withhold,withhold=withhold)
        # A stale request or expired lease cannot overwrite a concurrent transition.
        updated=dict(state,phase="preparing",error="",ended="",retryafter="",retries="0")
        if status_only or withhold:
            if withhold and fingerprint.startswith("dispatch/"):
                updated["dispatchseal"]=fingerprint.removeprefix("dispatch/")
            elif withhold and fingerprint.startswith("readback/"):
                updated["readbackseal"]=fingerprint.removeprefix("readback/")
                updated["unconfirmed"]=str(int(state.get("unconfirmed") or 0)+count)
            elif withhold:
                updated["withheldseal"]=fingerprint
            else:
                updated["statusseal"]=fingerprint
            updated.pop("parsercontinuation",None)
        else:
            updated.update(sealedpackage=fingerprint,unconfirmed=str(count))
        job_control.resume(blobs,state)
        control.set_container_metadata(job_control.control_record(updated),lease=lease,etag=props.etag,
                                       match_condition=MatchConditions.IfNotModified)
    if status_only:
        return dict(job=key,statusOnly=True)
    return dict(job=key,unconfirmed=count)
