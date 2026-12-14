"""Read one trial file using app-only Graph access. Output only version metadata."""
import argparse
import hashlib
from functools import cache
from itertools import islice
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from uuid import UUID

import source_ranges
from source_ranges import RevisionSizeMismatch

GRAPH = "https://graph.microsoft.com/v1.0"
TRANSFER_AGENT = "NONISV|Lubon|SPMove/0.1"


class MetadataConnectionLost(urllib.error.URLError):
    """A fixed-origin Graph GET lost its connection without an HTTP response."""


class DownloadRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target=urllib.parse.urlsplit(newurl)
        if target.scheme != "https":
            raise ValueError("Insecure download redirect")
        interval=getattr(req,"_content_interval",None)
        if interval and (target.netloc.lower()!=interval[0] or target.fragment or "\\" in newurl):
            raise ValueError("Invalid content redirect")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected:
            redirected.remove_header("Authorization")
            req._followed_content_redirect=True
            if getattr(req, "_length_probe", False):
                # Graph requires the range on the actual download request.
                redirected.add_header("Range", "bytes=0-0")
            elif interval:
                redirected._content_interval=interval
                redirected.add_header("Range", f"bytes={interval[1]}-{interval[2]}")
        return redirected


@cache
def _client_context():
    # Load trusted CAs once per process. Never mutate the context after use.
    context = ssl.create_default_context()
    context.set_alpn_protocols(["http/1.1"])
    return context


def transfer_opener():
    # Handlers, redirects, request headers and credentials stay per reader.
    https = urllib.request.HTTPSHandler(context=_client_context())
    opener = urllib.request.build_opener(DownloadRedirect(), https)
    opener.addheaders = [("User-Agent", TRANSFER_AGENT)]
    return opener


class SourceGraph:
    def __init__(self, tenant_id, client_id, secret):
        self.side = 'source'
        self.http = transfer_opener()
        form = urllib.parse.urlencode(dict(client_id=str(UUID(client_id)),
            client_secret=secret, grant_type="client_credentials",
            scope="https://graph.microsoft.com/.default")).encode()
        endpoint = f"https://login.microsoftonline.com/{UUID(tenant_id)}/oauth2/v2.0/token"
        with self.http.open(endpoint, form, timeout=30) as response:
            self.token = json.load(response)["access_token"]

    def independent_reader(self):
        reader = SourceGraph.__new__(SourceGraph)
        reader.http = transfer_opener()
        reader.side = getattr(self,'side','source')
        reader.token = self.token
        reader._validated_drive = getattr(self,"_validated_drive",None)
        reader.pressure = getattr(self,"pressure",None)
        reader.read_boundary = getattr(self, "read_boundary", None)
        return reader

    def open(self, url, offset=0, *, length_probe=False, interval=None):
        if boundary := getattr(self, "read_boundary", None):
            boundary()
        if not url.startswith(GRAPH + "/"):
            raise ValueError("Unexpected Graph URL")
        request = urllib.request.Request(url)
        if interval is not None:
            site,drive=getattr(self,"_validated_drive",None) or ("","")
            host=site.partition(",")[0].lower()
            prefix=GRAPH+"/drives/"+segment(drive)+"/items/"
            start,end=interval
            if (self.side!="source" or not drive or not re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com",host)
                    or length_probe or offset or type(start) is not int or type(end) is not int
                    or not 0<=start<=end or not url.startswith(prefix)
                    or not re.fullmatch(r"[^/?#]+/content",url[len(prefix):])):
                raise ValueError("Invalid source interval")
            request._content_interval=(host,start,end)
        if length_probe:
            if offset or self.side != "source" or not url.endswith("/content"):
                raise ValueError("Invalid length probe")
            request._length_probe = True
        if offset:
            request.add_header("Range", f"bytes={offset}-")
        request.add_unredirected_header("Authorization", "Bearer " + self.token)
        category=getattr(self,'side','other')+('-content' if url.endswith('/content') else '-info')
        pressure = getattr(self,"pressure",None)
        if pressure:
            pressure.check()
        try:
            response = self.http.open(request, timeout=90)
        except ConnectionResetError:
            if category!="source-content":
                raise
            hop="site" if getattr(request,"_followed_content_redirect",False) else "graph"
            raise source_ranges.HeaderDisconnect(hop) from None
        except urllib.error.HTTPError as error:
            if pressure:
                pressure.observe(error.code,error.headers,category)
            raise
        if pressure:
            pressure.observe(response.status,response.headers,category)
        return response

    def metadata(self, url):
        with self.open(url) as response:
            return json.load(response)

    def collection(self, url):
        if url.endswith("/versions"):
            yield from version_pages(self,url)
            return
        while url:
            page = self.metadata(url)
            yield from page["value"]
            url = page.get("@odata.nextLink")


