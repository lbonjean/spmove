"""One fixed-origin Graph connection per inventory thread, closed after the page loop."""
from contextlib import contextmanager
from http.client import HTTPSConnection, HTTPException
import json
from threading import local
from urllib.error import HTTPError, URLError

from source_inventory import GRAPH, SourceGraph


class Reader:
    def __init__(self, source):
        self.source = source
        self.thread = local()
        self.connections = []

    def metadata(self, url):
        if not url.startswith(GRAPH + "/"):
            raise ValueError("Unexpected Graph URL")
        if not hasattr(self.thread, "connection"):
            self.thread.connection = HTTPSConnection("graph.microsoft.com", timeout=90)
            self.connections.append(self.thread.connection)
        connection = self.thread.connection
        pressure = getattr(self.source,"pressure",None)
        if pressure:
            pressure.check()
        try:
            connection.request("GET", url.removeprefix("https://graph.microsoft.com"),
                               headers={"Authorization": "Bearer " + self.source.token})
            with connection.getresponse() as response:
                if pressure:
                    pressure.observe(response.status,response.headers,getattr(self.source,"side","other")+"-info")
                if response.status != 200:
                    connection.close()
                    # Never follow redirects or expose response bodies in telemetry.
                    raise HTTPError(GRAPH, response.status, "Metadata read failed", response.headers, None)
                return json.loads(response.read())
        except HTTPError:
            raise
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
