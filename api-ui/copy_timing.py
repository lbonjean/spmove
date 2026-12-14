"""Aggregate direct-copy durations on the existing checkpoint, without request logs."""
from contextlib import contextmanager
import json
from time import perf_counter_ns


DELIVERY_TOTALS = ("activems", "reportedms", "deliveries", "gapms", "importgapms")


def add(stats,key,elapsed):
    if stats is not None:
        stats[key] = stats.get(key,0) + elapsed


@contextmanager
def timed(stats,key):
    start = perf_counter_ns()
    try:
        yield
    finally:
        add(stats,key,perf_counter_ns()-start)


def summary(cursor,section="timing"):
    # Durations are cumulative milliseconds. reused counts files. crypto measures thread CPU
    # inside stage/manifest. checkpoint time overlaps the business operations.
    return ",".join(f"{key}={value if key == 'reused' else value//1_000_000}" for key,value in sorted(cursor.get(section,{}).items()))


class Delivery:
    """Cumulative active time and gaps from the previous status save to lease acquisition."""
    def __init__(self,state):
        from time import time_ns
        self.start = perf_counter_ns()
        self.utc = time_ns()//1_000_000
        diagnostics = json.loads(state.get("diagnostics") or "{}")
        # A previous worker may have written a fresher top-level snapshot.
        totals = {k:int(state.get(k,diagnostics.get(k,"0"))) for k in DELIVERY_TOTALS}
        self.active = totals["activems"]
        previous = totals["reportedms"]
        gap = max(0,self.utc-previous) if previous else 0
        self.totals = {
            "deliveries":str(totals["deliveries"]+1),
            "gapms":str(totals["gapms"]+gap),
            "importgapms":str(totals["importgapms"]+
                               (gap if state.get("packagephase")=="submitted" else 0)),
        }

    def snapshot(self):
        # Base each report on the immutable counters at entry, even with repeated saves.
        elapsed = (perf_counter_ns()-self.start)//1_000_000
        return dict(self.totals,activems=str(self.active+elapsed),reportedms=str(self.utc+elapsed))
