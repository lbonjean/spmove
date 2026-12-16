"""Consume a single durable package stage under its own renewable lease."""
import json
from time import time
from threading import Lock
from urllib.error import HTTPError
from uuid import UUID,uuid5

from azure.core.exceptions import ResourceModifiedError

from copy_pressure import RECOVERY_SECONDS, LocalBackoff, Pressure, advisory_delay, remember_minimum
from copy_timing import timed
from library_job import LibraryJob,claim_key
import pipeline_store as store
import pipeline_steps
import job_control
import job_gate
from transfer_limits import MAXIMUM
from document_import import ImportFailure


MULTIPLE_IMPORTS=tuple(str(n) for n in range(2,MAXIMUM["upload"]+1))


class SharedPressure(Pressure):
    """Refresh a sibling's backoff at most once every two seconds per active package."""
    def __init__(self,job):
        super().__init__()
        self.job=job
        self.shared_until=0
        self.refresh=time()+2
        self.advisory_lock=Lock()
        self.advisory_until=0
        self.downloading=False
        self.publishing=False
        self.admitting=False
        self.preparing=False
        self.unscoped_target=False
        self.unscoped_service=False
        self.service_until=0
        self.publish_until=0

    def observe(self,status,headers,category="other"):
        signal=super().observe(status,headers,category)
        if self.status or not signal:
            return
        if self.preparing:
            if 200<=status<300 and signal=="destination-sharepoint-low":
                self.service_until=max(self.service_until,time()+advisory_delay(headers))
            else:
                self.unscoped_service=True
            return
        # A missing destination at the pre-move check is the expected path.
        publish=((self.publishing or self.admitting) and 200<=status<300
                 and signal in ("destination-info-low","destination-write-low"))
        if self.publishing and status==404 and signal=="destination-info-low":
            publish=True
        if self.admitting and not publish:
            self.unscoped_target=True
            if 200<=status<300 and signal=="destination-sharepoint-low":
                self.service_until=max(self.service_until,time()+advisory_delay(headers))
            elif status!=200 or signal not in ("source-info-low","source-content-low"):
                self.unscoped_service=True
        content=self.downloading and status in (206,302) and signal=="source-content-low"
        if not publish and not content and (status!=200 or signal not in ("source-info-low","source-content-low")):
            return
        # A long package can outlast the quota window. Notify the coordinator
        # on the first warning instead of admitting more downloads until it ends.
        with self.advisory_lock:
            if (self.publish_until if publish else self.advisory_until)>time():
                return
            delay=advisory_delay(headers)
            if publish:
                self.publish_until=store.throttle(self.job,delay,"publication-pressure")
            else:
                self.advisory_until=store.throttle(self.job,delay,"download-pressure")

    def check(self,*,force=False):
        super().check()
        now=time()
        if force or now>=self.refresh:
            with self.lock:
                if force or now>=self.refresh:
                    until=store.deadline(self.job)
                    self.refresh=now+2
                    if until>now:
                        self.shared_until=until
                        self.status=429
                        self.delay=int(until-now)+1
                    elif self.downloading and self.advisory_until<=now:
                        with self.advisory_lock:
                            self.advisory_until=max(self.advisory_until,store.download_pause(self.job))
                    elif self.publishing and self.publish_until<=now:
                        with self.advisory_lock:
                            self.publish_until=max(self.publish_until,store.deadline(self.job,"publication-pressure"))
            super().check()


