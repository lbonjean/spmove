"""Service intervals and bounded receipt details from the existing progress poll."""
from datetime import datetime, timedelta
import json
import re
from time import time
from uuid import UUID
from transfer_limits import MAXIMUM


HOUR = 3_600_000
EVENTS = ("pending","JobQueued","JobStart","JobProgress","JobWarning","JobError","JobPostponed")
OBSERVED = (*EVENTS[1:],"JobEnd")
LONG_WAIT_SECONDS = 15*60


TERMS = ("throttl", "timeout", "timed out", "duplicate", "already exists", "conflict", "locked",
         "checked out", "permission", "access denied", "virus", "malware", "invalid", "corrupt",
         "checksum", "hash", "decrypt", "size", "not found", "missing", "user", "author", "field",
         "mapping", "metadata", "version", "list item", "unique", "url", "path", "length", "quota",
         "blob", "storage", "internal", "unexpected", "retry", "temporary", "unavailable", "failed to download")


def notice(clock,job_id,issues,ended):
    """Keep only bounded categories from the already fetched service events."""
    clock["issue"]=True
    counts=clock.setdefault("notices",{})
    if not ended:
        clock["earlyIssue"]=True
    for event in issues:
        if str(event.get("JobId","")).lower()!=job_id:
            label="unbound"
        elif event.get("Event")!="JobWarning":
            label="error"
        else:
            code=str(event.get("ErrorCode",event.get("WarningCode","")))
            code=code if re.fullmatch(r"-?[0-9]{1,10}",code) else "none"
            message=str(event.get("Message") or event.get("ErrorMessage") or "")[:1024].lower()
            message=re.sub(r"https?://\S+|\S+@\S+"," ",message)
            flags=[term.replace(" ","-") for term in TERMS+("schema","event receiver",
                   "content type","listitem","principal","lookup","destination","file","folder","parser",
                   "custom","ignored","default","not supported","skipped","manifest","timezone")
                   if term in message][:5]
            label="+".join(["warning",code,*flags])
        if label not in counts and len(counts)>=4:
            label="other"
        counts[label]=min(9999,counts.get(label,0)+1)


def bounded_counter(value, maximum):
    if isinstance(value,str) and 0<len(value)<=10 and value.isascii() and value.isdigit():
        value=int(value)
    if type(value) is int and 0<=value<=maximum:
        return value


def observe(clock, job_id, events, *, report=None):
    # SharePoint's documented Time field has no offset. Compare clocks from
    # this service only, never infer UTC or subtract the worker's local time.
    for event in events:
        name = event.get("Event")
        if name not in OBSERVED:
            continue
        stamp = event.get("Time")
        if not isinstance(stamp, str) or len(stamp) > 32:
            continue
        try:
            if str(UUID(str(event.get("JobId")))) != job_id:
                continue
            point = datetime.strptime(stamp, "%m/%d/%Y %H:%M:%S.%f").isoformat(timespec="milliseconds")
        except ValueError:
            continue
        if report is not None and point>report.get("stamp",""):
            # Use service time only to reject replay. The age shown to the
            # operator runs from receipt at this worker, even after empty polls.
            report.update(stamp=point,received=time(),event=name)
            report.pop("created",None)
            if name=="JobProgress":
                created=bounded_counter(event.get("FilesCreated"),249)
                if created is not None:
                    report["created"]=created
            for source,field,limit in (("TotalRetryCount","retries",10000),
                    ("WaitTimeOnSqlThrottlingMilliseconds","sqlWaitMs",31*86400000)):
                value=bounded_counter(event.get(source),limit)
                if value:
                    report[field]=max(report.get(field,0),value)
        if name not in ("JobQueued","JobStart","JobEnd"):
            continue
        # A replay of the same event is harmless. Avoid measuring a retry
        # or two distinct starts as one long period of continuous work.
        if clock.setdefault(name, point) != point or str(event.get("TotalRetryCount", "0")) != "0":
            clock["ambiguous"] = True
    points = [clock[key] for key in ("JobQueued", "JobStart", "JobEnd") if key in clock]
    if points != sorted(points):
        clock["ambiguous"] = True


