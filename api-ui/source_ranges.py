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


def stream(graph,url,size,blocks):
    """Use consecutive 4 MiB aligned ranges with a fixed maximum request count."""
    unit=4*MIB
    span=max(SPAN,((size+MAX_REQUESTS*unit-1)//(MAX_REQUESTS*unit))*unit)
    offset=0
    parts=0
    def mismatch(reason):
        return RevisionSizeMismatch(before_content=False,observation=dict(
            reason=reason,received=offset,expected=size,complete=parts))

    while offset<size:
        blocks.guard()
        last=min(offset+span,size)-1
        # Ask Graph for a fresh redirect. Only the redirected request carries
        # Range. No signed address survives in the inventory or checkpoint.
        try:
            response=graph.open(url,interval=(offset,last))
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
            elif response.status==200 and offset==0 and "Content-Range" not in headers:
                # The provider may ignore the initial range and send the
                # entire file. Accept that response only at its full length.
                last=size-1
            else:
                raise mismatch("status")
            if "Content-Length" in headers and headers["Content-Length"]!=str(last-offset+1):
                raise mismatch("length")
            try:
                while offset<=last:
                    chunk=response.read(min(MIB,last-offset+1))
                    if not chunk:
                        raise mismatch("short")
                    if len(chunk)>last-offset+1:
                        raise mismatch("extra")
                    blocks.write(chunk)
                    offset+=len(chunk)
                if response.read(1):
                    raise mismatch("extra")
            except IncompleteRead:
                raise mismatch("short") from None
        parts+=1
    return parts