def bound(job,data,key):
    import selection_scope
    try:
        selection_scope.assignment(job,data)
    except ImportFailure:
        return False
    local=data["local"]
    work=local["package"]
    rows=local["batch"]["documents"]
    assigned=[r["id"] for r in rows]
    if (data["key"]!=key or data["parent"]!=job.job or work["child"]!=key
            or not pipeline_steps.selection_valid(local,assigned) or len(set(assigned))!=len(rows)
            or set(assigned)!=set(local["outcomes"])
            or key!=str(uuid5(UUID(job.job),"package/"+rows[0]["workid"]))):
        return False
    for row in rows:
        result=local["outcomes"][row["id"]]
        state=result["import"]
        if (state["job"]!=str(uuid5(UUID(job.job),row["workid"])) or state["job"]!=result["child"]
                or state["parent"]!=job.job or state["package"]!=key or state["sourceitem"]!=row["id"]
                or state["sourceetag"]!=row["etag"] or result.get("previous")
                or any(state.get(k)!=job.state.get(k) for k in ("site","destdrive","destfolder","destpath","sourcedrive","sourcesite",
                        "destsite","sourcetenant","desttenant","submitter","versionmode"))):
            return False
    return True


def retry(job,data,error,pressure):
    phase=data["local"]["package"].get("import",{}).get("phase","preparing")
    code=error.code if isinstance(error,ImportFailure) else type(error).__name__
    delay=getattr(error,"retry_after","")
    if isinstance(error,HTTPError):
        code="HTTP"+str(error.code)
        delay=(error.headers or {}).get("Retry-After","")
        error.close()
    if (getattr(pressure,"shared_until",0) and isinstance(error,LocalBackoff)
            and not any(k.endswith(("-429","-503")) for k in pressure.signals)):
        data.update(due=pressure.shared_until,error="SharedBackoff")
        return
    if pressure.status:
        code="HTTP"+str(pressure.status)
        delay=str(pressure.delay)
    if data["step"] in ("download","verify") or (data["step"]=="status" and phase=="submitted"):
        # Keep a bounded category, never an exception message or a URL.
        field={"status":"pollFault","download":"downloadFault","verify":"verifyFault"}[data["step"]]
        data[field]=code if code in (
            "HTTP400","HTTP401","HTTP403","HTTP404","HTTP408","HTTP409","HTTP429",
            "HTTP500","HTTP502","HTTP503","HTTP504","TimeoutError","URLError","IncompleteRead",
            "KeyError","ValueError","AttributeError","TypeError","JSONDecodeError",
            "ConnectionAbortedError","BrokenPipeError","RemoteDisconnected","SSLError",
            "ServiceResponseTimeoutError","HttpResponseError","ResourceNotFoundError",
            "ConnectionResetError","ServiceRequestError","ServiceResponseError") else "Other"
    data["error"]=code if code in ("HTTP429","HTTP503","HTTP403","HTTP404","HTTP409","TimeoutError",
        "ValueError","SourceChangedSincePreview","ImportFailure","ResourceNotFoundError","KeyError",
        "AttributeError","TypeError","JobEvidenceChanged","MissingImportId","MetadataConnectionLost",
        "URLError","IncompleteRead","ConnectionResetError","ServiceRequestError","ServiceResponseError") else "StageError"
    data["attempts"]=data.get("attempts",0)+1
    if data["step"]=="status" and phase=="submitted" and code=="HTTP500":
        # GetMigrationJobProgress explicitly disallows retrying HTTP 500.
        category=getattr(error,"status_category",None)
        data["serviceFault"]=category if category in ("JobNotFound","JobStatusExpired") else "Internal"
        data["step"]="uncertain"
        return
    if code in ("HTTP429","HTTP503"):
        seconds=max(int(delay) if str(delay).isdecimal() else 0,min(900,30*2**min(5,data["attempts"])))
        data["limited"]=code
        data["pressurestage"]=data["step"]
        data["due"]=store.throttle(job,seconds)
        from graph_refusal import record_move
        record_move(data,pressure,seconds)
        if data["attempts"]<=10:
            received=vars(pressure).pop("received_mail",None)
            if (received and data["step"]=="download" and phase=="preparing" and code=="HTTP503"
                    and received[0].job==data["key"] and received[0].job_owner is job
                    and received[0].progress["package"] is data["local"]["package"]):
                from mail_pause import retain
                retain(*received,require_all=True)
            return
    if phase=="dispatching" and data["step"]=="import":
        data.update(step="readback",due=max(data["due"],time()+60),attempts=0)
        return
    if data["attempts"]<4 and code not in ("ValueError","SourceChangedSincePreview","HTTP403","HTTP404"):
        data["due"]=time()+15*data["attempts"]
        return
    # Fallback is permitted only with proof that no dispatch intent was ever saved.
    if phase=="preparing" and data["step"] in ("download","package","import"):
        data.update(failedStage=data["step"],step="fallback")
    else:
        data["step"]="uncertain"


