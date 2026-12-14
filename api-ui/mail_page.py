"""Compare matched interior pages of the initial large mail metadata query."""
from http.client import HTTPException
import json
from time import perf_counter_ns
import zlib

from copy_timing import add


PAGE_LIMIT=16*1024*1024


class PageReader:
    """Keep the original page order, request budget and complete-list validation."""
    def __init__(self,reader,work,pages):
        self.reader=reader
        self.totals=work.setdefault("mailPages",{})
        self.page=0
        # Skip setup and the short final page. Compare complete pairs only.
        self.end=1+2*((pages-2)//2)

    def metadata(self,url):
        self.page+=1
        if (not 2<=self.page<=self.end or self.totals.get("declined") or self.totals.get("invalid")):
            return self.reader.metadata(url)
        return self.reader.metadata(url,page_sample=(self.totals,self.page%2==0))


def request_headers(sample):
    return {"Accept-Encoding":"gzip"} if sample[1] else {}


def read_page(response,sample,started):
    """Keep only volume and timing. Reject truncation, tails and oversized expansions."""
    totals,requested=sample
    coding=(response.headers.get("Content-Encoding") or "identity").strip().lower()
    try:
        raw=response.read(PAGE_LIMIT+1)
        if len(raw)>PAGE_LIMIT or response.length:
            raise ValueError
        if coding=="gzip" and requested:
            decoder=zlib.decompressobj(wbits=31)
            body=decoder.decompress(raw,PAGE_LIMIT+1)
            if len(body)>PAGE_LIMIT or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                raise ValueError
        elif coding=="identity":
            body=raw
            if requested:
                totals["declined"]=True
        else:
            raise ValueError
        page=json.loads(body)
    except (ValueError,zlib.error,HTTPException):
        totals["invalid"]=True
        # The reader closes its socket. A later delivery uses the ordinary
        # metadata path without sending a second request in this attempt.
        raise HTTPException("Invalid Graph metadata page") from None
    elapsed=perf_counter_ns()-started
    if isinstance(page,dict) and isinstance(page.get("value"),list) and page.get("@odata.nextLink"):
        counts=totals.setdefault(coding,{})
        for key,value in (("pages",1),("items",len(page["value"])),("elapsed",elapsed),
                          ("wire",len(raw)),("decoded",len(body))):
            add(counts,key,value)
    return page
