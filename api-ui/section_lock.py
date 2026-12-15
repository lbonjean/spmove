"""Observe new OneNote sections and defer publication without blocking a worker."""
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from math import ceil
from uuid import UUID, uuid5

from azure.core.exceptions import AzureError, ResourceModifiedError

from copy_pressure import LocalBackoff
from graph_refusal import category
from source_inventory import GRAPH, segment
from trial_import import TrialError


class LockedMove(Exception):
    """Return control to the queue without a terminal result or another import."""


SECTION_FIELDS=",parentReference,remoteItem,folder,package,deleted&$expand=versions"


def bound_section(item,drive,folder):
    parent=item.get("parentReference")
    return (isinstance(parent,dict) and parent.get("driveId")==drive and parent.get("id")==folder
            and isinstance(item.get("file"),dict)
            and all(item.get(k) is None for k in ("remoteItem","folder","package","deleted")))


def initial_revision_sizes(item):
    """Keep only numeric evidence of revisions visible on a rejected section."""
    versions=item.get("versions")
    if (not isinstance(versions,list) or not 1<=len(versions)<=16
            or any(not isinstance(k,str) or "nextlink" in k.lower() for k in item)
            or type(item.get("versions@odata.count",len(versions))) is not int
            or item.get("versions@odata.count",len(versions))!=len(versions)):
        return {}
    sizes={}
    for version in versions:
        if not isinstance(version,dict):
            return {}
        label=version.get("id")
        size=version.get("size")
        if (not isinstance(label,str) or not label or label in sizes
                or type(size) is not int or not 0<=size<2**63):
            return {}
        sizes[label]=size
    result=dict(sectionversions=str(len(sizes)))
    if "1.0" in sizes:
        result["sectioninitialbytes"]=str(sizes["1.0"])
    return result


def initial_delay(job,data,local,now):
    """Let a newly imported section settle before its first publication check."""
    work=local["package"]
    rows=local["batch"]["documents"]
    state=work["import"]
    clock=data.get("serviceClock",{})
    observed=data.get("terminalObservedAt")
    if (len(rows)!=1 or not rows[0]["path"].casefold().endswith(".one")
            or job.state.get("sync")!="current" or job.state.get("versionmode")!="current"
            or not local.get("inline") or work.get("deferred") or work.get("historyStaging")
            or state.get("phase")!="imported" or state.get("trustImport") is not True
            or state.get("versionmode")!="current" or not state.get("importid")
            or state.get("partial") or state.get("error") or not clock.get("JobEnd") or clock.get("ambiguous")
            or not observed or not 0<data.get("submittedAt",0)<=observed<=now or data.get("sectionLock")):
        return 0
    row=rows[0]
    outcome=local["outcomes"][row["id"]]
    child=outcome["import"]
    if (work["ids"]!=[row["id"]] or len(row["versions"])!=1 or row.get("omission")
            or child.get("phase")!="preparing" or child.get("trustImport") is not True
            or outcome.get("outcome") or outcome.get("previous") or outcome.get("publishing")
            or outcome.get("moveobserved") or outcome.get("retrying")):
        return 0
    # Use the same elapsed window as the observed two lock waits, without
    # sending two early PATCHes or holding a verification lane. Never rebase.
    until=observed+330
    if until>now:
        data["sectionReadyAt"]=until
        return until-now
    return 0


