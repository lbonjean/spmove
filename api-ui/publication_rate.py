"""One bounded minute series in the existing job checkpoint, independent of browser sessions."""
from base64 import b64decode, b64encode
from struct import Struct

# A maximum of 63 points, 1344 bytes including base64 encoding.
POINT = Struct(">IIQ")


def record(state, now):
    if not state.get("sync") or state.get("kind") != "library" or state.get("phase") not in ("preparing", "completed"):
        return
    docs = int(state.get("created") or 0) + int(state.get("updated") or 0)
    size = int(state.get("writtenbytes") or 0)
    previous = list(POINT.iter_unpack(b64decode(state.get("ratewindow", ""))))
    if previous and (now < previous[-1][0] or docs < previous[-1][1] or size < previous[-1][2]):
        previous.clear()
    points = [p for p in previous if now - p[0] <= 3720]
    if not points or now // 60 != points[-1][0] // 60:
        points.append((now, docs, size))
    state["ratewindow"] = b64encode(b"".join(POINT.pack(*p) for p in points)).decode()


def rates(state, now):
    if not state.get("ratestart"):
        return {}
    docs = int(state.get("created") or 0) + int(state.get("updated") or 0)
    size = int(state.get("writtenbytes") or 0)

    def average(start, count, volume):
        elapsed = now - start
        return dict(documents=(docs-count)*60/elapsed, gb=(size-volume)*3600/elapsed/1e9)

    result = {}
    start = int(state["ratestart"])
    if now > start:
        result["jobrate"] = average(start, 0, 0)
    for point in POINT.iter_unpack(b64decode(state.get("ratewindow", ""))):
        if 3600 <= now-point[0] <= 3720 and docs >= point[1] and size >= point[2]:
            result["hourrate"] = average(*point)
    return result