def oldest(pending,now):
    """Elapsed time since acknowledgement, measured on the worker clock."""
    first=None
    delayed=0
    for data in pending:
        if data["step"]!="status":
            continue
        state=data["local"]["package"].get("import",{})
        submitted=data.get("submittedAt")
        if (state.get("phase")!="submitted" or not state.get("importid")
                or type(submitted) not in (int,float) or not 0<submitted<=now):
            return None
        if first is None or submitted<first[0]:
            first=(submitted,state.get("lastevent") or "pending",data)
        if now-submitted>=LONG_WAIT_SECONDS:
            delayed+=1
    if first and first[1] in EVENTS:
        result=[int(now-first[0]),first[1]]
        data=first[2]
        report=data.get("serviceReport",{})
        received=report.get("received")
        if (report.get("event")==first[1] and type(received) in (float,int)
                and first[0]<=received<=now and not data.get("pollFault")):
            result.extend([delayed,int(now-received)])
            work=data["local"]["package"]
            total=len(work.get("ids",[]))
            seen=report.get("created")
            if (first[1]=="JobProgress" and work["import"].get("versionmode")=="current"
                    and type(seen) is int and 0<=seen<=total<=249 and total>0):
                result.extend([seen,total])
        elif delayed>1:
            result.append(delayed)
        return result
    return None


def public_wait(metadata):
    try:
        record=json.loads(metadata.get("diagnostics","{}"))["importwait"]
        if not isinstance(record,list) or len(record) not in (2,3,4,6):
            return None
        seconds,event=record[:2]
        if type(seconds) is int and 0<=seconds<=31*86400 and event in EVENTS:
            result=dict(seconds=seconds,event=event)
            if len(record)>=3:
                count=record[2]
                stages=metadata.get("pipelinestages")
                submitted=stages.split(",").count("status") if isinstance(stages,str) else 0
                if type(count) is int and 2<=count<=submitted<=MAXIMUM["upload"] and seconds>=LONG_WAIT_SECONDS:
                    result["delayed"]=count
                if (len(record)>=4 and type(record[3]) is int and 0<=record[3]<=seconds
                        and 1<=submitted<=MAXIMUM["upload"] and event!="pending"):
                    result["sinceEvent"]=record[3]
                    if (len(record)==6 and event=="JobProgress" and all(type(v) is int for v in record[4:])
                            and 0<=record[4]<=record[5]<=249 and record[5]>0):
                        result.update(reportedFiles=record[4],packageFiles=record[5])
            return result
    except (ValueError,TypeError,KeyError):
        pass
    return None


def public_idle(metadata):
    """Consecutive samples with ready work but no known active submission."""
    try:
        value=json.loads(metadata.get("diagnostics","{}"))["importidle"]
        if (type(value) is int and 0<=value<=31*86400 and metadata.get("downloadsample")
                and metadata.get("importactive")=="0" and int(metadata.get("importwaiting","0"))>0
                and "prepared" in metadata.get("pipelinestages","").split(",")
                and not {"import","status","uncertain"}.intersection(metadata["pipelinestages"].split(","))):
            return value
    except (ValueError,TypeError,KeyError,AttributeError):
        pass
    return None


def idle_sample(previous,now):
    """Only join adjacent coordinator observations. Never bridge a missing sample."""
    elapsed=public_idle(previous)
    if elapsed is None:
        return 0
    try:
        delta=now-int(previous["downloadsample"])
    except (ValueError,TypeError):
        return 0
    return min(elapsed+delta,31*86400) if 0<=delta<=150 else 0


def milliseconds(value):
    # An arbitrary origin in the service's own clock, independent of host TZ.
    return (datetime.fromisoformat(value) - datetime(2000, 1, 1)) // timedelta(milliseconds=1)


def current_group(local, *, minimum, max_bytes):
    """Validate a complete current assignment without inferring its content type."""
    work=local.get("package",{})
    ids=work.get("ids",[])
    state=work.get("import",{})
    if (not minimum<=len(ids)<=249 or work.get("deferred") or work.get("historyStaging")
            or state.get("sync")!="current" or state.get("versionmode")!="current"
            or state.get("trustImport") is not True or state.get("partial") or state.get("error")):
        return False
    rows=local.get("batch",{}).get("documents",[])
    if ([row.get("id") for row in rows]!=ids or any(row.get("omission")
            or len(row.get("versions",[]))!=1 for row in rows)):
        return False
    sizes=[row["versions"][0].get("bytes") for row in rows]
    return all(type(size) is int and size>=0 for size in sizes) and sum(sizes)<=max_bytes


def mail_group(local, *, minimum=228, timing_only=False):
    """Only compare large, intact mail groups on the direct current path."""
    if not current_group(local,minimum=minimum,max_bytes=60_000_000):
        return False
    rows=local["batch"]["documents"]
    count=sum(row.get("path","").casefold().endswith(".eml") for row in rows)
    return 100*count>=(75 if timing_only else 80)*len(rows)


