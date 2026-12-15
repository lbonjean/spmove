"""Bound the working set without advancing a pending synchronization cursor."""
from copy import copy
from hashlib import sha256
import json
from math import ceil
from document_import import ImportFailure
from time import time

from copy_pressure import RECOVERY_SECONDS
from import_clock import LONG_WAIT_SECONDS
import pipeline_store as store
from transfer_limits import DEFAULT, MAXIMUM

MAX_PACKAGES=16
MAX_SEALS=8
# Keep space for downloads and prepared work inside the existing working set.
MAX_IMPORTS=MAXIMUM["upload"]
# Five simultaneous publishers exhausted both tenants' quota in the rehearsal.
MAX_VERIFY=3
STEP_SECONDS=120
WAITING=("ready","prepared","readback")
IN_FLIGHT=("import","status")


def download_limit(job):
    return vars(job).get("transfer_limits",DEFAULT)["download"]


def reserve_source_capacity(pending,limit):
    """Leave quota for source ETag checks while a pressured backlog drains."""
    ready=[d for d in pending if d["step"]=="prepared"]
    if len(ready)<max(3,limit+1):
        return False
    return any(d.get("pressurestage")=="download" or
               any(count and name.startswith("download-source-")
                   for name,count in d.get("pressurecounts",{}).items()) for d in pending)


def occupied(pending):
    return sum(d["step"] in IN_FLIGHT or (d["step"] in ("readback","verify") and
               d["local"]["package"].get("import",{}).get("phase")=="dispatching") for d in pending)


def import_outcomes(local):
    """Only submitted members measure import capacity. Deferred work stays pending."""
    work=local.get("package",{})
    if not work.get("deferred"):
        return local["outcomes"]
    from pipeline_steps import selection_valid
    assigned=[row["id"] for row in local["batch"]["documents"]]
    if set(assigned)!=set(local["outcomes"]) or not selection_valid(local,assigned):
        return {}
    return {key:local["outcomes"][key] for key in work["ids"]}


def published_count(outcomes):
    return sum(row.get("outcome")=="created" and "written" in row for row in outcomes.values())


def verified_backlog(states,limit):
    """Probe from durable publications at the current width, never pending moves."""
    active=[d for d in states if d["step"]=="verify"]
    if len(active)!=limit or any(d.get("error") or d["step"] in ("uncertain","fallback") for d in states):
        return False
    proven=False
    for data in active:
        package=data["local"]["package"]
        state=package.get("import",{})
        outcomes=import_outcomes(data["local"])
        if (state.get("phase")!="verified" or state.get("partial") or package.get("sampleFailure")
                or not state.get("importid") or not outcomes
                or any(row.get("outcome") not in (None,"created") or row["import"]["phase"]!="verified"
                       for row in outcomes.values())):
            return False
        # A long service pause can outlast the first capacity timer. Creations
        # from before that pause provide no evidence of a successful restart.
        floor=data.get("publicationFloor",0)
        if (type(floor) is not int or floor<0
                or (data.get("attempts") and data.get("pressurestage")=="verify" and "publicationFloor" not in data)):
            return False
        recent=published_count(outcomes)-floor
        if recent<0 or ("publicationFloor" in data and recent<24):
            return False
        if data.get("verifyadmitted")==limit:
            proven |= recent>=24
    return proven


def clean_import(data,now,*,submitted_only=False):
    if data["step"] not in ("readback","verify") or data.get("error") or data.get("limited"):
        return False
    local=data.get("local",{})
    package=local.get("package",{})
    state=package.get("import",{})
    outcomes=local.get("outcomes")
    if package.get("deferred"):
        if not submitted_only or not outcomes:
            return False
        # A known source omission was never in this manifest. Validate the
        # original assignment without freeing any of its look-ahead budget.
        outcomes=import_outcomes(local)
    return (bool(outcomes) and bool(data.get("submittedAt"))
            and 0<data["submittedAt"]<=data.get("terminalObservedAt",0)<=now
            and state.get("phase") in ("imported","verified") and bool(state.get("importid"))
            and not state.get("partial") and not state.get("error")
            and not package.get("sampleFailure")
            and all(result.get("outcome") in (None,"created")
                    and result.get("import",{}).get("phase") not in ("failed","mismatch")
                    for result in outcomes.values()))


def recent_import(data,now):
    """A clean JobEnd can justify overlap while publication is still pending."""
    return data.get("admitted")==1 and clean_import(data,now) and now-300<data["submittedAt"]


