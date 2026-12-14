"""One concurrency budget per leased direct copy. No cross-job state."""
from threading import Lock
from time import time
from urllib.error import HTTPError


RECOVERY_SECONDS=300


class LocalBackoff(HTTPError):
    """Local admission check. No remote request was sent."""


def advisory_delay(headers):
    reset=str((headers or {}).get("RateLimit-Reset",""))
    if reset.isdecimal() and len(reset)<=3 and int(reset)<=300:
        return max(5,int(reset)+1)
    return 60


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
        self.minimum = {}
        self.source_yield_until=0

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
            if category not in ("source-info","source-content","destination-info","destination-absent","destination-content",
                                "destination-write","destination-sharepoint"):
                category="other"
            code=str(status) if status in (429,503) else "low"
            key=category+"-"+code
            self.signals[key]=self.signals.get(key,0)+1
            if code=="low" and len(limit)<=10 and len(remaining)<=10:
                # Only the lowest reported fraction per category. Never keep
                # request headers, cookies, redirect locations or identities.
                reset = str(headers.get("RateLimit-Reset",""))
                sample = [int(remaining),int(limit),int(reset) if len(reset)<=5 and reset.isdecimal() else None]
                remember_minimum(self.minimum,category,sample)
                if status==200 and category=="source-info" and sample[0]*10<=sample[1]:
                    # The last tenth can run out even with a single reader.
                    # This local deadline uses only the current quota window.
                    self.source_yield_until=max(self.source_yield_until,time()+advisory_delay(headers))
            return key

    def check(self,*,force=False):
        if self.status:
            raise LocalBackoff("https://graph.microsoft.com",self.status,"Backoff",
                            {"Retry-After":str(self.delay)},None)


def remember_minimum(samples,category,value):
    prior = samples.get(category)
    if not prior or value[0]*prior[1] < prior[0]*value[1]:
        samples[category]=value


class CoordinatorPressure(Pressure):
    """Keep a low source read budget separate from target admission."""
    def __init__(self,job):
        super().__init__()
        self.job=job
        self.notice_lock=Lock()
        self.advisory_until=0
        self.source_only=True
        self.publish_until=0
        self.target_only=True

    @property
    def download_only(self):
        return bool(self.source_only and self.advisory_until and not self.status)

    @property
    def destination_only(self):
        return bool(self.target_only and self.publish_until and not self.status)

    def observe(self,status,headers,category="other"):
        signal=super().observe(status,headers,category)
        if not signal:
            return
        from time import time
        from pipeline_store import throttle
        with self.notice_lock:
            if ((status==200 and signal in ("source-info-low","source-content-low"))
                    or (status==206 and signal=="source-content-low")):
                self.target_only=False
                if self.advisory_until<=time():
                    self.advisory_until=throttle(self.job,advisory_delay(headers),"download-pressure")
                self.job.download_paused=True
            elif (((200<=status<300 and signal in ("destination-info-low","destination-write-low"))
                   or (status==404 and signal=="destination-absent-low"))
                    and vars(self.job).get("queue_coordinator") is True):
                self.source_only=False
                if self.publish_until<=time():
                    self.publish_until=throttle(self.job,advisory_delay(headers),"publication-pressure")
                self.job.destination_paused=True
            else:
                self.source_only=self.target_only=False
        return signal
