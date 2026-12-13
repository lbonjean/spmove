"""Use the validated first response for later ranges of the same source file."""
from http.client import HTTPSConnection, HTTPException
import re
from time import monotonic
from urllib.error import HTTPError, URLError


class RangeConnection:
    def __init__(self, source, url, host, context):
        if not re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com",host):
            raise ValueError("Unexpected content host")
        self.source=source
        self.url=url
        self.host=host
        self.context=context
        self.pressure=getattr(source,"pressure",None)
        self.direct=0
        self.reused=0
        self.path=None
        self.connection=None
        self.expiry=0

    def close(self):
        self.path=None
        if self.connection:
            self.connection.close()
            self.connection=None

    def open(self,url,*,interval):
        start,end=interval
        if url!=self.url or type(start) is not int or type(end) is not int or not 0<=start<=end:
            raise ValueError("Invalid source interval")
        if self.path is None or not start or monotonic()>=self.expiry:
            self.close()
            # SourceGraph validates the assigned drive, file and HTTPS redirect.
            response=self.source.open(url,interval=interval)
            location=getattr(response,"url",None)
            prefix="https://"+self.host
            if (response.status==206 and isinstance(location,str) and location.startswith(prefix+"/")
                    and len(location)<=16384 and location.isascii()
                    and not any(ord(c)<=32 or ord(c)==127 for c in location)):
                path=location[len(prefix):]
                route,_,query=path.partition("?")
                if (re.fullmatch(r"(?:/[\w.~-]+)*/_layouts/15/download\.aspx",route,re.IGNORECASE)
                        and not any(p in (".","..") for p in route.split("/"))
                        and query and "#" not in query and "\\" not in query):
                    self.path=path
                    self.expiry=monotonic()+90
            return response
        if self.pressure:
            self.pressure.check()
        if self.connection is None:
            self.connection=HTTPSConnection(self.host,timeout=90,context=self.context)
        elif self.connection.sock is not None:
            self.reused+=1
        try:
            # This connection never receives the Graph token, even on a redirect.
            from source_inventory import TRANSFER_AGENT
            self.connection.request("GET",self.path,headers={"Range":f"bytes={start}-{end}","User-Agent":TRANSFER_AGENT})
            response=self.connection.getresponse()
        except (ConnectionResetError,BrokenPipeError):
            self.close()
            from source_ranges import HeaderDisconnect
            raise HeaderDisconnect("direct") from None
        except (HTTPException,OSError,ValueError):
            self.close()
            raise URLError("Interrupted content range") from None
        if self.pressure:
            self.pressure.observe(response.status,response.headers,"source-content")
        if response.status>=400:
            delay=str(response.headers.get("Retry-After",""))
            safe={"Retry-After":delay} if delay.isdecimal() and len(delay)<=6 else {}
            response.close()
            self.close()
            raise HTTPError(self.url,response.status,"Content range failed",safe,None)
        self.direct+=1
        # stream() requires the exact 206, offsets, total and byte count.
        # An unexpected redirect cannot resolve to another request here.
        return response
