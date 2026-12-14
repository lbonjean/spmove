"""Keep only service clock boundaries from the existing migration progress poll."""
from datetime import datetime, timedelta
import json
from uuid import UUID
from transfer_limits import MAXIMUM


def observe(clock, job_id, events):
    # SharePoint's documented Time field has no offset. Compare clocks from
    # this service only, never infer UTC or subtract the worker's local time.
    for event in events:
        name = event.get("Event")
        if name not in ("JobQueued", "JobStart", "JobEnd"):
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
        # A replay of the same event is harmless. Avoid measuring a retry
        # or two distinct starts as one long period of continuous work.
        if clock.setdefault(name, point) != point or str(event.get("TotalRetryCount", "0")) != "0":
            clock["ambiguous"] = True
    points = [clock[key] for key in ("JobQueued", "JobStart", "JobEnd") if key in clock]
    if points != sorted(points):
        clock["ambiguous"] = True


HOUR = 3_600_000
EVENTS = ("pending","JobQueued","JobStart","JobProgress","JobWarning","JobError")
LONG_WAIT_SECONDS = 15*60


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
            first=(submitted,state.get("lastevent") or "pending")
        if now-submitted>=LONG_WAIT_SECONDS:
            delayed+=1
    if first and first[1] in EVENTS:
        result=[int(now-first[0]),first[1]]
        if delayed>1:
            result.append(delayed)
        return result
    return None


def public_wait(metadata):
    try:
        record=json.loads(metadata.get("diagnostics","{}"))["importwait"]
        if not isinstance(record,list) or len(record) not in (2,3):
            return None
        seconds,event=record[:2]
        if type(seconds) is int and 0<=seconds<=31*86400 and event in EVENTS:
            result=dict(seconds=seconds,event=event)
            if len(record)==3:
                count=record[2]
                stages=metadata.get("pipelinestages")
                submitted=stages.split(",").count("status") if isinstance(stages,str) else 0
                if type(count) is int and 2<=count<=submitted<=MAXIMUM["upload"] and seconds>=LONG_WAIT_SECONDS:
                    result["delayed"]=count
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
