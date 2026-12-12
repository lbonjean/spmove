"""Aggregate direct-copy durations on the existing checkpoint, without request logs."""
from contextlib import contextmanager
from time import perf_counter_ns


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
        self.active = int(state.get("activems","0"))
        previous = int(state.get("reportedms","0"))
        gap = max(0,self.utc-previous) if previous else 0
        self.totals = {
            "deliveries":str(int(state.get("deliveries","0"))+1),
            "gapms":str(int(state.get("gapms","0"))+gap),
            "importgapms":str(int(state.get("importgapms","0"))+
                               (gap if state.get("packagephase")=="submitted" else 0)),
        }

    def snapshot(self):
        # Base each report on the immutable counters at entry, even with repeated saves.
        elapsed = (perf_counter_ns()-self.start)//1_000_000
        return dict(self.totals,activems=str(self.active+elapsed),reportedms=str(self.utc+elapsed))