def remember_mail(cursor,data):
    """Record one observation when the coordinator merges a completed package."""
    clock=data.get("serviceClock",{})
    report=data.get("serviceReport",{})
    received=data.get("terminalObservedAt")
    now=time()
    if (data["step"]!="done" or not data.get("protectNumbers") or data.get("overlapProbe")
            or data.get("error") or data.get("limited") or data.get("pollFault")
            or clock.get("ambiguous") or report.get("retries") or report.get("sqlWaitMs")
            or (clock.get("issue") and clock.get("notices")!={"warning+none":1})
            or type(received) not in (int,float) or not now-3600<received<=now):
        return
    local=data["local"]
    work=local["package"]
    state=work.get("import",{})
    if (state.get("phase")!="verified" or not state.get("importid") or not mail_group(local)
            or len(local["outcomes"])!=len(work["ids"])
            or any(o.get("outcome")!="created" or o.get("previous")
                   or o.get("contentverified")!="metadata" for o in local["outcomes"].values())):
        return
    try:
        queued,start,end=[milliseconds(clock[key]) for key in ("JobQueued","JobStart","JobEnd")]
    except (ValueError,TypeError,KeyError,OverflowError):
        return
    if not queued<=start<end:
        return
    # Compare service timestamps with each other only. Age observations
    # separately on the coordinator clock. Keep no item paths or names.
    recent=cursor.get("mailDurations")
    if (not isinstance(recent,dict) or len(recent)>8
            or any(not isinstance(value,list) or len(value)!=2 or type(value[0]) not in (int,float)
                   or type(value[1]) is not int for value in recent.values())):
        recent=cursor["mailDurations"]={}
    recent[data["key"]]=[received,end-queued]
    if len(recent)>8:
        del recent[min(recent,key=lambda k:recent[k][0])]


def mail_poll_delay(cursor,now,*,mixed=False):
    """Choose the first delivery from recent completed service intervals."""
    samples=cursor.get("mailDurations",{})
    if not isinstance(samples,dict) or len(samples)!=8:
        return 68
    durations=[]
    for pair in samples.values():
        if (not isinstance(pair,list) or len(pair)!=2 or type(pair[0]) not in (int,float)
                or not now-3600<pair[0]<=now or type(pair[1]) is not int or pair[1]<=0):
            return 68
        durations.append(pair[1])
    # A group near the first delivery can otherwise wait for another full
    # minute. Preserve the regular schedule for consistently short imports.
    ordered=sorted(durations)
    if (ordered[3]>=64_000 and 68_000<=ordered[6]<=88_000 and ordered[7]<=100_000):
        # A narrowly clustered recent mail window can finish earlier. Mixed
        # groups do not provide comparable evidence for this shorter delay.
        if not mixed and ordered[6]<=74_000 and ordered[7]<=82_000:
            return 74
        return 82
    if mixed or sum(68_000<=value<=100_000 for value in durations)<5:
        return 68
    # Leave the longer delay in place when completion times vary widely.
    if max(durations)<=95_000 and sum(value<=82_000 for value in durations)>=7:
        return 82
    return 95


def record(cursor, states):
    """Union completed service intervals. Replaying a checkpoint adds no time."""
    intervals = []
    for data in states:
        clock = data.get("serviceClock")
        if not clock or clock.get("ambiguous") or data["step"] not in ("readback", "verify", "done", "staged"):
            continue
        try:
            start, end = milliseconds(clock["JobStart"]), milliseconds(clock["JobEnd"])
        except (KeyError, ValueError, TypeError):
            continue
        if start < end:
            intervals.append([start, end])
    if not intervals:
        return
    window = cursor.setdefault("serviceWindow", {})
    intervals.extend(window.get("ranges", []))
    intervals.sort()
    first = min(window.get("first", intervals[0][0]), intervals[0][0])
    cutoff = max(end for _, end in intervals) - HOUR
    merged = []
    for start, end in intervals:
        if end <= cutoff:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([max(start, cutoff), end])
    # Suppress the metric until any discarded range has aged out.
    if len(merged) > 256:
        window["discarded"] = merged[-257][1]
    window.update(first=first, ranges=merged[-256:])


def hour(cursor):
    window = cursor.get("serviceWindow", {})
    ranges = window.get("ranges")
    if not ranges:
        return None
    previous = ranges[-1][1] - HOUR
    if previous < max(window["first"], window.get("discarded", window["first"])):
        return None
    busy = gap = 0
    for start, end in ranges:
        busy += end - start
        gap = max(gap, start - previous)
        previous = end
    return [busy // 1000, (gap + 999) // 1000]


def public_hour(metadata):
    try:
        busy, gap = json.loads(metadata.get("diagnostics", "{}"))["servicehour"]
        if type(busy) is int and type(gap) is int and min(busy, gap) >= 0 and busy + gap <= 3600:
            return dict(confirmed=busy, longestGap=gap)
    except (ValueError, KeyError, TypeError):
        pass
    return None
