"""One fixed-origin Graph connection per inventory thread, closed after the page loop."""
from contextlib import contextmanager
from http.client import HTTPSConnection, HTTPException
import json
from threading import local
from time import monotonic,perf_counter_ns
from urllib.error import HTTPError, URLError

from source_inventory import GRAPH, MetadataConnectionLost, SourceGraph, TRANSFER_AGENT


class Reader:
    def __init__(self, source):
        self.source = source
        self.thread = local()
        self.connections = []

    def collection(self,url):
        from source_inventory import version_pages
        yield from version_pages(self,url)

    def metadata(self, url, *, page_totals=None):
        if not url.startswith(GRAPH + "/"):
            raise ValueError("Unexpected Graph URL")
        if not hasattr(self.thread, "connection"):
            self.thread.connection = HTTPSConnection("graph.microsoft.com", timeout=90)
            self.connections.append(self.thread.connection)
        connection = self.thread.connection
        # A long content stream can leave the separate metadata connection
        # idle for minutes before the mandatory post-download ETag check.
        if hasattr(self.thread,"last_read") and monotonic()-self.thread.last_read>=45:
            connection.close()
            del self.thread.last_read
        pressure = getattr(self.source,"pressure",None)
        if pressure:
            pressure.check()
        try:
            headers={"Authorization":"Bearer "+self.source.token, "User-Agent":TRANSFER_AGENT}
            if page_totals is not None:
                headers["Accept-Encoding"]="gzip"
                started=perf_counter_ns()
            connection.request("GET", url.removeprefix("https://graph.microsoft.com"),
                               headers=headers)
            with connection.getresponse() as response:
                if pressure:
                    pressure.observe(response.status,response.headers,getattr(self.source,"side","other")+"-info")
                if response.status != 200:
                    connection.close()
                    # Never follow redirects or expose response bodies in telemetry.
                    raise HTTPError(GRAPH, response.status, "Metadata read failed", response.headers, None)
                if page_totals is None:
                    result=json.loads(response.read())
                else:
                    from mail_page import read_page
                    result=read_page(response,page_totals,started)
                self.thread.last_read=monotonic()
                return result
        except HTTPError:
            raise
        except (ConnectionResetError,BrokenPipeError) as exc:
            connection.close()
            raise MetadataConnectionLost("Graph connection lost") from exc
        except (HTTPException, OSError) as exc:
            connection.close()
            raise URLError("Graph read interrupted") from exc


@contextmanager
def readers(source):
    if not isinstance(source, SourceGraph):
        yield source
        return
    reader = Reader(source)
    try:
        yield reader
    finally:
        for connection in reader.connections:
            connection.close()


class DriveReads:
    """Exclusive sockets shared across short-lived threads in one verify delivery."""

    def __init__(self):
        from queue import LifoQueue
        self.idle = LifoQueue(maxsize=3)

    def close(self):
        from queue import Empty
        while True:
            try:
                self.idle.get_nowait().close()
            except Empty:
                return

    def get(self, url, token, pressure, *, page_totals=None):
        from queue import Empty, Full
        if not url.startswith(GRAPH + "/drives/"):
            raise ValueError("Unexpected drive Graph URL")
        try:
            conn = self.idle.get_nowait()
        except Empty:
            conn = HTTPSConnection("graph.microsoft.com", timeout=60)
        reusable = False
        try:
            pressure.check()
            headers={"Authorization":"Bearer " + token, "Accept":"application/json","User-Agent":TRANSFER_AGENT}
            if page_totals is not None:
                if not page_totals.get("declined") and not page_totals.get("invalid"):
                    headers["Accept-Encoding"]="gzip"
                started=perf_counter_ns()
            conn.request("GET", url.removeprefix("https://graph.microsoft.com"),headers=headers)
            with conn.getresponse() as response:
                if response.status not in (200, 404):
                    raise HTTPError(GRAPH, response.status, "Metadata read failed", response.headers, None)
                if page_totals is not None and response.status==200:
                    from mail_page import read_page
                    pressure.observe(response.status,response.headers,self.category)
                    try:
                        page=read_page(response,page_totals,started)
                    except HTTPException:
                        # No partial listing, no socket reuse. The planner
                        # still has to check every candidate individually.
                        return None
                    reusable=not response.will_close
                    return page
                raw = response.read()
                reusable = not response.will_close
                if response.status == 404:
                    raise HTTPError(GRAPH, 404, "Metadata unavailable", response.headers, None)
                pressure.observe(response.status, response.headers, self.category)
                return json.loads(raw)
        except HTTPError:
            raise
        except (HTTPException, OSError):
            raise URLError("Drive metadata read interrupted") from None
        finally:
            if reusable:
                try:
                    self.idle.put_nowait(conn)
                except Full:
                    conn.close()
            else:
                conn.close()


class SourceReads(DriveReads):
    category = "source-info"

    def metadata(self, source, url):
        try:
            return self.get(url, source.token, source.pressure)
        except HTTPError as error:
            from copy_pressure import LocalBackoff
            if not isinstance(error,LocalBackoff):
                source.pressure.observe(error.code,error.headers,self.category)
            raise


class DestinationReads(DriveReads):
    category = "destination-info"

    def __init__(self):
        from threading import Lock
        super().__init__()
        self.drive_lock = Lock()
        self.drive = None

    def close(self):
        self.drive = None
        super().close()

    def validate(self, graph, credential, site, drive):
        """One successful membership lookup per delivery, identity and site/drive."""
        from source_inventory import validate_drive
        with self.drive_lock:
            if self.drive and self.drive[0] is credential and self.drive[1:] == (site, drive):
                graph._validated_drive = (site, drive)
                return
            validate_drive(graph, site, drive)
            self.drive = (credential, site, drive)
