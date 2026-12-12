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