def version_pages(graph, root):
    """Only complete version lists from this exact item may prove a history match."""
    if not root.startswith(GRAPH + "/drives/") or not root.endswith("/versions"):
        raise ValueError("IncompleteEnumeration")
    url = root
    seen = set()
    while True:
        seen.add(url.partition("?")[2])
        page = graph.metadata(url)
        if not isinstance(page,dict) or not isinstance(page.get("value"),list):
            raise ValueError("IncompleteEnumeration")
        more = "@odata.nextLink" in page
        if more:
            url = page["@odata.nextLink"]
            # The drive ID separator may be returned literally by Graph.
            # Punctuation cannot change the item, origin or collection.
            if not children_page(root,url) or url.partition("?")[2] in seen:
                raise ValueError("IncompleteEnumeration")
        yield from page["value"]
        if not more:
            return


def segment(value):
    return urllib.parse.quote(value, safe="")


def children_page(root, url):
    """Graph may spell a drive ID's escaped exclamation mark literally."""
    if not isinstance(url, str) or "#" in url or any(ord(c) < 33 or ord(c) == 127 for c in url):
        return False
    path, _, query = url.partition("?")
    drive, _, rest = root.partition("/items/")
    return bool(query) and path in (root, drive.replace("%21", "!") + "/items/" + rest)


def utc_instant(value):
    # Preserve Graph fractional seconds beyond Python datetime's microsecond precision.
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})", value)
    if not match:
        raise ValueError("Invalid source revision timestamp")
    base, fraction, offset = match.groups()
    utc = datetime.fromisoformat(base + offset.replace("Z", "+00:00")).astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S") + (fraction or "") + "+00:00"


def locate_document(graph, site_id, document_url):
    doc = urllib.parse.urlsplit(document_url)
    if doc.scheme != "https" or doc.username or doc.password or doc.fragment or doc.query:
        raise ValueError("Supply the direct HTTPS document URL")
    path = urllib.parse.unquote(doc.path)
    matches = []
    for drive in graph.collection(f"{GRAPH}/sites/{segment(site_id)}/drives?$select=id,webUrl"):
        root = urllib.parse.urlsplit(drive["webUrl"])
        prefix = urllib.parse.unquote(root.path).rstrip("/") + "/"
        if root.netloc.lower() == doc.netloc.lower() and path.startswith(prefix):
            matches.append((drive["id"], path[len(prefix):]))
    if len(matches) != 1:
        raise ValueError("Document URL does not identify a configured source library")
    drive_id, relative_path = matches[0]
    parts = relative_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("Invalid document path")
    path = "/".join(segment(part) for part in parts)
    item = graph.metadata(f"{GRAPH}/drives/{segment(drive_id)}/root:/{path}?$select=id,file")
    if "file" not in item:
        raise ValueError("Expected a file URL")
    return drive_id, item["id"]


def find_document(graph, site_id, name):
    if not name or "/" in name or "\\" in name:
        raise ValueError("Supply a file name")
    matches = []
    drives = graph.collection(f"{GRAPH}/sites/{segment(site_id)}/drives?$select=id")
    for drive in drives:
        base = f"{GRAPH}/drives/{segment(drive['id'])}"
        folders = ["root"]
        while folders:
            parent = folders.pop()
            children = graph.collection(f"{base}/{parent}/children?$select=id,name,file,folder,remoteItem")
            for child in children:
                if child.get("remoteItem"):
                    continue
                if "folder" in child:
                    folders.append("items/" + segment(child["id"]))
                elif "file" in child and child["name"].casefold() == name.casefold():
                    matches.append((drive["id"], child["id"]))
                    if len(matches) > 1:
                        raise ValueError("Multiple source documents match the name; supply its direct URL")
    if not matches:
        raise ValueError("Source document not found in the accessible libraries")
    return matches[0]


