"""Private package records and delayed notifications. Only UUIDs cross queues."""
from contextlib import contextmanager
import gzip
import json
import math
import os
from threading import Event, Thread
from time import time
from uuid import UUID

from azure.core import MatchConditions
from azure.core.exceptions import HttpResponseError, ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
from azure.storage.queue import QueueClient, TextBase64EncodePolicy

STAGES = ("download","package","import","status","verify")
DELIVERY_GRACE = 12


def send(credential,parent,key=None,stage=None,delay=0):
    message = str(UUID(parent))
    queue = "work"
    if key is not None:
        if stage not in STAGES:
            raise ValueError("Invalid pipeline stage")
        queue = "copy-"+stage
        message += "/"+str(UUID(key))
    account = os.environ["AzureWebJobsStorage__accountName"]
    with QueueClient(f"https://{account}.queue.core.windows.net",queue,credential=credential,
                     message_encode_policy=TextBase64EncodePolicy()) as client:
        client.send_message(message,visibility_timeout=max(0,math.ceil(delay)))


def record(blobs,parent,key):
    return blobs.get_blob_client("jobs",f"{UUID(parent)}/pipeline/{UUID(key)}.json.gz")


def encoded(data):
    return gzip.compress(json.dumps(data,separators=(",",":")).encode(),compresslevel=1,mtime=0)


def expect_delivery(data):
    """Piggyback on an existing child write. This is not a send acknowledgement."""
    data.pop("delivery",None)
    if data["step"] not in STAGES:
        return
    member=next(iter(data["local"].get("outcomes",{}).values()),{}).get("import",{})
    if member.get("sync")=="current" and member.get("trustImport") is True:
        data["delivery"]=[data["step"],data["due"],max(time(),data["due"])]


def delivery_pending(data):
    hint=data.get("delivery")
    return (isinstance(hint,list) and len(hint)==3 and hint[0]==data["step"]
            and hint[1]==data.get("due") and type(hint[2]) in (int,float)
            and 0<=time()-hint[2]<DELIVERY_GRACE)


def read(blob,*,busy=None):
    download=blob.download_blob()
    data=json.loads(gzip.decompress(download.readall()))
    if busy is not None:
        # Advisory only on previously saved records. New assignments and
        # transitions in this pass still get their first notice immediately.
        lease=getattr(getattr(download,"properties",None),"lease",None)
        if getattr(lease,"status",None)=="locked" or delivery_pending(data):
            busy.add((data["key"],data["step"]))
    return data


@contextmanager
def locked(blob):
    try:
        lease = blob.acquire_lease(lease_duration=60)
    except HttpResponseError as error:
        if error.error_code != "LeaseAlreadyPresent":
            raise
        yield None
        return
    done,lost = Event(),Event()
    def renew():
        while not done.wait(20):
            try:
                lease.renew()
            except Exception:
                lost.set()
                return
    def guard():
        if lost.is_set():
            raise ResourceModifiedError("Package lease lost")
    def save(data):
        guard()
        blob.upload_blob(encoded(data),overwrite=True,lease=lease)
    thread=Thread(target=renew,daemon=True)
    thread.start()
    try:
        yield guard,save
    finally:
        done.set()
        thread.join()
        if not lost.is_set():
            lease.release()


def shared(job,name):
    return job.blobs.get_blob_client("jobs",f"{UUID(job.job)}/pipeline/{name}.json")


def change(blob,update):
    """CAS shared counters across independently leased packages."""
    for _ in range(12):
        try:
            previous=blob.download_blob()
            data=json.loads(previous.readall())
            options=dict(overwrite=True,etag=previous.properties.etag,match_condition=MatchConditions.IfNotModified)
        except ResourceNotFoundError:
            data={}
            options=dict(overwrite=False)
        result=update(data)
        try:
            blob.upload_blob(json.dumps(data).encode(),**options)
            return result
        except (ResourceExistsError,ResourceModifiedError):
            continue
    raise ResourceModifiedError("Pipeline counter busy")


def reserve(job,minimum,count,folder_id=None,*,gap=0):
    def allocate(data):
        start=max(data.get("next",0),minimum,int(folder_id)+1 if folder_id is not None else 0)
        if gap:
            from pipeline_buffer import MAX_PACKAGES
            if gap!=MAX_PACKAGES or not 64<=count<=249 or start+gap+count-1>2147483647:
                raise ValueError("Invalid trial list number range")
            start+=gap
        data["next"]=start+count
        # The staging folder can disappear before a peer reports JobEnd.
        # Record its actual list ID in the existing CAS, without an extra write.
        if folder_id is not None:
            data["folders"]=(data.get("folders",[])+[int(folder_id)])[-64:]
        return start
    return change(shared(job,"numbers"),allocate)


def throttle(job,seconds,scope="pressure"):
    def extend(data):
        data["until"]=max(data.get("until",0),time()+seconds)
        return data["until"]
    return change(shared(job,scope),extend)


def deadline(job,scope="pressure"):
    try:
        return json.loads(shared(job,scope).download_blob().readall())["until"]
    except ResourceNotFoundError:
        return 0


def download_pause(job):
    return deadline(job,"download-pressure")


def download_depth(credential):
    """Sample once per coordinator report. Telemetry must never fail a copy."""
    from azure.core.exceptions import AzureError
    account=os.environ.get("AzureWebJobsStorage__accountName")
    if account:
        try:
            with QueueClient(f"https://{account}.queue.core.windows.net","copy-download",
                             credential=credential,retry_total=0,connection_timeout=2,read_timeout=3) as client:
                return client.get_queue_properties().approximate_message_count
        except (AzureError,OSError,ValueError):
            pass
    return None
