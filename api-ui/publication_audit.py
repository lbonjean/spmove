"""Read-only comparison of current files after an acknowledged staging rename."""
from datetime import datetime, timedelta
from time import monotonic
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid5

from azure.core.exceptions import AzureError
from source_inventory import SourceGraph,inventory,utc_instant
from staging_names import alias,eligible
from trial_import import Trial,TrialError
from version_comparison import compare_selected


def observe(job,row,result):
    state=result["import"]
    leaf=row["path"].split("/")[-1]
    ident=str(uuid5(UUID(job.job),row["workid"]))
    if (result.get("child")!=ident or state.get("job")!=ident or state.get("parent")!=job.job
            or state.get("sourceitem")!=row["id"] or state.get("sourceetag")!=row["etag"]
            or not eligible(leaf) or state.get("assurance")=="metadata"
            or any(state.get(k)!=job.state[k] for k in ("destdrive","destsite","sourcedrive","sourcesite"))):
        return "identity"
    child=Trial(state,job.blobs,job.credential)
    intent=child.saved("intent.json")
    guid=str(uuid5(UUID(ident),leaf))
    if intent["name"]!=alias(ident,leaf) or intent["target"]["fileId"]!=guid:
        return "ordinary"
    before=job.optional_item(row["path"])
    if (not before or before.get("id")!=state["contentproof"]["id"]
            or before.get("sharepointIds",{}).get("listItemUniqueId")!=guid
            or not before.get("eTag") or before.get("size")!=row["versions"][0]["bytes"]
            or before["size"]>4*1024*1024 or "file" not in before or before.get("remoteItem")):
        return "identity"
    graph=SourceGraph.__new__(SourceGraph)
    graph.side="destination"
    graph.http=job.http
    graph.pressure=getattr(job.guard,"pressure",None)
    graph.token=job.credential.get_token("https://graph.microsoft.com/.default").token
    observed=inventory(graph,state["destsite"],state["destdrive"],before["id"])["revisions"]
    after=job.optional_item(row["path"])
    if not after or (after["id"],after.get("eTag"))!=(before["id"],before["eTag"]):
        return "changed"
    inventory_record=child.saved("inventory.json")
    source=inventory_record["revisions"]
    if (inventory_record.get("itemId")!=row["id"] or inventory_record.get("siteId")!=state["sourcesite"]
            or inventory_record.get("driveId")!=state["sourcedrive"] or len(source)!=1
            or source[0]["sha256"]!=state["contentproof"]["revision"].get("sha256")
            or intent.get("driveId")!=state["destdrive"] or intent.get("siteId")!=state["destsite"]):
        return "identity"
    resolved=child.saved("resolutions.json")
    diff=compare_selected(source,observed,resolved,"current")["differences"]
    fields=sorted({d["field"] for d in diff})
    same=all(v["sha256"]==source[0]["sha256"] and v["bytes"]==source[0]["bytes"] for v in observed)
    # A stable content tag alone cannot rule out an edit to other fields.
    # Retain exact live ETag and check the revision time against the interval
    # between the staged comparison and closure of the original package.
    from pipeline_store import record
    start=job.blobs.get_blob_client("jobs",ident+"/comparison.json").get_blob_properties().creation_time
    end=record(job.blobs,job.job,state["package"]).get_blob_properties().last_modified
    instant=datetime.fromisoformat(utc_instant(observed[0]["utc"]))
    return dict(count=len(observed),fields=fields,same=same,
                etag=before["eTag"],during=start-timedelta(seconds=1)<=instant<=end+timedelta(seconds=1),
                label=observed[0]["label"]==state["contentproof"]["revision"]["label"],
                original=compare_selected(source,observed[-1:],resolved,"current")["verified"],
                current=compare_selected(source,observed[:1],resolved,"current")["verified"],
                unchangedtag=before.get("cTag")==state["contentproof"].get("ctag"))


def audit(job,progress):
    if job.state.get("sync")!="current":
        return
    checks=0
    deadline=monotonic()+6
    for row in progress["batch"]["documents"]:
        result=progress["outcomes"].get(row["id"],{})
        prior=result.get("postaudit")
        if (result.get("reason")!="PublishedVerificationMismatch" or result.get("previous")
                or not result.get("moveobserved") or (prior is not None and (not isinstance(prior,dict) or "etag" in prior))
                or result.get("import",{}).get("phase")!="verified"):
            continue
        try:
            observation=observe(job,row,result)
        except (TrialError,HTTPError) as error:
            if error.code in ("HTTP429","HTTP503",429,503):
                raise
            if isinstance(error,HTTPError):
                error.close()
            observation="unavailable"
        except (AzureError,ValueError,TypeError,KeyError,IndexError,URLError,TimeoutError):
            observation="unknown"
        result["postaudit"]=observation
        checks+=1
        if checks>=4 or monotonic()>=deadline:
            break
    if checks:
        job.checkpoint(progress)