def large_in_service(states,now):
    """Only overlap an acknowledged singleton after a recent healthy poll."""
    from library_package import CURRENT_BYTES, volume
    active=[d for d in states if d["step"]=="status"]
    ready=[d for d in states if d["step"]=="prepared"]
    if (len(active)!=1 or len(ready)<2 or any(d["step"] not in ("status","prepared","download","package")
            or d.get("error") or d.get("limited") for d in states)):
        return False
    data=active[0]
    clock=data.get("serviceClock",{})
    local=data["local"]
    work=local["package"]
    state=work.get("import",{})
    rows=local.get("batch",{}).get("documents",[])
    if (data.get("admitted")!=1 or data.get("polls",0)<3 or data.get("attempts")
            or not 0<data.get("submittedAt",0)<=now-180 or not now-90<data.get("lastPollAt",0)<=now
            or not clock.get("JobStart") or clock.get("JobEnd") or clock.get("ambiguous") or clock.get("issue")
            or state.get("phase")!="submitted" or not state.get("importid") or state.get("partial")
            or state.get("lastevent") not in ("JobStart","JobProgress")
            or len(rows)!=1 or work.get("deferred") or work.get("ids")!=[rows[0]["id"]]
            or volume(rows[0])<1_000_000_000):
        return False
    # No verifier is busy, so normal admission takes the oldest prepared group.
    for candidate in ready:
        group=candidate["local"]["package"]
        members=candidate["local"]["batch"]["documents"]
        if (group.get("deferred") or group.get("import",{}).get("phase")!="preparing"
                or not members or [r["id"] for r in members]!=group.get("ids")
                or sum(map(volume,members))>CURRENT_BYTES):
            return False
    return True


def completed_imports(pending):
    """Free look-ahead space only. The parent still owns every pending member."""
    from library_package import CURRENT_ITEMS
    now=time()
    members=set()
    count=0
    for data in pending:
        if not clean_import(data,now):
            continue
        local=data["local"]
        ids=local["package"].get("ids",[])
        if not 0<len(ids)<=CURRENT_ITEMS or len(ids)!=len(local["outcomes"]) or set(ids)!=local["outcomes"].keys():
            continue
        members.update(ids)
        count+=1
        if count==MAX_VERIFY:
            break
    return frozenset(members)


def active_limit(job,data,now):
    """An old prepared record cannot observe expiry until admitted to upload."""
    if not data.get("limited"):
        return False
    work=data.get("local",{}).get("package",{})
    state=work.get("import",{})
    return not (job.state.get("sync")=="current" and data["limited"]=="quota"
                and data.get("step")=="prepared" and not data.get("attempts")
                and not data.get("error") and not data.get("pressurestage")
                and data.get("preparedAt") and data.get("due") and 0<data["preparedAt"]<=data["due"]<=now
                and set(data.get("pressurecounts",{}))=={"package-destination-sharepoint-low"}
                and state.get("phase")=="preparing" and not state.get("importid")
                and not state.get("partial") and not state.get("error"))


def isolated_precondition(data,outcomes,now):
    """A refused conditional move after JobEnd does not measure import capacity."""
    work=data["local"].get("package",{})
    state=work.get("import",{})
    clock=data.get("serviceClock",{})
    if (len(outcomes)<100 or data.get("error") or data.get("limited") or data.get("attempts")
            or not 0<data.get("submittedAt",0)<=data.get("terminalObservedAt",0)<=now
            or work.get("deferred") or work.get("sampleFailure")
            or len(work.get("ids",[]))!=len(outcomes) or set(work["ids"])!=outcomes.keys()
            or state.get("trustImport") is not True or not state.get("importid")
            or state.get("phase")!="verified" or state.get("partial") or state.get("error")
            or clock.get("ambiguous") or not clock.get("JobEnd")
            or (clock.get("issue") and clock.get("notices")!={"warning+none":1})
            or any(k.endswith(("-429","-503")) for k in data.get("pressurecounts",{}))):
        return False
    refused=0
    for result in outcomes.values():
        child=result.get("import",{})
        if (result.get("previous") or child.get("phase")!="verified" or child.get("trustImport") is not True
                or child.get("assurance")!="metadata" or not child.get("destinationetag")):
            return False
        if (result.get("outcome")=="created" and result.get("contentverified")=="metadata"
                and "written" in result):
            continue
        if (result.get("outcome")!="conflicted" or result.get("reason")!="DestinationChangedBeforePublish"
                or result.get("conflictStage")!="moveHTTP412" or not result.get("publishing")
                or result.get("moveobserved") or "written" in result):
            return False
        refused+=1
    return refused==1