def find_acceptance_fixture(graph, site_id):
    """Inspect only metadata in the default Documenten library and stop at the first match."""
    drive = graph.metadata(f"{GRAPH}/sites/{segment(site_id)}/drive?$select=id,name")
    if drive["name"] != "Documenten":
        raise ValueError("Unexpected source library")
    base = f"{GRAPH}/drives/{segment(drive['id'])}"
    folders = ["root"]
    inspected = 0
    while folders:
        for item in graph.collection(base + "/" + folders.pop() + "/children?$select=id,name,folder,file,remoteItem"):
            if "remoteItem" in item:
                continue
            path = "items/" + segment(item["id"])
            if "folder" in item:
                folders.append(path)
            elif "file" in item:
                inspected += 1
                versions = list(graph.collection(base + "/" + path + "/versions?$select=id,lastModifiedBy"))
                authors = {v.get("lastModifiedBy", {}).get("user", {}).get("id") for v in versions}
                if (len(versions) >= 3 and len(authors - {None}) >= 2
                        and any(not v["id"].endswith(".0") for v in versions)):
                    return {"inspected": inspected, "candidate": item["name"]}
    return {"inspected": inspected, "candidate": None}


def revision_author(version):
    identity = version.get("lastModifiedBy") or {}
    user = (identity.get("user") or {}).get("id")
    if user:
        return user
    # A site-local ID or service identity is never an Entra user mapping key.
    for kind in ("siteUser", "application"):
        key = (identity.get(kind) or {}).get("id")
        if key:
            return kind + ":" + str(key)
    raise ValueError("RevisionAuthorUnavailable")


def revision_identity(graph, item, version):
    """Only fall back to the same list item revision, never its current editor."""
    try:
        return {"authorId": revision_author(version)}
    except ValueError:
        pass
    label = version["id"]
    try:
        details = graph.metadata(item + "/listItem/versions/" + segment(label)
                                 + "?$expand=fields($select=EditorLookupId)")
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        error.close()
        details = {}
    evidence = {}
    if details:
        if details.get("id") != label:
            raise ValueError("RevisionIdentityMismatch")
        if details.get("lastModifiedDateTime") and (utc_instant(details["lastModifiedDateTime"]) !=
                                                     utc_instant(version["lastModifiedDateTime"])):
            # Never borrow an editor from a list record at another instant.
            # Retain only the drive revision and its unresolved author evidence.
            evidence["rejectedFallback"] = "list-version-time"
            details = {}
    if details:
        try:
            return {"authorId": revision_author(details)}
        except ValueError:
            pass
    editor = (details.get("fields") or {}).get("EditorLookupId")
    for record in (details, version):
        for kind in ("user", "siteUser", "application"):
            identity = (record.get("lastModifiedBy") or {}).get(kind) or {}
            for key in ("displayName", "email", "loginName"):
                if identity.get(key):
                    evidence[kind + "." + key] = identity[key]
    # The marker is revision-specific and cannot alias a mapped Entra identity.
    key = "siteUser:" + str(editor) if editor else "unresolved:" + hashlib.sha256(
        (item + "/" + label).encode()).hexdigest()
    return {"authorId":key, "sourceAuthorEvidence":evidence}


def validate_drive(graph,site_id,drive_id):
    # The Graph client belongs to one identity and one package. Cache only a
    # successful membership check for the exact pair, never file metadata.
    if getattr(graph, "_validated_drive", None) != (site_id, drive_id):
        drives = graph.collection(f"{GRAPH}/sites/{segment(site_id)}/drives?$select=id")
        if not any(drive["id"] == drive_id for drive in drives):
            raise ValueError("Library outside the configured source site")
        if isinstance(graph, SourceGraph):
            graph._validated_drive = (site_id, drive_id)


