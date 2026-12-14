"""Bound compressed metadata reads for dense mail folders on either side."""
from http.client import HTTPException
import json
from time import perf_counter_ns
import zlib

from copy_timing import add


PAGE_LIMIT=16*1024*1024


class PageReader:
    """Keep the original page order, request budget and complete-list validation."""
    def __init__(self,reader,work,stage,observation=None):
        self.reader=reader
        self.totals=work.setdefault(stage,{})
        self.observation=observation

    def metadata(self,url):
        if self.totals.get("declined") or self.totals.get("invalid"):
            page=self.reader.metadata(url)
        else:
            page=self.reader.metadata(url,page_totals=self.totals)
        if self.observation:
            self.observation.observe(page)
        return page


def large_listing(reader,work,stage,observation=None):
    """Only the fixed-origin Graph reader supports negotiated pages."""
    from graph_metadata import Reader
    return PageReader(reader,work,stage,observation) if type(reader) is Reader else reader


def read_page(response,totals,started):
    """Keep only volume and timing. Reject truncation, tails and oversized expansions."""
    coding=(response.headers.get("Content-Encoding") or "identity").strip().lower()
    try:
        raw=response.read(PAGE_LIMIT+1)
        if len(raw)>PAGE_LIMIT or response.length:
            raise ValueError
        if coding=="gzip":
            decoder=zlib.decompressobj(wbits=31)
            body=decoder.decompress(raw,PAGE_LIMIT+1)
            if len(body)>PAGE_LIMIT or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                raise ValueError
        elif coding=="identity":
            body=raw
            totals["declined"]=True
        else:
            raise ValueError
        page=json.loads(body)
    except (ValueError,zlib.error,HTTPException,RecursionError):
        totals["invalid"]=True
        # The reader closes its socket. A later delivery uses the ordinary
        # metadata path without sending a second request in this attempt.
        raise HTTPException("Invalid Graph metadata page") from None
    elapsed=perf_counter_ns()-started
    if isinstance(page,dict) and isinstance(page.get("value"),list):
        counts=totals.setdefault(coding,{})
        for key,value in (("pages",1),("items",len(page["value"])),("elapsed",elapsed),
                          ("wire",len(raw)),("decoded",len(body))):
            add(counts,key,value)
    return page