def long_wait_only(job,states,now):
    """All occupied lanes have fresh, unchanged, nonterminal acknowledgements."""
    if (job.state.get("sync")!="current" or job.state.get("limited")
            or vars(job).get("transfer_limits",{}).get("trustImport") is not True
            or vars(job).get("download_paused") or vars(job).get("destination_paused")):
        return False
    seen=set()
    for data in states:
        if (data["step"] not in ("status","prepared","package","download")
                or data.get("limited") or data.get("error") or data.get("attempts")
                or data.get("pollFault") or data.get("pressurestage")):
            return False
        if data["step"]!="status":
            continue
        work=data["local"]["package"]
        state=work.get("import",{})
        clock=data.get("serviceClock",{})
        report=data.get("serviceReport",{})
        received=report.get("received")
        event=report.get("event")
        key=state.get("importid")
        if (state.get("phase")!="submitted" or not key or key in seen
                or state.get("trustImport") is not True or state.get("versionmode")!="current"
                or state.get("partial") or state.get("error") or work.get("deferred")
                or data.get("polls",0)<15 or type(data.get("submittedAt")) not in (int,float)
                or type(data.get("lastPollAt")) not in (int,float)
                or not 0<data["submittedAt"]<=now-LONG_WAIT_SECONDS
                or not now-90<data.get("lastPollAt",0)<=now or data.get("terminalObservedAt")
                or not clock.get("JobQueued") or clock.get("JobEnd") or clock.get("ambiguous")
                or (clock.get("issue") and clock.get("notices")!={"warning+none":1})
                or data.get("statusReview") or state.get("serviceerror") or report.get("retries") or report.get("sqlWaitMs")
                or type(received) not in (int,float) or not data["submittedAt"]<=received<=now-LONG_WAIT_SECONDS
                or not report.get("stamp") or event!=state.get("lastevent")
                or event not in ("JobQueued","JobStart","JobProgress")):
            return False
        # The existing poll records a new receipt time whenever SharePoint
        # reports progress. Only a stable, incomplete service receipt qualifies.
        # Never replay the event stream or enumerate a live staging folder.
        if event=="JobProgress":
            created=report.get("created")
            if type(created) is not int or not 0<=created<len(work["ids"]):
                return False
        elif report["stamp"]!=clock.get(event) or event=="JobQueued" and clock.get("JobStart"):
            return False
        seen.add(key)
    return bool(seen) and len(seen)==occupied(states)


def withheld(cursor):
    """Reserve distinct slots for unavailable service IDs and unacknowledged sends."""
    return [*cursor.get("withheldImports",{}).values(), *cursor.get("withheldDispatches",{}).values()]


