"""Bounded preflight of unassigned files after source revision changes."""
from http.client import HTTPException
import re
from time import monotonic
from urllib.error import HTTPError

from source_inventory import GRAPH, segment, validate_drive


LENGTH_EXTENSIONS=frozenset(("docx","dotx","xlsx","xlsm","msg"))


def record_drift(cursor, documents, deferred):
    """Use only the download result already in hand. Never reopen the failed file."""
    if cursor.get("mode") != "current" or not deferred:
        return
    for row in documents:
        if deferred.get(row["id"]) not in ("RevisionChanged", "IncompleteRevision"):
            continue
        extension = row["path"].casefold().rpartition(".")[-1]
        if extension in LENGTH_EXTENSIONS and len(row["versions"]) == 1:
            cursor.setdefault("sizechecks", {})[extension] = "changed"


def matches_path(item,row,drive):
    parent=item.get("parentReference") or {}
    return (item.get("id")==row["id"] and item.get("name")==row["path"].rsplit("/",1)[-1]
            and parent.get("driveId")==drive and parent.get("id")==row["deltaparent"]
            and isinstance(item.get("file"),dict)
            and not any(field in item for field in ("remoteItem","folder","package","deleted"))
            and type(item.get("size")) is int and item["size"]>=0 and bool(item.get("eTag")))


def transfer_length(reader,drive,key):
    """Read at most the first byte. A range response must identify the complete length."""
    url=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(key)+"/content"
    with reader.open(url,length_probe=True) as response:
        if response.headers.get("Content-Encoding","identity").lower()!="identity":
            return
        if response.status==206:
            match=re.fullmatch(r"bytes 0-0/([1-9][0-9]{0,14})",response.headers.get("Content-Range",""))
            if match and len(response.read(1))==1:
                return int(match.group(1))
        elif response.status==200 and "Content-Range" not in response.headers:
            length=response.headers.get("Content-Length","")
            if re.fullmatch(r"[1-9][0-9]{0,14}",length) and len(response.read(1))==1:
                return int(length)


def check_transfer(reader,drive,row,url):
    """A size discrepancy before assignment needs an independent path observation."""
    try:
        # If the first response itself reached the quota guard, retain only
        # the length. The next coordinator still needs a fresh path read.
        size=row.get("pendingLength") or transfer_length(reader,drive,row["id"])
        if not size:
            return "unknown"
        if size==row["versions"][0]["bytes"]:
            return "same"
        if getattr(getattr(reader,"pressure",None),"low",False):
            row["pendingLength"]=size
            return "deferred"
        current=reader.metadata(url)
    except HTTPError as error:
        if error.code in (429,503):
            raise
        error.close()
        return "unavailable"
    except (HTTPException,ValueError,TypeError,KeyError,AttributeError,OSError):
        return "unavailable"
    if (not matches_path(current,row,drive) or current["eTag"]==row["etag"]
            or current["size"]!=size):
        return "unconfirmed"
    row.update(sizeObservation="refreshed",priorETag=row["etag"],etag=current["eTag"],
               versions=[{"bytes":size}])
    return "refreshed"


def measure_candidate(reader,job,row,url,counts):
    validate_drive(reader,job.state["sourcesite"],job.state["sourcedrive"])
    pending=bool(row.get("pendingLength"))
    result=check_transfer(reader,job.state["sourcedrive"],row,url)
    if result!="deferred":
        row.pop("pendingLength",None)
    if pending:
        counts["deferred"]=max(0,counts.get("deferred",0)-1)
    else:
        counts["checked"]=counts.get("checked",0)+1
    counts[result]=counts.get(result,0)+1
    row.update(sizeChecked=True,lengthObservation=result)
    return result


def carried_pages(progress,rows,affected):
    """Recognize original delta IDs still in the open batch after early reports."""
    batch=progress.get("batch",{})
    page=progress["sync"]["page"]
    first=batch.get("firstPage",page-batch.get("seals",0))
    if not 0<=first<page:
        return {}
    candidates={}
    for row in rows:
        if ("preflightPage" in row or "priorpage" in row
                or row["path"].casefold().rsplit(".",1)[-1] not in affected):
            continue
        prefix,_,key=row.get("workid","").partition("/")
        if (key==row["id"] and re.fullmatch(r"0|[1-9][0-9]{0,9}",prefix)
                and first<=int(prefix)<page):
            candidates[key]=(row,int(prefix))
    if not candidates:
        return {}
    # Exclude stale copies and ambiguous membership even for a valid work ID.
    found={}
    for member in batch.get("documents",[]):
        key=member["id"]
        if key in candidates:
            row,origin=candidates.pop(key)
            if member is row:
                found[key]=origin
        elif key in found:
            del found[key]
    return found