def source_warning(stage, pressure):
    """A successful stage with only source warnings leaves SharePoint polling available."""
    return (stage in ("download","verify","import") and pressure.low and not pressure.status and bool(pressure.signals)
            and set(pressure.signals)<={"source-info-low","source-content-low"})


def publication_warning(stage,pressure,acknowledged=False):
    """Only successful metadata calls and moves have a scoped pause."""
    if stage=="import":
        return (acknowledged and pressure.admitting and not pressure.unscoped_target
                and pressure.low and not pressure.status and pressure.publish_until>0
                and bool(pressure.signals) and set(pressure.signals)<={"destination-info-low","destination-write-low"})
    return (stage=="verify" and pressure.publishing and pressure.low and not pressure.status
            and pressure.publish_until>0 and bool(pressure.signals)
            and set(pressure.signals)<={"source-info-low","source-content-low",
                                        "destination-info-low","destination-write-low"})


def admitted_service_warning(job,data,pressure):
    """Keep both tenant deadlines for a successful, acknowledged submission."""
    state=data["local"]["package"].get("import",{})
    if (not pressure.admitting or not pressure.service_until or pressure.unscoped_service
            or pressure.status or not pressure.low or data["step"]!="status"
            or state.get("phase")!="submitted" or not state.get("importid")
            or state.get("partial") or state.get("error")
            or "destination-sharepoint-low" not in pressure.signals
            or not set(pressure.signals)<={"source-info-low","source-content-low","destination-sharepoint-low",
                                          "destination-info-low","destination-write-low"}):
        return False
    return pause_service(job,data,pressure)


def prepared_service_warning(job,data,pressure):
    """A completed preparation has no dispatch to acknowledge."""
    state=data["local"]["package"].get("import",{})
    if (not pressure.preparing or not pressure.service_until or pressure.unscoped_service
            or pressure.status or not pressure.low or data["step"]!="prepared"
            or job.state.get("sync")!="current" or state.get("phase")!="preparing"
            or state.get("importid") or state.get("partial") or state.get("error")
            or set(pressure.signals)!={"destination-sharepoint-low"}):
        return False
    return pause_service(job,data,pressure)


def pause_service(job,data,pressure):
    # Respect the same target reset across preparation, admission, polling
    # and publication. Source reads still obey their own quota and hard pauses.
    remaining=pressure.service_until-time()
    if remaining>0:
        deadline=store.throttle(job,remaining,"service-pressure")
        store.throttle(job,max(0,deadline-time()),"publication-pressure")
        data["due"]=max(data["due"],deadline)
    data["serviceAdvisory"]=True
    return True


