"""Bound long current-file reads. The caller still checks the final source ETag."""
from http.client import IncompleteRead
from urllib.error import HTTPError


MIB=1024*1024
MIN_SIZE=96*MIB
SPAN=64*MIB
MAX_REQUESTS=16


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
    """Use bounded parts and at most one continuation per file before commit."""
    unit=4*MIB
    span=max(SPAN,((size+MAX_REQUESTS*unit-1)//(MAX_REQUESTS*unit))*unit)
    offset=0
    parts=0
    last=-1
    resumed=False
    ranged=size>=MIN_SIZE
    def mismatch(reason):
        return RevisionSizeMismatch(before_content=False,observation=dict(
            reason=reason,received=offset,expected=size,complete=parts))

    while offset<size:
        blocks.guard()
        if offset>last:
            last=min(offset+span,size)-1 if ranged else size-1
        # Ask Graph for a fresh redirect. Only the redirected request carries
        # Range. No signed address survives in the inventory or checkpoint.
        try:
            if ranged or offset:
                response=graph.open(url,interval=(offset,last))
            else:
                response=graph.open(url)
        except ConnectionResetError:
            # RemoteDisconnected before the response headers used to
            # restart the entire package, including every completed part.
            if resumed or getattr(getattr(graph,"pressure",None),"low",False):
                raise mismatch("disconnected") from None
            resumed=True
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
            elif response.status==200 and offset==0 and (not ranged or not resumed) and "Content-Range" not in headers:
                # The provider may ignore the initial range and send the
                # entire file. Accept that response only at its full length.
                last=size-1
            else:
                raise mismatch("status")
            if "Content-Length" in headers and headers["Content-Length"]!=str(last-offset+1):
                raise mismatch("length")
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
            if resumed or getattr(getattr(graph,"pressure",None),"low",False):
                raise mismatch("short")
            resumed=True
            continue
        parts+=1
    blocks.source_resumed=resumed
    return parts+int(resumed)
