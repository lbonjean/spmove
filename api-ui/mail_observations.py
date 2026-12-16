"""Share only the first of three bounded Graph observations between mail packages."""
from dataclasses import dataclass
from hashlib import sha256
import json
from time import time
from uuid import UUID

from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceNotFoundError
from dispatch_check import MAIL_PAGES, PAGE_SIZE
from source_inventory import RevisionSizeMismatch, SourceGraph, revision_author


AGE = 300
MIN_MAIL = 128
MAX_ROWS = MAIL_PAGES * PAGE_SIZE
HEADER = 32 + 32 + 8  # Owner, folder scope and observation start.
PAIR = 32 + 32
TRAILER = 32
MAX_BYTES = HEADER + MAX_ROWS * PAIR + TRAILER
OPTIONS = dict(retry_total=0, connection_timeout=2, read_timeout=4)
CONTEXT = ("submitter", "sourcetenant", "sourcesite", "sourcedrive", "sourceclient",
           "desttenant", "destsite", "destdrive", "destclient")


def fingerprint(*fields):
    return sha256(json.dumps(fields, separators=(",", ":")).encode()).digest()


@dataclass(frozen=True)
class Observation:
    """Only matching live metadata can turn this into an inventory revision."""
    identity: bytes
    digest: bytes

    def matches(self, revision):
        return (revision.get("label") == "1.0" and self.digest == fingerprint(
            self.identity.hex(), revision["label"], revision["bytes"], revision.get("authorId"), revision["utc"]))

    def confirm(self, current, inventory):
        revision = dict(label=current["id"], bytes=current["size"], authorId=revision_author(current),
                        utc=current["lastModifiedDateTime"], trustImport=True)
        if self.matches(revision):
            inventory["revisions"] = [revision]
            return True
        return False


