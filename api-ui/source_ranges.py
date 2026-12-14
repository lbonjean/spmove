"""Bound long current-file reads. The caller still checks the final source ETag."""
from http.client import IncompleteRead
from time import monotonic, sleep
from urllib.error import HTTPError


MIB=1024*1024
MIN_SIZE=96*MIB
SPAN=64*MIB
MAX_REQUESTS=16
MAX_CONTINUATIONS=6
RECOVERY_PARTS=4


class HeaderDisconnect(ConnectionResetError):
    """Keep only the fixed network hop, never the temporary location."""
    def __init__(self, hop):
        super().__init__("Interrupted source connection")
        self.hop=hop if hop in ("graph","site","direct") else "unknown"


class RevisionSizeMismatch(ValueError):
    """Keep the original classification while identifying the first divergent read."""

    def __init__(self, *, before_content, observation=None):
        super().__init__("Revision size changed or transfer was incomplete")
        self.observation = "version-list" if before_content else "content"
        self.transfer = observation


def open_small(graph,url,size):
    """Replace one connection lost before a small source body has started."""
    for attempt in range(2):
        try:
            return graph.open(url)
        except ConnectionResetError:
            if attempt or getattr(getattr(graph,"pressure",None),"low",False):
                raise RevisionSizeMismatch(before_content=False,observation=dict(
                    reason="disconnected",received=0,expected=size,complete=0)) from None


def stream(graph,url,size,blocks):
    """Keep contiguous bytes through isolated transport losses before commit."""
    unit=4*MIB
    span=max(SPAN,((size+MAX_REQUESTS*unit-1)//(MAX_REQUESTS*unit))*unit)
    delayed="source_start" in vars(blocks)
    offset=vars(blocks).get("source_start",0)
    used=vars(blocks).get("source_used",0)
    if type(offset) is not int or not 0<=offset<size or offset%unit:
        raise ValueError("Invalid source checkpoint")
    parts=0
    last=-1
    resumes=0
    last_resume=offset if delayed else None
    first_loss=None
    hop=None
    ranged=size>=MIN_SIZE
    # Several interrupted transfers completed one short range and stalled
    # when immediately returning to a full span. Keep the next few ranges
    # short, within the original request budget.
    initial=offset
    narrow=delayed and ranged and offset>0 and min(span,size-offset)>8*MIB
    if narrow:
        remaining=max(0,size-offset-RECOVERY_PARTS*8*MIB)
        scale=(MAX_REQUESTS-RECOVERY_PARTS)*unit
        span=max(span,((remaining+scale-1)//scale)*unit)
    started=monotonic()
    def mismatch(reason):
        proof=dict(reason=reason,received=offset,expected=size,complete=parts)
        if first_loss:
            proof.update(first=first_loss,last=hop,continuations=used+resumes)
        if delayed:
            proof["delayed"]=True
        return RevisionSizeMismatch(before_content=False,observation=proof)

    def reconnect(reason):
        nonlocal resumes,last_resume,first_loss
        if first_loss is None:
            # A later continuation can fail before the headers and mask a
            # completely different initial loss. Record no URL or response.
            now=monotonic()
            blocks.first_interruption=dict(hop=hop,received=offset,complete=parts,
                start=request_start,end=last,elapsedMs=round((now-started)*1000),
                requestMs=round((now-requested)*1000))
        first_loss=first_loss or hop
        # A long video may make substantial progress between network losses.
        # Never try a failing offset twice, spin or restart from zero.
        pressure=getattr(graph,"pressure",None)
        if (used+resumes>=MAX_CONTINUATIONS
                or (last_resume is not None and offset-last_resume<8*MIB)
                or getattr(pressure,"low",False) or getattr(pressure,"status",0)):
            raise mismatch(reason) from None
        resumes+=1
        last_resume=offset
        # Give the connection a brief recovery window on this reader only.
        # The next iteration rechecks the lease and shared backoff.
        from range_connection import RangeConnection
        if isinstance(graph,RangeConnection):
            graph.close()
        sleep(min(5,2.5*resumes))

    while offset<size:
        blocks.guard()
        if offset>last:
            width=8*MIB if narrow and parts<RECOVERY_PARTS else span
            last=min(offset+width,size)-1 if ranged else size-1
        # Only the redirected host receives the range. The first request
        # and a continuation after transport loss get fresh redirects.
        request_start=offset
        requested=monotonic()
        if narrow and offset==initial:
            blocks.recovery_window="requested"
        try:
            if ranged or offset:
                response=graph.open(url,interval=(offset,last))
            else:
                response=graph.open(url)
        except ConnectionResetError as error:
            # RemoteDisconnected before the response headers used to
            # restart the entire package, including every completed part.
            hop=error.hop if isinstance(error,HeaderDisconnect) else "unknown"
            reconnect("disconnected")
            continue
        except HTTPError as error:
            if error.code!=416:
                raise
            error.close()
            raise mismatch("unsatisfied") from None
        with response:
            headers=response.headers
            if headers.get("Content-Encoding","identity").lower()!="identity":
                raise mismatch("encoding")
            if response.status==206:
                if headers.get("Content-Range")!=f"bytes {offset}-{last}/{size}":
                    raise mismatch("range")
            elif response.status==200 and offset==0 and (not ranged or not resumes) and "Content-Range" not in headers:
                # The provider may ignore the initial range and send the
                # entire file. Accept that response only at its full length.
                last=size-1
            else:
                raise mismatch("status")
            if "Content-Length" in headers and headers["Content-Length"]!=str(last-offset+1):
                raise mismatch("length")
            if narrow and offset==initial:
                blocks.recovery_window="headers"
            while offset<=last:
                try:
                    chunk=response.read(min(MIB,last-offset+1))
                except (IncompleteRead,ConnectionResetError):
                    # Bytes not handed to staging are still missing.
                    break
                if not chunk:
                    break
                if len(chunk)>last-offset+1:
                    raise mismatch("extra")
                blocks.write(chunk)
                offset+=len(chunk)
            if offset>last:
                try:
                    if response.read(1):
                        raise mismatch("extra")
                except (IncompleteRead,ConnectionResetError):
                    raise mismatch("short") from None
        if offset<=last:
            # Keep the original end and all uncommitted blocks. A fresh
            # redirect must yield exactly the missing suffix as a 206.
            hop="body"
            reconnect("short")
            continue
        parts+=1
        if narrow and parts<=RECOVERY_PARTS:
            blocks.recovery_parts=parts
        if narrow and request_start==initial:
            blocks.recovery_window="complete"
    blocks.source_resumed=bool(resumes or delayed)
    blocks.source_continuations=used+resumes
    return parts+resumes