def publication_delay(state,data,until,now):
    """Spread simultaneous recoveries after a refused move. A sample can only add a wait."""
    if (not until or not 0<=now-until<120 or state.get("sync")!="current"
            or data.get("step")!="verify" or data.get("pressurestage")!="verify"
            or data.get("error") not in ("HTTP503","SharedBackoff") or not data.get("attempts")):
        return 0
    pause=data.get("publicationPause")
    work=data["local"]["package"]
    service=work.get("import",{})
    if (not isinstance(pause,dict) or pause.get("status")!=503 or pause.get("reason")!="serviceUnavailable"
            or service.get("phase")!="verified" or service.get("cleaned")!="yes"
            or service.get("versionmode")!="current" or service.get("trustImport") is not True
            or not service.get("importid") or service.get("error") or service.get("partial")
            or work.get("deferred") or work.get("historyStaging")):
        return 0
    # Admission widths may repeat as peers finish. Use the existing coordinator
    # totals to order only distinct sizes, never to identify a file or allow a move.
    try:
        stages=state["pipelinestages"].split(",")
        if not 2<=stages.count("verify")<=3 or not 0<=now-int(state["downloadsample"])<=150:
            return 0
        snapshot=json.loads(state["diagnostics"])
        files,sizes=snapshot["packagefiles"],snapshot["packagebytes"]
        if not isinstance(files,list) or not isinstance(sizes,list) or len(stages)>16:
            return 0
        peers=[(n,b) for s,n,b in zip(stages,files,sizes,strict=True) if s=="verify"]
        if any(type(n) is not int or not 1<=n<=249 or type(b) is not int or b<0 for n,b in peers):
            return 0
        rows=data["local"]["batch"]["documents"]
        current=(len(work["ids"]),sum(v["bytes"] for r in rows for v in r["versions"]))
        if len(set(peers))!=len(peers) or current not in peers:
            return 0
        delay=60*sorted(peers).index(current)
        return delay if until+delay>now else 0
    except (AttributeError,KeyError,TypeError,ValueError,RecursionError):
        return 0


def set_parallel(job,data,pressure,hard_until,until):
    """Keep hard and destination recovery separate from a short source pause."""
    stage=data["step"]
    now=time()
    if hard_until and now-hard_until<RECOVERY_SECONDS:
        job.state["parallel"]="1"
    elif pressure.publishing and until and now-until<60:
        job.state["parallel"]="1"
        # A large publication can outlast the target's full recovery minute.
        # Only the existing verifier may reconsider its local width.
        job.resume_publication_at=until+60
        job.recovering_target=True
    elif stage=="download" and until and now-until<60:
        lanes=data.get("resumeReaders")
        if type(lanes) is int and lanes in (1,3) and job.state["sync"]=="current":
            job.state["parallel"]=str(lanes)
        else:
            job.state["parallel"]="2"
    elif stage=="verify":
        source_until=store.download_pause(job)
        if source_until>now:
            job.state["parallel"]="1"
            if pressure.publishing:
                # This setting lives for this lease only. A complete package
                # can take several minutes while the pause has seconds left.
                job.resume_publication_at=source_until
        else:
            extra=(pressure.publishing and data.get("thirdLane") is True
                   and data.get("verifyadmitted")==3)
            job.state["parallel"]="3" if data.get("verifyadmitted")==1 or extra else "2"


def record_resume(data,now):
    """Separate enforced pauses from additional time until the next admission."""
    paused=data.pop("downloadPausedAt",None)
    if paused is None or not 0<paused<=now:
        return
    due=max(paused,min(data["due"],now))
    timing=data.setdefault("resumeSeconds",dict(count=0,held=0,late=0))
    timing["count"]+=1
    timing["held"]+=due-paused
    timing["late"]+=now-due


def overlap_notice(data):
    """Only the first healthy status event of a flagged sole import."""
    if (not data.get("overlapProbe") or data.get("admitted")!=1 or data.get("polls")!=1
            or data.get("limited") or data.get("error")):
        return False
    state=data["local"]["package"].get("import",{})
    clock=data.get("serviceClock",{})
    return (state.get("phase")=="submitted" and bool(state.get("importid"))
            and state.get("lastevent") in ("JobStart","JobProgress")
            and bool(clock.get("JobStart")) and not any(clock.get(k) for k in ("JobEnd","ambiguous","issue")))