class Reusable(dict):
    """Keep the original conditional write token in memory for this delivery only."""
    def __init__(self, rows, listing, etag):
        super().__init__(rows)
        self.scope = listing.scope
        self.parent = listing.parent
        self.etag = etag

    def recheck(self, package, projected):
        # A failed sample or a partial selection cannot refresh the shared record.
        keys = list(self)
        if not projected or projected.keys() != self.keys() - {keys[0], keys[len(keys)//2], keys[-1]}:
            return None
        fresh = Listing(package, self.parent)
        if fresh.scope != self.scope:
            return None
        fresh.options = dict(overwrite=True, etag=self.etag, match_condition=MatchConditions.IfNotModified)
        fresh.requested = self.keys()
        return fresh


def buffer_only(child, reader, url, size):
    """Hold only complete bytes in the existing buffer until a live revision is known."""
    from buffered_content import BufferedReader
    from download_check import ITEM_BUFFER
    if (type(reader) is not BufferedReader or reader.allowed.get(url) != size
            or child.state.get("trustImport") is not True or child.state.get("sync") != "current"
            or child.state.get("versionmode") != "current" or type(size) is not int
            or not 0 < size <= min(ITEM_BUFFER, child.buffer["remaining"])):
        raise ValueError("Invalid scanned file")
    with reader.open(url) as content:
        body = content.read(size + 1)
    if len(body) != size:
        raise RevisionSizeMismatch(before_content=False)
    child.buffer["payloads"][url] = body
    child.buffer["remaining"] -= size


def eligible(package, reader, rows, parent):
    from graph_metadata import Reader
    from import_clock import mail_group
    from selection_scope import selected
    state = package.state
    job = package.job_owner
    work = package.progress["package"]
    if (type(reader) is not Reader or type(reader.source) is not SourceGraph
            or reader.source.side != "source" or getattr(reader.source, "_validated_drive", None)
            != (state["sourcesite"], state["sourcedrive"]) or not parent or len(rows) < MIN_MAIL
            or job.state.get("limit") or job.state.get("kind") != "library"
            or selected(job.state)
            or job.state.get("sync") != "current" or job.state.get("versionmode") != "current"
            or state.get("trustImport") is not True or state.get("sync") != "current"
            or state.get("versionmode") != "current" or not package.guard
            or state.get("phase") != "preparing" or state.get("parent") != job.job
            or state.get("job") != work.get("child") or state.get("importid")
            or any(work.get(k) for k in ("downloaded", "pausedMail", "pausedReads", "mailcheck"))
            or not mail_group(package.progress, minimum=MIN_MAIL)
            or any(not state.get(k) or state[k] != job.state.get(k) for k in CONTEXT)
            or any(r.get("serial") or not r.get("etag") or len(r["versions"]) != 1
                   or r.get("deltaparent") != parent or k != r.get("id")
                   or not r["path"].casefold().endswith(".eml")
                   or r["versions"][0]["bytes"] <= 0 for k, r in rows.items())):
        return None
    return Listing(package, parent)


class Listing:
    """Single optional, conditionally written private blob per library job."""
    def __init__(self, package, parent):
        job = package.job_owner
        self.started = int(time())
        self.parent = parent
        self.drive = package.state["sourcedrive"]
        self.guard = package.guard
        self.owner = fingerprint("mail-1", job.job, *(job.state[k] for k in CONTEXT))
        self.scope = fingerprint(self.owner.hex(), parent)
        self.blob = job.blobs.get_blob_client("content", str(UUID(job.job)) + "/mail-listing.bin")
        self.options = None
        self.seen = set()
        self.body = bytearray()
        self.complete = False

    def load(self, rows):
        self.guard()
        try:
            download = self.blob.download_blob(offset=0, length=MAX_BYTES+1, **OPTIONS)
            etag = download.properties.etag
            data = download.readall()
        except ResourceNotFoundError:
            self.options = dict(overwrite=False)
            return {}
        except AzureError:
            return {}
        # Header: owner, exact parent scope, observation start. Records contain
        # pairs of digests only. Never replace an unrelated or malformed blob.
        if (not etag or not HEADER+TRAILER < len(data) <= MAX_BYTES or (len(data)-HEADER-TRAILER) % PAIR
                or data[:32] != self.owner or sha256(data[:-TRAILER]).digest() != data[-TRAILER:]):
            return {}
        age = time() - int.from_bytes(data[64:72], "big")
        if age < 0:
            return {}
        if age >= AGE or data[32:64] != self.scope:
            self.options = dict(overwrite=True, etag=etag, match_condition=MatchConditions.IfNotModified)
            return {}
        wanted = {fingerprint(self.scope.hex(), k, r["path"].rsplit("/", 1)[-1], r["etag"], r["versions"][0]["bytes"]): k
                  for k, r in rows.items()}
        found = {}
        for offset in range(HEADER, len(data)-TRAILER, PAIR):
            identity = data[offset:offset+32]
            key = wanted.get(identity)
            if key is not None:
                if key in found:
                    return {}
                found[key] = Observation(identity, data[offset+32:offset+PAIR])
        if len(found) != len(rows):
            return {}
        selected = {key: found[key] for key in rows}
        # A later, independent complete listing can replace this one. Do not
        # extend the original timestamp or race expiry on every cache hit.
        if AGE // 2 <= age < AGE - 30:
            return Reusable(selected, self, etag)
        return selected

    def observe(self, page):
        from download_check import ITEM_BUFFER, projected_version
        if self.options is None:
            return
        if self.complete or not isinstance(page, dict) or not isinstance(page.get("value"), list):
            self.options = None
            return
        self.complete = "@odata.nextLink" not in page
        for item in page["value"]:
            key = item.get("id") if isinstance(item, dict) else None
            if not isinstance(key, str) or not key or key in self.seen or len(self.seen) >= MAX_ROWS:
                self.options = None
                return
            self.seen.add(key)
            name, tag, size = item.get("name"), item.get("eTag"), item.get("size")
            if (not isinstance(name, str) or not name.casefold().endswith(".eml") or "/" in name
                    or not isinstance(tag, str) or not tag or type(size) is not int or not 0 < size <= ITEM_BUFFER):
                continue
            row = dict(id=key, path=name, etag=tag, versions=[{"bytes": size}], deltaparent=self.parent)
            _, version = projected_version(item, row, self.drive)
            if version and version["id"] == "1.0":
                identity = fingerprint(self.scope.hex(), key, name, tag, size)
                self.body.extend(identity)
                self.body.extend(fingerprint(identity.hex(), "1.0", size, revision_author(version),
                                             version["lastModifiedDateTime"]))

    def save(self):
        if (self.options is None or not self.complete or len(self.body) < MIN_MAIL * PAIR
                or not 0 <= time()-self.started < AGE):
            return 0
        self.guard()
        data = self.owner + self.scope + self.started.to_bytes(8, "big") + self.body
        try:
            self.blob.upload_blob(data + sha256(data).digest(), **self.options, **OPTIONS)
        except AzureError:
            return 0  # An optional cache race cannot roll back a live observation.
        return len(self.body) // PAIR
