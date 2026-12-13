"""One concurrency budget per leased direct copy. No cross-job state."""
from threading import Lock
from urllib.error import HTTPError


class LocalBackoff(HTTPError):
    """Local admission check. No remote request was sent."""


def width(state):
    if state.get("sync") != "current":
        return 4
    return max(1,min(10,int(state.get("parallel","4"))))


def choose(state):
    n = width(state)
    done = int(state.get("created","0"))
    if not state.get("parallel") and not state.get("limited"):
        n = 6
    elif not state.get("limited") and done-int(state.get("windowstart","0")) >= 96:
        n = min(10,n+2)
    return dict(parallel=str(n),windowstart=str(done)) if str(n)!=state.get("parallel") else {}


class Pressure:
    def __init__(self):
        self.lock = Lock()
        self.status = 0
        self.delay = 0
        self.low = False
        self.signals = {}

    def observe(self, status, headers, category="other"):
        headers = headers or {}
        with self.lock:
            if status in (429,503):
                self.status = status
                delay = headers.get("Retry-After","")
                self.delay = max(self.delay,int(delay) if str(delay).isdecimal() else 0)
            limit = str(headers.get("RateLimit-Limit","")).split(";")[0]
            remaining = str(headers.get("RateLimit-Remaining",""))
            if remaining.isdecimal() and limit.isdecimal() and int(limit)>0 and int(remaining)*5<=int(limit):
                self.low = True
            elif status not in (429,503):
                return
            if category not in ("source-info","source-content","destination-info","destination-content",
                                "destination-write","destination-sharepoint"):
                category="other"
            code=str(status) if status in (429,503) else "low"
            key=category+"-"+code
            self.signals[key]=self.signals.get(key,0)+1
            return key

    def check(self):
        if self.status:
            raise LocalBackoff("https://graph.microsoft.com",self.status,"Backoff",
                            {"Retry-After":str(self.delay)},None)