def range_progress(data,*,fresh=False):
    """Keep the original poll boundary unless a short first check has now progressed."""
    if (data.get("step")!="status" or data.get("attempts") or data.get("limited")
            or data.get("error") or data.get("pollFault") or not data.get("protectNumbers")
            or not data.get("stagingOpened")
            or not (data.get("polls")==1 or (fresh and data.get("polls")==2
                                            and data.get("firstStatusDelay")==15))):
        return False
    work=data["local"]["package"]
    state=work["import"]
    clock=data.get("serviceClock",{})
    report=data.get("serviceReport",{})
    if report.get("retries") or report.get("sqlWaitMs"):
        return False
    if fresh or clock.get("issue"):
        # A single unclassified warning is also common on successful jobs.
        # A later creation count can invite a fresh number check only. It
        # cannot establish that the range is free or the import is complete.
        count=report.get("created")
        submitted,received,polled=data.get("submittedAt"),report.get("received"),data.get("lastPollAt")
        if (not clock.get("JobQueued") or report.get("event")!="JobProgress"
                or type(count) is not int or not 1<=count<=len(work["ids"])
                or not all(type(t) in (float,int) for t in (submitted,received,polled))
                or not 0<submitted<=received<=polled):
            return False
        if clock.get("issue") and (clock.get("notices")!={"warning+none":1} or not clock.get("earlyIssue")):
            return False
        if fresh and (polled-received>5 or count*2<len(work["ids"])):
            return False
    return (state.get("phase")=="submitted" and bool(state.get("importid"))
            and state.get("trustImport") is True and state.get("versionmode")=="current"
            and not state.get("error") and not state.get("partial") and not work.get("historyStaging")
            and bool(work.get("firstNumber")) and 64<=len(work["ids"])<=249
            and state.get("lastevent")=="JobProgress" and bool(clock.get("JobStart"))
            and not any(clock.get(k) for k in ("JobEnd","ambiguous")))


def range_notice(parent,data):
    """Only notify for a sole protected upload with work ready to follow it."""
    stages=(parent.get("pipelinestages") or "").split(",")
    if (parent.get("sync")!="current" or parent.get("limited") or data.get("rangeReview")
            or parent.get("importlimit") not in MULTIPLE_IMPORTS
            or parent.get("importactive")!="1" or stages.count("status")!=1
            or "import" in stages or "prepared" not in stages or stages.count("readback")>=3):
        return False
    return range_progress(data,fresh=stages.count("prepared")==1 or data.get("polls")!=1)


def plan_range_review(parent,data):
    """Record the one notification with this status save. Never advance the poll."""
    if data.get("rangeReview") or parent.get("sync")!="current" or parent.get("limited"):
        return
    if overlap_notice(data):
        # A first poll can already wake the coordinator for an overlap
        # probe. If the event was too early, a later fresh one can qualify.
        if data.get("protectNumbers"):
            data["rangeReview"]="overlap"
        return
    if range_notice(parent,data):
        data["rangeReview"]="direct"
        return 30
    # Two status workers may finish together while both still see a peer.
    # Only the leased parent can later establish that exactly one remains.
    if (data.get("polls")==1 and parent.get("importactive") in MULTIPLE_IMPORTS
            and parent.get("importlimit") in MULTIPLE_IMPORTS
            and range_progress(data,fresh=True)):
        data["rangeReview"]="pending"


def consume(stage,body):
    try:
        _consume(stage, body)
    except (job_control.Stopping, job_control.Unavailable, job_control.Conflict):
        # A stale queue delivery must not become a fresh admission. The
        # dispatcher and durable stage own recovery after a blocked decision.
        return