def refresh_candidates(job,progress,rows):
    """Recheck a bounded set of unassigned delta rows with observed size drift."""
    cursor=progress["sync"]
    affected={ext for ext,status in cursor.get("sizechecks",{}).items() if status=="changed"}
    if (not affected or job.state.get("sync")!="current" or cursor.get("mode")!="current"
            or "package" in progress):
        return set()
    active={key for group in progress.get("pipeline",[]) for key in group["ids"]}
    carried=carried_pages(progress,rows,affected)
    drive=job.state["sourcedrive"]
    prior=cursor.get("lengthChecks",{})
    # Only continue the extra reads if they prevented stale assignments in this run.
    # Limit the initial checks even when more files share the same extension.
    proven=prior.get("refreshed",0)>0 and prior.get("checked",0)<64*prior["refreshed"]
    if prior.get("checked",0)>=32 and not proven and not any(r.get("pendingLength") for r in rows):
        return set()
    deadline=monotonic()+3
    checked=0
    probes=0
    waiting=set()
    paused=bool(job.state.get("limited"))
    for row in rows:
        key=row["id"]
        origin=row.get("preflightPage",carried.get(key,cursor["page"]))
        pending=row.get("lengthObservation")=="deferred" and bool(row.get("pendingLength"))
        if (key in active or key in progress["outcomes"] or key in cursor.get("closedIds",{})
                or "priorpage" in row or not row.get("deltaparent")
                or not row.get("etag") or row.get("serial") or row.get("omission")
                or (row.get("lengthObservation") and not pending) or len(row["versions"])!=1
                or row.get("workid")!=str(origin)+"/"+key
                or row["path"].casefold().rsplit(".",1)[-1] not in affected):
            continue
        eligible=(0<row["versions"][0]["bytes"]<=4*1024*1024
                  and row["path"].casefold().rpartition(".")[-1] in LENGTH_EXTENSIONS
                  and vars(job).get("transfer_limits",{}).get("trustImport") is True)
        if row.get("sizeChecked") and not pending and not (proven and eligible and row.get("sizeObservation")=="same"):
            continue
        if (paused or checked>=(16 if proven else 8) or monotonic()>=deadline
                or vars(job).get("download_paused")):
            if (proven and eligible) or pending:
                waiting.add(key)
            continue
        checked+=1
        path="/".join(segment(part) for part in row["path"].split("/"))
        url=GRAPH+"/drives/"+segment(drive)+"/root:/"+path+"?$select=id,name,eTag,file,remoteItem,size,parentReference"
        try:
            reader=job.source()
            if (proven and eligible) or pending:
                # The drive-bound delta already supplied the original identity.
                # Only a different transferred length needs another path read.
                if getattr(getattr(reader,"pressure",None),"low",False):
                    paused=True
                    waiting.add(key)
                    continue
                if measure_candidate(reader,job,row,url,cursor["lengthChecks"])=="deferred":
                    waiting.add(key)
                continue
            item=reader.metadata(url)
        except HTTPError as error:
            if error.code not in (400,403,404,409,414):
                raise
            error.close()
            continue
        row["sizeChecked"]=True
        if not matches_path(item,row,drive):
            row["sizeObservation"]="unconfirmed"
            continue
        if item["eTag"]==row["etag"]:
            row["sizeObservation"]="same" if item["size"]==row["versions"][0]["bytes"] else "inconsistent"
            # The observation reads one byte even when the file is larger
            # than the in-memory download buffer. Keep an independent ceiling.
            if (row["sizeObservation"]=="same" and probes<4 and eligible
                    and not vars(job).get("download_paused")
                    and not getattr(getattr(reader,"pressure",None),"low",False)):
                counts=cursor.setdefault("lengthChecks",{})
                if counts.get("checked",0)<32:
                    probes+=1
                    if measure_candidate(reader,job,row,url,counts)=="deferred":
                        waiting.add(key)
            continue
        # No work identity has been dispatched. Plan with the current size,
        # keeping the usual post-download, dispatch and publication checks.
        row.update(sizeObservation="refreshed",priorETag=row["etag"],etag=item["eTag"],versions=[{"bytes":item["size"]}])
    for row in rows:
        if row["id"] in waiting:
            # A rolling window can seal other work before this check runs.
            # Preserve the assignment identity without rebasing any work ID.
            row.setdefault("preflightPage",carried.get(row["id"],cursor["page"]))
        else:
            row.pop("preflightPage",None)
    return waiting