def read_revisions(graph,item,before,mode,*,buffer=None,current_blocks=None,trust_import=False,observed_current=None):
    """Read selected revisions. The caller validates the drive and brackets reads with ETags."""
    if observed_current is not None:
        if (mode!="current" or trust_import is not True or current_blocks is not None
                or not buffer or observed_current.get("id")!="1.0"):
            raise ValueError("Invalid scanned file")
        versions=[observed_current]
    else:
        stream = graph.collection(item + "/versions")
        versions = list(islice(stream, 1)) if mode == "current" else list(stream)
    if not versions or len({v["id"] for v in versions}) != len(versions):
        raise ValueError("Missing or duplicate source revisions")
    boundary = getattr(graph, "read_boundary", None)
    rows = []
    for index, version in enumerate(versions):
        if boundary:
            boundary()
        label = version["id"]
        if index == 0 and version["size"] != before["size"]:
            raise RevisionSizeMismatch(before_content=True)
        author = revision_identity(graph, item, version)
        instant = utc_instant(version["lastModifiedDateTime"])
        url = item + ("/content" if index == 0 else f"/versions/{segment(label)}/content")
        if trust_import and current_blocks is None and (buffer is None or version["size"] > min(buffer["remaining"],4*1024*1024)):
            rows.append(dict(label=label,utc=instant,bytes=version["size"],trustImport=True,**author))
            continue  # stage_revision streams these directly from the source.
        trusted_source=(trust_import and mode=="current" and isinstance(graph,SourceGraph)
                and graph.side=="source" and getattr(graph,"_validated_drive",None)
                and re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com",graph._validated_drive[0].partition(",")[0].lower()))
        if trusted_source and current_blocks is not None and version["size"]>4*source_ranges.MIB:
            if version["size"]>=source_ranges.MIN_SIZE:
                from range_connection import RangeConnection
                host=graph._validated_drive[0].partition(",")[0].lower()
                session=RangeConnection(graph,url,host,_client_context())
                try:
                    responses=source_ranges.stream(session,url,version["size"],current_blocks)
                    current_blocks.direct_ranges=session.direct
                    current_blocks.reused_ranges=session.reused
                finally:
                    session.close()
            else:
                responses=source_ranges.stream(graph,url,version["size"],current_blocks)
            if version["size"]>=source_ranges.MIN_SIZE or current_blocks.source_resumed:
                current_blocks.source_responses=responses
            rows.append(dict(label=label,utc=instant,bytes=version["size"],trustImport=True,**author))
            continue
        digest = None if trust_import else hashlib.sha256()
        size = 0
        cached = bytearray() if buffer is not None and version["size"] <= min(buffer["remaining"], 4*1024*1024) else None
        small=trusted_source and version["size"]<=4*source_ranges.MIB
        with (source_ranges.open_small(graph,url,version["size"]) if small else graph.open(url)) as content:
            while chunk := content.read(1024 * 1024):
                if boundary and current_blocks is None:
                    boundary()
                if digest is not None:
                    digest.update(chunk)
                size += len(chunk)
                if current_blocks is not None and mode=="current" and cached is None:
                    if size>version["size"]:
                        raise RevisionSizeMismatch(before_content=False)
                    current_blocks.write(chunk)
                if cached is not None and size <= version["size"]:
                    cached.extend(chunk)
        if cached is not None and size == version["size"]:
            buffer["payloads"][url] = bytes(cached)
            buffer["remaining"] -= size
        if size != version["size"]:
            raise RevisionSizeMismatch(before_content=False)
        rows.append(dict(label=label, utc=instant,
                         bytes=size, **(dict(trustImport=True) if trust_import else dict(sha256=digest.hexdigest())), **author))
    return rows


def inventory(graph, site_id, drive_id, item_id, mode="history", *, buffer=None, expected_etag=None, current_blocks=None, scanned=None, staged_item=None, trust_import=False):
    if mode not in ("history", "current"):
        raise ValueError("Invalid revision mode")
    validate_drive(graph,site_id,drive_id)
    item = f"{GRAPH}/drives/{segment(drive_id)}/items/{segment(item_id)}"
    metadata = item + "?$select=id,eTag,file,size"
    # A direct scan already read the same Graph file before this download.
    # Only use a bound current row. A fresh post-read check remains mandatory.
    if staged_item is not None:
        # The destination path lookup just established the staged file identity.
        if (getattr(graph,"side",None)!="destination" or scanned is not None
                or staged_item.get("id")!=item_id or not isinstance(staged_item.get("file"),dict)
                or type(staged_item.get("size")) is not int or staged_item["size"]<0):
            raise ValueError("Invalid staged file")
        before=staged_item
    elif scanned is not None:
        if (mode!="current" or not expected_etag or scanned["id"]!=item_id
                or scanned["etag"]!=expected_etag or len(scanned["versions"])!=1
                or type(scanned["versions"][0]["bytes"]) is not int or scanned["versions"][0]["bytes"]<0):
            raise ValueError("Invalid scanned file")
        before={"file":{}, "eTag":expected_etag, "size":scanned["versions"][0]["bytes"]}
        if current_blocks is not None and "source_start" in vars(current_blocks):
            fresh=graph.metadata(metadata+",malware,pendingOperations")
            if (not trust_import or fresh.get("id")!=item_id or fresh.get("eTag")!=expected_etag
                    or not isinstance(fresh.get("file"),dict) or fresh.get("size")!=before["size"]):
                raise ValueError("Source file changed during inventory")
            if fresh.get("malware") is not None:
                raise ValueError("Source file flagged by provider")
            if fresh.get("pendingOperations") is not None:
                raise ValueError("Source operation pending")
    else:
        before = graph.metadata(metadata)
    if "file" not in before or not before.get("eTag"):
        raise ValueError("Expected a versioned source file")
    if expected_etag and before["eTag"] != expected_etag:
        raise ValueError("Source file changed during inventory")
    rows=read_revisions(graph,item,before,mode,buffer=buffer,current_blocks=current_blocks,trust_import=trust_import)
    try:
        after = graph.metadata(metadata)
    except MetadataConnectionLost:
        # Preserve the in-flight block stream for one fresh GET. Never retry
        # HTTP failures here or finalize anything without the original checks.
        if current_blocks is None or mode!="current" or not expected_etag or before["size"]<4*1024*1024:
            raise
        after = graph.metadata(metadata)
    if (after["eTag"] != before["eTag"] or ((scanned is not None or staged_item is not None) and
            (after.get("id")!=item_id or "file" not in after or after.get("size")!=before["size"]))):
        raise ValueError("Source file changed during inventory")
    if current_blocks is not None and mode=="current":
        current_blocks.finish()
    return dict(siteId=site_id, driveId=drive_id, itemId=item_id, revisions=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handoff", required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--document-url")
    target.add_argument("--name")
    target.add_argument("--drive")
    parser.add_argument("--item")
    args = parser.parse_args()
    if bool(args.drive) != bool(args.item):
        parser.error("--drive and --item must be supplied together")
    try:
        with open(args.handoff, encoding="utf-8") as source:
            cfg = json.load(source)
        graph = SourceGraph(cfg["sourceTenantId"], cfg["sourceClientId"],
                            os.environ["SPMOVE_SOURCE_CLIENT_SECRET"])
        if args.name:
            drive, item = find_document(graph, cfg["sourceSiteId"], args.name)
        elif args.document_url:
            drive, item = locate_document(graph, cfg["sourceSiteId"], args.document_url)
        else:
            drive, item = args.drive, args.item
        print(json.dumps(inventory(graph, cfg["sourceSiteId"], drive, item), indent=2))
    except urllib.error.HTTPError as error:
        sys.exit(f"Source request failed with HTTP {error.code}")
    except urllib.error.URLError:
        sys.exit("Source endpoint unavailable")
    except ValueError as error:
        sys.exit(f"Source inventory incomplete: {error}")
    except (KeyError, OSError) as error:
        sys.exit(f"Source inventory incomplete ({type(error).__name__})")