def retry_rename(job,progress,row):
    """Retry only this pass's confirmed, byte-identical rename with timestamp drift."""
    result=progress["outcomes"].get(row["id"],{})
    if (result.get("reason")!="PublishedVerificationMismatch" or result.get("outcome")!="failed"
            or result.get("previous") or not result.get("moveobserved") or not result.get("publishing")
            or job.state.get("sync")!="current" or job.state.get("versionmode")!="current"
            or "pipeline" in progress or "package" in progress or not progress.get("inline")
            or row.get("renameRetry") or row["id"] in progress["batch"].get("removed",[])):
        return False
    if vars(job).get("transfer_limits",{}).get("trustImport"):
        return False  # Never relax previously failed byte-verified repair criteria.
    audit_result=result.get("postaudit")
    state=result.get("import",{})
    proof=state.get("contentproof",{})
    tag=state.get("destinationetag","")
    # Only the single observed transition from the verified staging revision
    # is eligible. Always use the actual observed ETag for the conditional move.
    if (not isinstance(audit_result,dict) or not tag.endswith(',1"') or proof.get("etag")!=tag
            or audit_result.get("etag")!=tag[:-2]+'2"' or audit_result.get("count")!=1
            or audit_result.get("fields")!=["utc"] or state.get("phase")!="verified"
            or not state.get("package") or not proof.get("ctag") or not proof.get("id")
            or not all(audit_result.get(k) is True for k in ("unchangedtag","same","during","label"))
            or len(proof.get("revision",{}).get("sha256",""))!=64
            or any(other.get("renameRetry") and progress["outcomes"].get(other["id"],{}).get("outcome")!="updated"
                   for other in progress["batch"]["documents"])):
        return False
    # Refresh the immutable child and live path evidence before any new work.
    # A subsequent edit is guarded independently by the standard swap protocol.
    try:
        if observe(job,row,result)!=audit_result:
            return False
    except (TrialError,HTTPError) as error:
        if error.code in ("HTTP429","HTTP503",429,503):
            raise
        if isinstance(error,HTTPError):
            error.close()
        return False
    except (AzureError,ValueError,TypeError,KeyError,IndexError,URLError,TimeoutError):
        return False
    job.report("sync/renamed/"+str(UUID(result["child"]))+".json",dict(row=row,result=result))
    row.update(renameRetry=result["child"],serial=True,workid=row["workid"]+"/original-leaf")
    child=str(uuid5(UUID(job.job),row["workid"]))
    progress["outcomes"][row["id"]]=dict(child=child,retrying="failed",priorreason=result["reason"],
        previous=dict(id=proof["id"],etag=audit_result["etag"]))
    job.checkpoint(progress)
    return True


def inspect_metadata(job,progress):
    """Diagnose at most two past metadata failures. Never change their outcomes."""
    from import_metadata import matches
    inspected=0
    identity_fields=("identity","path-missing","path-item","path-guid")
    observations=None
    for result in progress["outcomes"].values():
        state=result.get("import",{})
        identity=state.get("fields") in identity_fields
        by_id=identity and result.get("metadataAudit")=="path-missing" and not result.get("pathAudit")
        if (result.get("outcome")!="failed" or result.get("reason")!="PublishedVerificationMismatch"
                or not result.get("moveobserved") or result.get("previous")
                or (not by_id and result.get("metadataAudit") not in (None,"invalid-metadata"))
                or state.get("trustImport") is not True or not state.get("stagedid")
                or (state.get("fields") not in (None,"invalid-metadata") and not identity)
                or state.get("phase")!="verified" or state.get("parent")!=job.job
                or state.get("job")!=result.get("child") or state.get("destdrive")!=job.state.get("destdrive")):
            continue
        if identity and not by_id:
            if observations is None:
                observations=sum(1 for entry in progress["outcomes"].values()
                                 if entry.get("import",{}).get("fields") in identity_fields and entry.get("metadataAudit"))
            if observations>=2:
                continue
            observations+=1
        row=next((r for r in progress["batch"]["documents"] if r["id"]==state.get("sourceitem")),None)
        if not row or str(uuid5(UUID(job.job),row["workid"]))!=result["child"]:
            continue
        if by_id and "~" not in row["path"].rsplit("/",1)[-1]:
            continue
        try:
            child=Trial(state,job.blobs,job.credential)
            child.guard=job.guard
            guid=child.saved("intent.json")["target"]["fileId"]
            if by_id:
                from path_identity import anchored_item
                directory,_,name=row["path"].rpartition("/")
                folder=progress.get("folders",{}).get(directory,{}).get("id")
                if guid!=str(uuid5(UUID(result["child"]),name)):
                    detail="different"
                else:
                    _,detail=anchored_item(job,row["path"],state["stagedid"],folder,guid)
            elif not (item:=job.optional_item(row["path"])):
                detail="path-missing"
            elif item.get("id")!=state["stagedid"]:
                detail="path-item"
            elif (item.get("sharepointIds") or {}).get("listItemUniqueId")!=guid:
                detail="path-guid"
            elif matches(child,item,state["destdrive"]):
                detail=vars(child).get("metadata_fallback","matches-later")
            else:
                detail=child.metadata_fields
        except (TrialError,HTTPError) as error:
            if error.code in ("HTTP429","HTTP503",429,503):
                raise
            if isinstance(error,HTTPError):
                error.close()
            detail="unavailable"
        except (AzureError,ValueError,TypeError,KeyError,IndexError,URLError,TimeoutError):
            detail="unknown"
        result["pathAudit" if by_id else "metadataAudit"]=detail
        inspected+=1
        if inspected==2:
            break
    if inspected:
        job.checkpoint(progress)