def capacity(job,cursor,states,*,shared_until=0):
    """Probe acknowledged imports separately from verified publications."""
    window=cursor.setdefault("importwindow",dict(limit=2,success=0))
    verify=cursor.setdefault("verifywindow",dict(limit=2,success=0))
    now=int(time())
    maximum=vars(job).get("transfer_limits",DEFAULT)["upload"]-len(withheld(cursor))
    if maximum<=0:
        window.update(limit=1,success=0)
        return 0
    window["limit"]=min(maximum,window["limit"])
    if verify["limit"]>MAX_VERIFY:
        # Older leases may still occupy the previous slots. Let them drain
        # before probing for more capacity in either stage.
        verify.update(limit=MAX_VERIFY,success=0)
        cursor["probeafter"]=max(now+STEP_SECONDS,cursor.get("probeafter",0))
    if job.state.get("limited") or any(active_limit(job,d,now) for d in states):
        for slot in (window,verify):
            slot.update(limit=1,success=0)
        cursor["probeafter"]=max(cursor.get("probeafter",0),now+RECOVERY_SECONDS)
        return 1
    if job.state.get("sync")!="current":
        verify.update(limit=2,success=0)
        return min(2,window["limit"])
    # A worker can clear its transient flag before the parent sees it. Use
    # the same absolute deadline as set_parallel even after a missed sample.
    # Existing uploads and moves drain normally. Do not lose fresh successes.
    if shared_until and now<shared_until+RECOVERY_SECONDS:
        for slot in (window,verify):
            if slot["limit"]>1:
                slot.update(limit=1,success=0)
        cursor["probeafter"]=max(cursor.get("probeafter",0),ceil(shared_until)+RECOVERY_SECONDS)
    done=[d for d in states if d["step"]=="done"]
    hold=False
    for data in done:
        local=data["local"]
        outcomes=import_outcomes(local)
        if (not outcomes or any(o.get("outcome")!="created" for o in outcomes.values())
                or local.get("package",{}).get("import",{}).get("partial")
                or local.get("package",{}).get("sampleFailure")):
            if (outcomes and not vars(job).get("destination_paused") and not vars(job).get("download_paused")
                    and isolated_precondition(data,outcomes,now)):
                hold=True
                continue  # A stronger stop on another package still takes priority.
            # Do not cancel work already accepted by SharePoint.
            window.update(limit=max(1,window["limit"]-1),success=0)
            verify.update(success=0)
            cursor["probeafter"]=max(cursor.get("probeafter",0),now+300)
            return window["limit"]
        for slot,key in ((window,"admitted"),(verify,"verifyadmitted")):
            if data.get(key)==slot["limit"]:
                slot["success"]=min(3,slot["success"]+1)
    if hold:
        # Neither promote this delivery nor shorten an existing cooldown.
        window["success"]=verify["success"]=0
        cursor["probeafter"]=max(cursor.get("probeafter",0),now+60)
        return window["limit"]
    if (now<cursor.get("probeafter",0) or vars(job).get("destination_paused")
            or window["limit"]+verify["limit"]>=MAX_PACKAGES-2):
        return window["limit"]
    # Growing publication capacity should not hold the only import slot for
    # two more minutes when there is acknowledged and prepared work. Keep
    # the full quiet window for all other probes, including a third import.
    recovering=now<cursor.get("verifyprobeafter",0)
    if recovering and (window["limit"]!=1 or sum(d["step"]=="prepared" for d in states)<2):
        return window["limit"]
    # A reset to one can otherwise block unrelated work until every older
    # import has finished. Count each of them and allow only one fresh probe.
    used=sum(d["step"]=="status" for d in states)
    if (not recovering and window["limit"]==1 and cursor.get("probeafter")
            and cursor.get("largesuccess",0)>0 and 1<=used<min(maximum,MAX_PACKAGES-2-verify["limit"])
            and sum(d["step"]=="prepared" for d in states)>=2
            and long_wait_only(job,states,now)):
        window.update(limit=used+1,success=0)
        cursor["probeafter"]=now+STEP_SECONDS
        return window["limit"]
    waiting=sum(readback_ready(d,now) for d in states)
    if (not recovering and window["limit"]==1 and maximum>=2 and cursor.get("largesuccess",0)>0
            and not vars(job).get("download_paused") and large_in_service(states,now)):
        window.update(limit=2,success=0)
        cursor["probeafter"]=now+STEP_SECONDS
        return 2
    # A full set of independently acknowledged jobs is evidence of admission
    # only. Never count them as completed or infer additional Graph capacity.
    restart=(window["limit"]==1 and not vars(job).get("download_paused")
             and (window["success"]>=1 or any(recent_import(d,now) for d in states)))
    room=not waiting or (restart and waiting<verify["limit"])
    if (room and (restart or window["limit"]>=2) and window["limit"]<maximum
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
            window.update(limit=min(maximum,MAX_PACKAGES-2-verify["limit"],window["limit"]+(1 if restart else 2)),
                          success=0)
            cursor["probeafter"]=now+60
            return window["limit"]
    if recovering:
        return window["limit"]
    # A fully closed third success is at least as strong as a live verifier
    # with 24 durable publications. Give both the same recovery schedule.
    if (waiting and verify["limit"]<MAX_VERIFY
            and ((done and verify["success"]>=3) or verified_backlog(states,verify["limit"]))):
        verify["limit"]+=1
        window["success"]=verify["success"]=0
        cursor["verifyprobeafter"]=now+STEP_SECONDS
        cursor["probeafter"]=now+(30 if window["limit"]==1 else STEP_SECONDS)
        return window["limit"]
    if waiting or not done:
        return window["limit"]
    if window["success"]>=3 and window["limit"]<maximum:
        window["limit"]+=1
        window["success"]=verify["success"]=0
        cursor["probeafter"]=now+STEP_SECONDS
    return window["limit"]


def digest(records):
    return sha256(json.dumps(records,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def stub(value,fingerprint):
    keys=("outcome","written","contentverified","sampled","observation")
    return dict({k:value[k] for k in keys if k in value},evidence=fingerprint)


def cleaned_creations(progress):
    outcomes=progress["outcomes"]
    active={key for group in progress.get("pipeline",[]) for key in group["ids"]}
    return {key:value for key,value in outcomes.items()
             if key not in active and value.get("outcome")=="created" and not value.get("previous")
             and value.get("import",{}).get("phase")=="verified"
             and value["import"].get("cleaned")=="yes" and "written" in value}


def compact(job,progress):
    """Keep row identity and counters live. Archive only verified, cleaned new files."""
    outcomes=progress["outcomes"]
    records=cleaned_creations(progress)
    if len(records)<500:
        return
    fingerprint=digest(records)
    job.report("sync/completed/"+fingerprint+".json",records)
    for key,value in records.items():
        outcomes[key]=stub(value,fingerprint)


def complete_results(job,outcomes):
    """Reassemble the normal page report with its original publication evidence."""
    result=dict(outcomes)
    for fingerprint in {r["evidence"] for r in outcomes.values() if "evidence" in r}:
        if not isinstance(fingerprint,str) or len(fingerprint)!=64 or any(c not in "0123456789abcdef" for c in fingerprint):
            raise ImportFailure("JobEvidenceChanged")
        records=job.saved("sync/completed/"+fingerprint+".json")
        if digest(records)!=fingerprint:
            raise ImportFailure("JobEvidenceChanged")
        for key,value in records.items():
            if result.get(key)!=stub(value,fingerprint):
                raise ImportFailure("JobEvidenceChanged")
            result[key]=value
    if any("evidence" in r for r in result.values()):
        raise ImportFailure("JobEvidenceChanged")
    return result


def seal_creations(job,progress):
    """Run on a freshly loaded coordinator checkpoint, before merging any peers.

    A crash after writing the immutable report replays exactly the same rows.
    Only the conditional parent checkpoint commits the counters and page number.
    """
    batch=progress.get("batch",{})
    cursor=progress["sync"]
    if (job.state.get("sync")!="current" or cursor["mode"]!="current"
            or not progress.get("pipeline") or "package" in progress
            or "next" not in batch or batch.get("aheadreason") or "end" in batch
            or len(batch["documents"])<6500 or batch.get("seals",0)>=MAX_SEALS):
        return
    # Dense windows can keep feeding downloads after three early reports.
    # Drain normally when retained non-document work would keep growing.
    if batch.get("seals",0)>=3 and (len(batch["folders"])>1200 or len(batch["removed"])>1000
                                  or len(progress["warnings"])>4000):
        return
    outcomes=progress["outcomes"]
    archived={k:v for k,v in outcomes.items() if "evidence" in v}
    if len(archived)<4000 and len(batch["documents"])>=8000:
        # A full window cannot read another page to run compact(). Include
        # newly closed records directly in the same immutable result page.
        # If a stub-only report could already exist, leave its set unchanged.
        archived.update(cleaned_creations(progress))
    if len(archived)<4000:
        return
    rows=[row for row in batch["documents"] if row["id"] in archived]
    if (len(rows)!=len(archived) or len({row["id"] for row in rows})!=len(rows)
            or any(key in archived for group in progress["pipeline"] for key in group["ids"])
            or any("priorpage" in row for row in rows)):
        return
    records=complete_results(job,archived)
    if any(v.get("outcome")!="created" or v.get("previous") or v.get("import",{}).get("phase")!="verified"
           or v["import"].get("cleaned")!="yes" or type(v.get("written")) is not int or v["written"]<0
           for v in records.values()):
        raise ImportFailure("JobEvidenceChanged")
    page=cursor["page"]
    job.guard()
    job.report(f"sync/results/{page}.json",dict(outcomes=records,documents=rows,folders=[],removed=[],warnings={}))
    review=cursor.get("review",{})
    if not review.get("incomplete") and review.get("next")==page:
        if any(v.get("observation") for v in records.values()):
            review["pages"].append(page)
        review["next"]+=1
    cursor["reported"]=cursor.get("reported",0)+sum(bool(v.get("observation")) for v in records.values())
    cursor["page"]+=1
    cursor["created"]+=len(records)
    cursor["writtenbytes"]+=sum(v["written"] for v in records.values())
    metadata=[v for v in records.values() if v.get("contentverified")=="metadata"]
    cursor["metadataonly"]=cursor.get("metadataonly",0)+len(metadata)
    cursor["metadatabytes"]=cursor.get("metadatabytes",0)+sum(v["written"] for v in metadata)
    cursor["sampled"]=cursor.get("sampled",0)+sum(bool(v.get("sampled")) for v in records.values())
    batch["documents"]=[row for row in batch["documents"] if row["id"] not in archived]
    for key in archived:
        del outcomes[key]
    # Keep both delta links, all active work IDs and every folder, warning and
    # failure in place. Only the ordinary drained boundary can advance delta.
    batch.update(ahead=0,seals=batch.get("seals",0)+1)
    progress.pop("refillblocked",None)
    job.checkpoint(progress)


def outstanding(progress,imported):
    """Measure pending work without discarding closed rows or their paths."""
    assigned={key for group in progress.get("pipeline",[]) for key in group["ids"]}
    total=0
    for row in progress["batch"]["documents"]:
        key=row["id"]
        if key in imported:
            continue
        result=progress["outcomes"].get(key,{})
        if key not in assigned and (result.get("outcome")=="created" or (
                result.get("outcome") in ("failed","conflicted","skipped")
                and not result.get("previous") and not result.get("retrying")
                and result.get("import",{}).get("phase") not in ("dispatching","submitted"))):
            continue
        total+=1
    return total


def extend(job,progress,pending=()):
    from library_sync import resolve_page
    from job_gate import check
    batch=progress["batch"]
    if (job.state.get("sync")!="current" or vars(job).get("download_paused")
            or "next" not in batch or batch.get("aheadreason")
            or batch.get("ahead",0)>=48 or len(batch["documents"])>=8000):
        return False
    if len(batch["documents"])>=2000 and outstanding(progress,completed_imports(pending))>=2000:
        return False
    check(job, force=True)
    reader=copy(job)
    reader.checkpoint=lambda _: None
    reader.lookahead=True
    shadow={}
    if resolve_page(reader,dict(progress["sync"],link=batch["next"]),shadow) is False:
        # A soft source pause leaves the entire optional page uncommitted.
        job.download_paused=True
        return False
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
    if len(batch["documents"])>=2000:
        compact(job,progress)
    for field in ("documents","folders","removed"):
        batch[field].extend(page[field])
    del batch["next"]
    key="next" if "next" in page else "end"
    batch[key]=page[key]
    batch["ahead"]=batch.get("ahead",0)+1
    progress.pop("refillblocked",None)
    job.checkpoint(progress)
    return True


def admission_order(job,pending):
    """Overlap one large import with a busy verifier. Check finished imports in arrival order."""
    from library_package import FILL_TARGET, volume
    preferred=None
    busy=False
    cutoff=time()-180
    if job.state.get("sync")=="current" and not job.state.get("limited"):
        for data in pending:
            local=data.get("local",{})
            work=local.get("package",{})
            ids=work.get("ids",[])
            rows=local.get("batch",{}).get("documents",[])
            if data.get("limited") or data.get("error") or data["step"]=="uncertain":
                preferred=None
                break
            if data["step"] in ("readback","verify") and sum(not local["outcomes"][k].get("outcome") for k in ids)>=32:
                busy=True
            # A prepared group keeps its original due timestamp. A long wait
            # takes precedence over volume regardless of subsequent arrivals.
            if data["step"]=="prepared" and data.get("due") and data["due"]<=cutoff:
                preferred=None
                break
            if (not 1<=len(ids)<=32 or [row["id"] for row in rows]!=ids
                    or not all(row.get("versions") for row in rows)
                    or sum(map(volume,rows))<FILL_TARGET):
                continue
            if data["step"] in (*IN_FLIGHT,"readback","verify"):
                preferred=None
                break
            if (preferred is None and data["step"]=="prepared"
                    and not work.get("deferred") and work.get("import",{}).get("phase")=="preparing"):
                preferred=data
    # Planning order is not completion order. A quick singleton can otherwise
    # sit behind later JobEnd events for several entire publication cycles.
    # Older records and uncertain dispatches retain first place.
    def priority(data):
        if data["step"]=="readback":
            return (0,data.get("terminalObservedAt",0))
        return (1,not (busy and data is preferred))
    return sorted(pending,key=priority)


def can_overlap(job,pending):
    """One bounded overlap while a full publication window is draining."""
    from azure.core.exceptions import AzureError
    now=time()
    accepted=[d for d in pending if d["step"]=="status"]
    if len(accepted)!=1 or len(pending)>MAX_PACKAGES-2:
        return False
    data=accepted[0]
    state=data["local"]["package"].get("import",{})
    if (state.get("phase")!="submitted" or not state.get("importid") or state.get("lastevent")=="JobError"
            or state.get("partial") or state.get("error") or data.get("serviceClock",{}).get("ambiguous")
            or data.get("polls",0)>=4 or not any(d["step"]=="prepared" for d in pending)):
        return False
    checks=[d for d in pending if d["step"] in ("readback","verify")]
    if (len(checks) not in (2*MAX_VERIFY,2*MAX_VERIFY+1)
            or any(not clean_import(d,now,submitted_only=True) for d in checks)
            or any(d.get("due",0)>now or d["local"]["package"]["import"]["phase"]!="verified"
                   for d in checks if d["step"]=="verify")):
        return False
    checked,total,finished=verification_progress(checks)
    if checked!=total or total<96 or finished*2<total:
        return False
    if len(checks)>2*MAX_VERIFY:
        # Four waiting imports require more progress and a fresh service
        # observation. Do not let a long wait build an unbounded backlog.
        clock=data.get("serviceClock",{})
        if (finished*3<total*2 or state.get("lastevent") not in ("JobStart","JobProgress")
                or not clock.get("JobStart") or clock.get("JobEnd") or clock.get("issue")
                or not now-90<data.get("lastPollAt",0)<=now):
            return False
    try:
        return store.deadline(job,"publication-pressure")<=now
    except (AzureError,ValueError,TypeError,KeyError,OSError):
        return False


def spare_publication_lane(job,pending,current,now):
    """Keep a single three-wide publisher as the original first verifier drains."""
    if (vars(job).get("download_paused") or vars(job).get("destination_paused")
            or vars(job).get("transfer_limits",{}).get("trustImport") is not True
            or not clean_import(current,now) or current.get("due",0)>now):
        return False
    work=current["local"]["package"]
    state=work["import"]
    clock=current.get("serviceClock",{})
    if (state["phase"]!="imported" or state.get("trustImport") is not True
            or state.get("versionmode")!="current" or work.get("historyStaging")
            or len(work.get("ids",[]))<64 or not clock.get("JobEnd") or clock.get("ambiguous")
            or (clock.get("issue") and clock.get("notices")!={"warning+none":1})
            or any(o.get("previous") or o.get("publishing") or o.get("outcome")
                   for o in current["local"]["outcomes"].values())):
        return False
    for data in pending:
        if data["step"] not in ("verify","readback"):
            continue
        if (not clean_import(data,now) or data.get("due",0)>now
                or any("destination" in k or k.endswith(("-429","-503"))
                       for k in data.get("pressurecounts",{}))):
            return False
        if data["step"]=="verify" and (data.get("verifyadmitted")==1 or data.get("thirdLane")):
            return False
    return True


def readback_ready(data,now):
    return (data["step"]=="readback" and data.get("sectionReadyAt",0)<=now
            and data.get("sectionLock",{}).get("until",0)<=now)


def release(job,pending,limit,verify_limit=2,*,progress=None):
    """Admit only prepared imports, counting accepted and uncertain submissions."""
    from staging_allocation import Admission
    from job_gate import check
    check(job, force=True)
    allocation=Admission(job,pending,backlog=progress)
    parent_progress=progress
    if len(pending)>=MAX_PACKAGES or any(d["step"] in ("download","package") for d in pending):
        progress=None
    used=occupied(pending)
    verifying=sum(d["step"]=="verify" for d in pending)
    now=time()
    waiting=sum(readback_ready(d,now) for d in pending)
    # Reserve one submission lane while verification is busy. The working
    # set, owner ceiling and shared cooldown remain hard limits.
    keep_flow=(job.state.get("sync")=="current" and not job.state.get("limited")
               and not any(active_limit(job,d,now) or d.get("error") for d in pending))
    overlap=(keep_flow and used==1 and limit>=2 and verify_limit==MAX_VERIFY and waiting in (MAX_VERIFY,MAX_VERIFY+1)
             and verifying==MAX_VERIFY and can_overlap(job,pending))
    order=admission_order(job,pending)
    if (keep_flow and not used and limit>=2 and waiting<verify_limit and not allocation.older
            and not vars(job).get("destination_paused") and parent_progress is not None):
        # On release of a long hold, use one lane for the largest private
        # download. Preserve the oldest ordinary submission and all readbacks.
        ahead=[d for d in order if d["step"]=="prepared" and d["local"]["package"].get("parentPending")]
        if ahead:
            from library_package import volume
            first=max(ahead,key=lambda d:volume(d["local"]["batch"]["documents"][0]))
            order.sort(key=lambda d:0 if d["step"]=="readback" else 1 if d is first else 2)
    for data in order:
        stage=data["step"]
        if stage=="readback" and (verifying>=verify_limit or not readback_ready(data,now)):
            continue
        ceiling=limit
        if waiting>=verify_limit:
            ceiling=1+int(overlap) if keep_flow and waiting+verifying<MAX_PACKAGES-2 else 0
        if stage not in WAITING or (stage=="prepared" and used>=min(limit,ceiling)):
            continue
        if stage=="prepared" and ((allocation.active or allocation.batch or data.get("reservedFor")) and
                (vars(job).get("destination_paused") or job.state.get("limited")
                 or (not allocation.allow() and not allocation.can_use_reserved(data)))):
            continue
        blob=store.record(job.blobs,job.job,data["key"])
        with store.locked(blob) as lock:
            if not lock:
                continue
            guard,save=lock
            current=store.read(blob)
            if current["step"]!=stage:
                continue
            if stage != "readback":
                check(job, force=True)
            if stage=="prepared" and current["key"]!=data["key"]:
                raise ImportFailure("PackageIdentityMismatch")
            if stage=="readback":
                if not readback_ready(current,now):
                    continue
                current.pop("thirdLane",None)
                if (keep_flow and limit>=2 and verify_limit==MAX_VERIFY and verifying==MAX_VERIFY-1
                        and waiting>=2 and spare_publication_lane(job,pending,current,now)):
                    current["thirdLane"]=True
                current.update(step="verify",verifyadmitted=verifying+1)
                verifying+=1
                waiting-=1
            elif stage=="ready":  # Upgrade a staged download from the previous worker.
                current.update(step="package",held=False)
            else:
                work=current["local"]["package"]
                if bool(work.get("parentPending"))!=bool(data["local"]["package"].get("parentPending")):
                    raise ImportFailure("PackageIdentityMismatch")
                if work.get("parentPending"):
                    if (parent_progress is None or allocation.older or vars(job).get("defer_folders")
                            or vars(job).get("destination_paused") or job.state.get("limited")
                            or not allocation.allow()):
                        continue
                    from download_ahead import bind
                    if not bind(job,parent_progress,current,guard):
                        if current["step"]=="done":
                            save(current)
                            data.update(current)
                        continue
                if not allocation.open(current,guard,progress):
                    continue
                if keep_flow and not used and min(limit,ceiling)>=2:
                    allocation.reserve_peer(current,pending,guard)
                elif (keep_flow and used>=1 and used+1==min(limit,ceiling)
                      and waiting<verify_limit and all(clean_import(d,now) for d in pending
                                                        if d["step"] in ("readback","verify"))):
                    # The slots are now full. Prepare one already downloaded
                    # peer without reducing throughput or releasing it early.
                    allocation.reserve_peer(current,pending,guard,ready=True)
                used+=1
                current.update(step="import",admitted=used,admittedAt=time())
                if (keep_flow and parent_progress is not None and current.get("protectNumbers")
                        and not vars(job).get("destination_paused") and not current.get("attempts")
                        and vars(job).get("transfer_limits",{}).get("trustImport") is True):
                    from import_clock import mail_poll_delay,mail_group
                    mixed=not mail_group(current["local"])
                    delay=mail_poll_delay(parent_progress.get("sync",{}),now,mixed=mixed)
                    if delay>68 and (not mixed or mail_group(current["local"],timing_only=True)):
                        # Older workers can still apply the longer 95s delay.
                        current["laterMailPoll"]=True
                        if delay in (74,82):
                            current["mailPollDelay"]=delay
                if (keep_flow and used==1 and limit>=2 and verify_limit==MAX_VERIFY
                        and waiting in (MAX_VERIFY,MAX_VERIFY+1)
                        and any(d is not data and d["step"]=="prepared" for d in pending)):
                    current["overlapProbe"]=True
            store.expect_delivery(current)
            save(current)
            data.update(current)


def verification_progress(pending):
    """Count only selected members in current verification leases."""
    total=checked=finished=0
    for data in pending:
        if data["step"]!="verify":
            continue
        local=data["local"]
        for key in local["package"]["ids"]:
            item=local["outcomes"][key]
            total+=1
            if item["import"]["phase"] in ("verified","failed","mismatch"):
                checked+=1
                finished+=int(bool(item.get("outcome")))
    return [checked,total,finished]


def sample(job,pending):
    depth=store.download_depth(job.credential)
    now=int(time())
    previous=job.state.get("downloadsample") or "0"
    elapsed=0
    if depth==0 and job.state.get("downloaddepth")=="0" and 0<=now-int(previous)<=150:
        elapsed=int(job.state.get("downloadempty") or 0)+now-int(previous)
    def files(stage):
        return str(sum(len(d["local"]["package"]["ids"]) for d in pending if d["step"]==stage))
    return dict(verifyprogress=verification_progress(pending),downloaddepth="" if depth is None else str(depth),downloadsample=str(now),
                downloadfiles=files("download"),downloadready=files("prepared"),downloadempty=str(elapsed))