def observe_section(package,data,now):
    """Take one optional size sample on the delivery that first saw JobEnd."""
    from pipeline_store import deadline
    job=package.job_owner
    pressure=getattr(job.guard,"pressure",None)
    report=data["serviceReport"]
    row=package.progress["batch"]["documents"][0]
    if (pressure is None or pressure.low or pressure.status or job.state.get("limited")
            or any(data.get(k) for k in ("attempts","error","limited","pollFault","pressurestage"))
            or report.get("event")!="JobEnd" or report.get("stamp")!=data["serviceClock"]["JobEnd"]
            or report.get("retries") or report.get("sqlWaitMs") or "firstSectionBytes" in report
            or report.get("sectionFiles")!=1 or report.get("sectionBytes")!=row["versions"][0]["bytes"]
            or len(package.members)!=1):
        return
    child=package.members[0]
    leaf=row["path"].split("/")[-1]
    try:
        # The status worker already checked the assignment and persisted
        # the terminal phase. An interrupted observation is never replayed.
        job.guard()
        if deadline(job,"publication-pressure")>now():
            return
        intent=child.saved("intent.json")
        target=intent["target"]
        drive=job.state["destdrive"]
        folder=intent["folderId"]
        guid=uuid5(UUID(child.job),leaf)
        if (not drive or not folder or not job.state.get("destsite") or intent["siteId"]!=job.state["destsite"]
                or intent["driveId"]!=drive or child.state["file"]!=leaf or intent["name"]!=leaf
                or target["name"]!=leaf or UUID(target["fileId"])!=guid or target["siteUrl"]!=child.site):
            return
        # Match the later staging projection. A difference between two Graph
        # response shapes must not affect capacity for unrelated imports.
        url=(GRAPH+"/drives/"+segment(drive)+"/items/"+segment(folder)+":/"+segment(leaf)
             +"?$select=id,eTag,cTag,size,sharepointIds,file"+SECTION_FIELDS)
        job.guard()
        item=child.request("observe-section-size",url)
        size=item["size"]
        elapsed=now()-data["terminalObservedAt"]
        if (bound_section(item,drive,folder) and UUID(item["sharepointIds"]["listItemUniqueId"])==guid
                and isinstance(item["eTag"],str) and item["eTag"].strip()
                and type(size) is int and 0<=size<2**63 and 0<=elapsed<330):
            report.update(firstSectionBytes=size,firstSectionSeconds=int(elapsed))
            if initial_revision_sizes(item)==dict(sectionversions="1",sectioninitialbytes=str(size)):
                report["firstSectionV1Bytes"]=size
    except (ResourceModifiedError,LocalBackoff):
        raise
    except TrialError as error:
        # Preserve ordinary backoff on a real refusal. A redelivery will
        # already see the saved terminal phase and skip this observation.
        if error.code in ("HTTP429","HTTP503"):
            raise
    except (AzureError,HTTPException,OSError,ValueError,TypeError,AttributeError,KeyError):
        # The later mandatory staging check is independent.
        return


def changed_after_import(data,outcomes,now):
    """Only identify an isolated failure after a confirmed import. Never authorize publication."""
    local=data["local"]
    work=local.get("package",{})
    rows=local.get("batch",{}).get("documents",[])
    service=data.get("serviceReport",{})
    clock=data.get("serviceClock",{})
    observed=data.get("terminalObservedAt")
    if (len(outcomes)!=1 or len(rows)!=1 or data.get("step")!="done"
            or not local.get("inline") or local.get("sync",{}).get("mode")!="current"
            or not data.get("key") or data["key"]!=work.get("child")
            or any(work.get(k) for k in ("deferred","historyStaging","sampleFailure"))
            or any(data.get(k) for k in ("attempts","error","limited","pressurestage","pressurecounts",
                                         "pollFault","sectionLock","sectionRefusal"))
            or type(observed) not in (int,float) or type(data.get("submittedAt")) not in (int,float)
            or not 0<data["submittedAt"]<=observed or data.get("sectionReadyAt")!=observed+330
            or not observed+330<=now or not clock.get("JobEnd") or clock.get("ambiguous")
            or (clock.get("issue") and clock.get("notices")!={"warning+none":1})
            or service.get("event")!="JobEnd" or service.get("stamp")!=clock["JobEnd"]
            or type(service.get("sectionErrors")) is not int or service["sectionErrors"]!=0
            or type(service.get("sectionWarnings")) is not int
            or service["sectionWarnings"]!=int(bool(clock.get("issue")))
            or service.get("retries") or service.get("sqlWaitMs")
            or type(service.get("sectionFiles")) is not int or service["sectionFiles"]!=1
            or type(service.get("firstSectionSeconds")) is not int or not 0<=service["firstSectionSeconds"]<30):
        return False
    row=rows[0]
    key=row.get("id")
    result=outcomes.get(key,{})
    state=work.get("import",{})
    child=result.get("import",{})
    if (work.get("ids")!=[key] or not key or not row.get("etag") or row.get("omission")
            or not row.get("path","").casefold().endswith(".one") or len(row.get("versions",[]))!=1
            or state.get("job")!=data["key"] or child.get("package")!=data["key"]
            or state.get("phase")!="verified" or not state.get("importid") or state.get("cleaned")!="yes"
            or any(s.get("sourceitem")!=key or s.get("sourceetag")!=row["etag"] or s.get("partial")
                   or s.get("error") or s.get("sync")!="current" or s.get("versionmode")!="current"
                   or s.get("trustImport") is not True for s in (state,child))
            or not result.get("child") or result["child"]!=child.get("job")
            or result.get("outcome")!="failed" or result.get("reason")!="mismatch"
            or any(k in result for k in ("previous","publishing","moveobserved","written","retrying"))
            or child.get("phase")!="mismatch" or child.get("fields")!="bytes" or child.get("differences")!="1"
            or child.get("sectionversions")!="1" or child.get("sectioninitialbytes")!=child.get("stagedbytes")):
        return False
    first=row["versions"][0].get("bytes")
    last=child.get("stagedbytes")
    return (type(first) is int and 0<first<2**63 and isinstance(last,str) and last.isascii()
            and 0<len(last)<=19 and last.isdecimal() and 0<int(last)<2**63 and int(last)!=first
            and all(type(service.get(k)) is int and service[k]==first
                    for k in ("sectionBytes","firstSectionBytes","firstSectionV1Bytes")))