def _consume(stage,body):
    from job_worker import clients,control_properties
    import selection_scope
    parent,key=(str(UUID(v)) for v in body.decode().split("/"))
    with clients(stage=stage) as (blobs,credential):
        blob=store.record(blobs,parent,key)
        with store.locked(blob) as lock:
            if not lock:
                return
            lease_guard,save=lock
            data=store.read(blob)
            if data["step"]!=stage or data["due"]>time():
                return
            polls=data.get("polls",0)
            first_poll=stage=="status" and not polls
            state=job_control.control_state(control_properties(blobs,blobs.get_container_client("spmove-job-"+parent)).metadata)
            if (state.get("job")!=parent or state.get("phase")!="preparing" or state.get("kind")!="library"
                    or state.get("sync") not in ("current","changes","history")):
                return
            gate=job_gate.Gate(blobs,state,pipeline=True)
            service=data["local"]["package"].get("import",{})
            if gate.value["status"] in job_control.DRAINING:
                from job_stop import admitted_stage
                if not admitted_stage(stage,service,parent,key):
                    return
                gate.settling=True
            elif gate.value["status"]!="open":
                return
            elif selection_scope.paused(blobs,state):
                return
            if selection_scope.selected(state) and state["versionmode"]!=data["local"]["sync"]["mode"]:
                raise ImportFailure("InvalidSelection")
            def guard():
                lease_guard()
                if stage in ("download","package"):
                    gate.check()
            guard.job_gate=gate
            state=dict(state,versionmode=data["local"]["sync"]["mode"],parallel="6")
            job=LibraryJob(state,blobs,credential)
            selection_scope.load(job)
            if not bound(job,data,key):
                raise ImportFailure("PackageIdentityMismatch")
            if gate.settling:
                from job_stop import current_assignment
                if not current_assignment(job,data,job.progress()):
                    return
            if selection_scope.selected(state) or "destfolder" in state:
                selection_scope.assignment(job,data,job.progress())
            owner=json.loads(blobs.get_blob_client("jobs",claim_key(state)).download_blob().readall())
            if owner.get("job")!=parent:
                return
            if stage == "import" and service and not data.get("submittedAt") and service.get("job") == key:
                gate.abandon_unsent(service)
            pressure=SharedPressure(job)
            pressure.downloading=stage=="download"
            pressure.preparing=stage=="package" and state.get("sync")=="current"
            pressure.publishing=stage=="verify" and state.get("sync")=="current"
            pressure.admitting=(stage=="import" and state.get("sync")=="current"
                                and data["local"]["package"].get("import",{}).get("phase")=="preparing")
            guard.pressure=pressure
            if stage=="verify":
                guard.verify_credential=credential
            job.guard=guard
            def checkpoint(_):
                if not pressure.publishing:
                    return save(data)
                # Count existing publication writes only. The next normal
                # stage save persists the last elapsed duration.
                with timed(data["local"]["sync"].setdefault("timing",{}),"verifycheckpoint"):
                    save(data)
                data["publicationSaves"]=data.get("publicationSaves",0)+1
            job.checkpoint=checkpoint
            hard_until=until=store.deadline(job)
            if stage=="download" and until<=time():
                until=max(until,store.download_pause(job))
            if stage in ("package","status") and state.get("sync")=="current" and until<=time():
                until=max(until,store.deadline(job,"service-pressure"))
            if (pressure.publishing or pressure.admitting) and until<=time():
                until=max(until,store.deadline(job,"publication-pressure"))
            now=time()
            delay=publication_delay(state,data,hard_until,now) if pressure.publishing and until<=now else 0
            if (pressure.publishing and hard_until and until<=now
                    and (data.get("limited") or data.get("error")=="SharedBackoff")):
                from pipeline_buffer import import_outcomes,published_count
                data["publicationFloor"]=published_count(import_outcomes(data["local"]))
            if until>now:
                data["due"]=until
            elif delay:
                # The shared pause expired. Only this publisher waits, leaving
                # status, import and download subject to their own normal gates.
                data.pop("limited",None)
                data.update(error="",publicationRamp=delay,due=hard_until+delay)
            else:
                # Publish expiry before a long download or verification starts.
                # Otherwise the coordinator keeps seeing the old rejection
                # until the very last member finishes. Keep the retry count.
                if hard_until and (data.pop("limited",None) or data.get("error")=="SharedBackoff"):
                    data["error"]=""
                    save(data)
                set_parallel(job,data,pressure,hard_until,until)
                if stage=="download" and "downloadPausedAt" in data:
                    record_resume(data,time())
                try:
                    if stage in ("download", "package", "import"):
                        gate.check(force=True)
                    if stage in ("import", "verify") and "destfolder" in state:
                        from destination_location import verify_job
                        verify_job(job)
                    if stage=="verify" and state.get("sync")=="current":
                        from graph_metadata import DestinationReads, SourceReads
                        pressure.destination_reads=DestinationReads()
                        pressure.source_reads=SourceReads()
                        state_import=data["local"]["package"].get("import",{})
                        if (state_import.get("phase")=="imported" and state_import.get("importid")
                                and state_import.get("trustImport") is True and not state_import.get("partial")):
                            guard.publication_evidence=dict(package=key,records={})
                        try:
                            step,delay=pipeline_steps.advance(job,data,save)
                        finally:
                            vars(guard).pop("publication_evidence",None)
                            pressure.source_reads.close()
                            pressure.destination_reads.close()
                    else:
                        step,delay=pipeline_steps.advance(job,data,save)
                    data.update(step=step,due=time()+delay,attempts=0,error="")
                    if stage==step=="download":
                        data["downloadPauses"]=data.get("downloadPauses",0)+1
                        data["downloadPausedAt"]=time()
                    if stage==step=="verify" and pressure.publish_until:
                        data["publicationPauses"]=data.get("publicationPauses",0)+1
                    data.pop("limited",None)
                    if source_warning(stage,pressure):
                        # Stop new bulk reads. Allow a finished download to move
                        # on and let already prepared packages use the target.
                        if not pressure.advisory_until:
                            store.throttle(job,60,"download-pressure")
                    elif ((pressure.low or pressure.status) and not admitted_service_warning(job,data,pressure)
                            and not prepared_service_warning(job,data,pressure)
                            and not publication_warning(stage,pressure,
                                step=="status" and bool(data["local"]["package"].get("import",{}).get("importid")))):
                        data["limited"]="quota"
                        data["due"]=max(data["due"],store.throttle(job,max(60,pressure.delay)))
                except (ResourceModifiedError, job_control.Stopping, job_control.Unavailable, job_control.Conflict):
                    raise
                except Exception as error:
                    retry(job,data,error,pressure)
            if pressure.signals:
                counts=data.setdefault("pressurecounts",{})
                for key_name,count in pressure.signals.items():
                    label=stage+"-"+key_name
                    counts[label]=counts.get(label,0)+count
                for category,sample in pressure.minimum.items():
                    remember_minimum(data.setdefault("quotaMinimum",{}),stage+"-"+category,sample)
            review=None
            if (stage==data["step"]=="status" and data.get("polls")==polls+1
                    and not pressure.status and not pressure.low):
                review=plan_range_review(state,data)
            store.expect_delivery(data)
            save(data)
            if data["step"] in ("done","staged"):
                gate.release(key)
            if not gate.settling and gate.refresh()["status"]!="open":
                store.send(credential,parent)
                return
        if data["step"] in store.STAGES:
            store.send(credential,parent,key,data["step"],data["due"]-time())
        # A marked first service observation can make a bounded overlap
        # eligible. The coordinator must check the live publication backlog.
        if (data["step"] not in store.STAGES or (stage,data["step"]) in (("download","package"),("import","status"))
                or (first_poll and data["step"]=="status" and overlap_notice(data))):
            store.send(credential,parent)
        elif review and not gate.settling:
            # Only the parent ID. Never shorten the polling delay or use
            # this stale view to grant capacity, allocate a folder or post an import.
            store.send(credential,parent,delay=review)
