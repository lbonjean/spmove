"""Short-lived, separate Graph and SharePoint sockets for small current files."""
from collections import Counter
from contextlib import contextmanager
from http.client import HTTPSConnection, HTTPException, RemoteDisconnected
from io import BytesIO
import re
from time import monotonic
from urllib.error import HTTPError, URLError
from copy_pressure import LocalBackoff
from listed_content import Listing
from source_inventory import GRAPH, SourceGraph, _client_context, segment

_ORDINARY = object()


class BufferedReader:
    """One reader per download thread. Only the Graph connection gets a bearer."""

    def __init__(self, source, host, allowed, listing, paused=None):
        self.source = source
        self.host = host
        self.allowed = allowed
        self.listing = listing
        self.paused = paused
        self.metadata = source.metadata
        self.collection = source.collection
        self._validated_drive = source._validated_drive
        self.sockets = {}
        self.counts = Counter()
        self.disabled = False

    def close(self):
        for connection, _ in self.sockets.values():
            connection.close()
        self.sockets.clear()

    def request(self, origin, path):
        pressure = self.source.pressure
        if pressure:
            pressure.check()
        from source_inventory import TRANSFER_AGENT
        headers = {"User-Agent":TRANSFER_AGENT}
        if origin == "graph.microsoft.com":
            headers["Authorization"] = "Bearer " + self.source.token
        elif origin != self.host:
            raise ValueError("Unexpected content origin")
        connection, last = self.sockets.pop(origin, (None, 0))
        if connection and monotonic() - last >= 20:
            connection.close()
            connection = None
        reused = connection is not None
        if not reused:
            connection = HTTPSConnection(origin, timeout=90, context=_client_context())
        try:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
        except (RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            connection.close()
            # Only replace an idle socket lost before receiving any response.
            if reused:
                self.counts["stale"] += 1
                return self.request(origin, path)
            raise URLError("Source connection closed") from None
        except (HTTPException, OSError, ValueError):
            connection.close()
            raise URLError("Source request interrupted") from None
        if reused:
            self.counts["graph" if origin=="graph.microsoft.com" else "site"] += 1
        return connection, response

    def receive(self, origin, path, size):
        connection, response = self.request(origin, path)
        try:
            with response:
                status = response.status
                redirect = origin == "graph.microsoft.com" and status == 302
                if self.source.pressure:
                    self.source.pressure.observe(status, response.headers, "source-content")
                if not redirect and status in (301, 302, 303, 307, 308):
                    return _ORDINARY
                if status != 200 and not redirect:
                    # Strip the request URL, response text and redirect headers.
                    safe = {k: response.headers[k] for k in ("Retry-After", "RateLimit-Reset")
                            if str(response.headers.get(k, "")).isdecimal()}
                    raise HTTPError(GRAPH, status, "Content read failed", safe, None)
                payload = response.read(65537 if redirect else size + 1)
                if not response.will_close and response.isclosed():
                    self.sockets[origin] = connection, monotonic()
                if redirect:
                    return response.headers.get("Location", "")
                return BytesIO(payload)
        except HTTPError:
            raise
        except (HTTPException, OSError, ValueError):
            raise URLError("Source transfer interrupted") from None
        finally:
            if origin not in self.sockets:
                connection.close()

    def ordinary(self, url):
        # Leave other Microsoft endpoints and redirect sequences to the
        # existing Graph opener. Only start from the original Graph URL.
        self.counts["ordinary"] += 1
        self.disabled = True
        self.close()
        return self.source.open(url)

    def open(self, url):
        if url not in self.allowed:
            raise ValueError("Unexpected buffered item")
        if self.paused and url in self.paused:
            # Only replace the byte stream. New version observations and
            # post-read ETag checks still run before private staging.
            if self.source.pressure:
                self.source.pressure.check()
            payload=self.paused.pop(url)
            self.counts["carried"]+=1
            return BytesIO(payload)
        if self.disabled:
            return self.source.open(url)
        size = self.allowed[url]
        path = self.listing.take(url)
        if path:
            result = self.receive(self.host, path, size)
            if result is not _ORDINARY:
                self.counts["listed"] += 1
                return result
            # Never follow a redirect from the temporary location.
        result = self.receive("graph.microsoft.com", url.removeprefix("https://graph.microsoft.com"), size)
        if result is _ORDINARY:
            return self.ordinary(url)
        if isinstance(result, BytesIO):
            self.counts["direct"] += 1
            return result
        # A fresh signed path is used for this file only. Never copy a Graph
        # header, forward a host redirect, or persist the temporary location.
        # Avoid putting a signed location in urllib.parse's URL cache.
        target = re.fullmatch(r"https://([a-z0-9.-]+)(/(?!/)[^#\\]*)",result,re.IGNORECASE)
        if (not target or not result.isascii()
                or any(ord(c) <= 32 or ord(c) == 127 for c in result)):
            raise ValueError("Invalid content redirect")
        if target[1].lower() != self.host:
            return self.ordinary(url)
        self.listing.observe(url,target[2])
        self.counts["redirected"] += 1
        content = self.receive(self.host, target[2], size)
        return self.ordinary(url) if content is _ORDINARY else content


@contextmanager
def readers(package, source, buffered, scanned):
    """Keep the optimization scoped to this validated source and package."""
    host = (package.state.get("sourcesite") or "").partition(",")[0].lower()
    drive = package.state.get("sourcedrive")
    if (len(buffered) < 64 or type(source) is not SourceGraph or source.side != "source"
            or package.state.get("trustImport") is not True or package.state["versionmode"] != "current"
            or package.job_owner.state.get("sync") != "current"
            or getattr(source, "_validated_drive", None) != (package.state["sourcesite"], drive)
            or not re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com", host)):
        yield None
        return
    base = GRAPH + "/drives/" + segment(drive) + "/items/"
    allowed = {base + segment(key) + "/content": scanned[key]["versions"][0]["bytes"] for key in buffered}
    readers = []
    listing = Listing(host,base)
    work=package.progress["package"]
    paused=None
    if work.get("pausedMail"):
        from mail_pause import restore
        paused=restore(package,scanned,allowed)

    def bind(reader):
        bounded = BufferedReader(reader, host, allowed, listing, paused)
        readers.append(bounded)
        return bounded
    def defer_group(results,hints,projected):
        from mail_pause import defer_group as defer
        return defer(package,scanned,allowed,results,hints,projected)
    def received_before_refusal():
        # Invocation-local only. First publish the shared pause in retry(),
        # then consider the private buffer under this same package lease.
        pressure=source.pressure
        if (pressure and pressure is getattr(package.guard,"pressure",None)
                and getattr(pressure,"downloading",False) and pressure.status==503
                and pressure.signals.get("source-info-503")==1
                and not any(k.endswith(("-429","-503")) and k!="source-info-503" for k in pressure.signals)
                and not work.get("pausedMailWrite") and len(allowed)==len(package.members)):
            pressure.received_mail=(package,scanned,allowed)
    bind.listing = listing
    bind.defer_group = defer_group
    bind.received_before_refusal = received_before_refusal
    try:
        yield bind
    except LocalBackoff:
        if (source.pressure and vars(source.pressure).get("shared_until")
                and not any(k.endswith(("-429","-503")) for k in source.pressure.signals)):
            from mail_pause import retain
            retain(package,scanned,allowed)
        raise
    else:
        # A second advisory can stop a fresh listing before the first
        # buffered read. Keep the same immutable receipt for that case.
        untouched=(paused and len(paused)==work.get("softMailPause")==work.get("pausedMailWrite")
                   and getattr(source.pressure,"advisory_until",0))
        if paused is not None and not untouched:
            work.pop("pausedMail",None)
    finally:
        listing.clear()
        totals = Counter(package.progress["package"].get("transfers", {}))
        for reader in readers:
            reader.close()
            totals.update(reader.counts)
        package.progress["package"]["transfers"] = dict(totals)