def refusal(response):
    """Keep only the most specific known error code, never the message or identity."""
    known=("locked","resourceLocked","fileLocked","itemLocked","lockMismatch","lockOwnerMismatch",
           "lockNotFoundOrAlreadyExpired","notAllowed","accessDenied","virusDetected","malwareDetected",
           "invalidRequest","generalException","sharingViolation","fileCheckedOut","checkedOut")
    return category(response,known)


def eligible(job,data,local):
    work=local["package"]
    state=work["import"]
    rows=local["batch"]["documents"]
    clock=data.get("serviceClock",{})
    if (len(rows)!=1 or not rows[0]["path"].casefold().endswith(".one")
            or job.state.get("sync")!="current" or job.state.get("versionmode")!="current"
            or not local.get("inline") or work.get("deferred") or work.get("historyStaging")
            or state.get("phase")!="verified" or state.get("cleaned")!="yes"
            or not state.get("importid") or not clock.get("JobEnd") or clock.get("ambiguous")
            or state.get("trustImport") is not True or state.get("versionmode")!="current"
            or state.get("error") or state.get("partial") or not data.get("terminalObservedAt")):
        return False
    row=rows[0]
    outcome=local["outcomes"][row["id"]]
    child=outcome["import"]
    return (work["ids"]==[row["id"]] and len(row["versions"])==1 and not row.get("omission")
            and not outcome.get("outcome") and not outcome.get("previous") and not outcome.get("moveobserved")
            and not outcome.get("retrying") and not outcome.get("rechecked")
            and bool(outcome.get("publishing"))==bool(data.get("sectionLock"))
            and child.get("phase")=="verified" and child.get("trustImport") is True
            and child.get("package")==work["child"] and child.get("sourceitem")==row["id"]
            and child.get("sourceetag")==row["etag"] and bool(child.get("stagedid"))
            and bool(child.get("destinationetag")))


def identity(job,row,child,intent,staged,parent):
    """Bind the wait to the same unmodified staging item and both folders."""
    if (not parent or not intent.get("folderId") or not intent.get("target",{}).get("fileId")
            or intent.get("driveId")!=job.state["destdrive"] or intent.get("name")!=row["path"].split("/")[-1]
            or staged.get("id")!=child.state["stagedid"] or staged.get("eTag")!=child.state["destinationetag"]
            or not staged.get("cTag") or staged.get("size")!=row["versions"][0]["bytes"]
            or (staged.get("sharepointIds") or {}).get("listItemUniqueId")!=intent["target"]["fileId"]):
        return None
    return dict(item=staged["id"],etag=staged["eTag"],ctag=staged["cTag"],size=staged["size"],
                guid=intent["target"]["fileId"],folder=intent["folderId"],parent=parent)


def verify(job,row,child,intent,staged,parent):
    if staged.get("malware") is not None:
        raise TrialError("StagedSectionFlagged")
    facet=staged.get("publication")
    if isinstance(facet,dict) and (facet.get("level")=="checkout" or facet.get("checkedOutBy")):
        raise TrialError("StagedSectionCheckedOut")
    previous=job.section_delivery.get("sectionLock")
    if previous:
        proof=identity(job,row,child,intent,staged,parent)
        if not proof or proof!=previous["proof"]:
            raise TrialError("VerifiedStagingChanged")


def postpone(job,row,child,intent,staged,parent,error,now):
    data=job.section_delivery
    code=getattr(error,"lock_code","unknown")
    data["sectionRefusal"]=code
    if code in ("virusDetected","malwareDetected","fileCheckedOut","checkedOut","lockOwnerMismatch"):
        return
    count=data.get("sectionLock",{}).get("count",0)
    if count>=2:
        return
    proof=identity(job,row,child,intent,staged,parent)
    if not proof:
        return
    delay=(90,240)[count]
    hint=str(error.retry_after or "").strip()
    if hint:
        try:
            if hint.isdecimal():
                delay=max(delay,int(hint))
            else:
                date=parsedate_to_datetime(hint)
                if not date.tzinfo:
                    return
                delay=max(delay,ceil(date.timestamp()-now))
        except (ValueError,TypeError,OverflowError,OSError):
            return
    if delay>900:
        return
    data["sectionLock"]=dict(proof=proof,count=count+1,until=now+delay)
    raise LockedMove from None
