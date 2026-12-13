"""Keep only service clock boundaries from the existing migration progress poll."""
from datetime import datetime
from uuid import UUID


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
