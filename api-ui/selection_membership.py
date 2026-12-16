"""Paged evidence of selected items, plus the private journal for one feed pass."""
from collections import defaultdict

from azure.core.exceptions import ResourceNotFoundError

from selection_pages import CHUNK, read, store
from selection_rules import digest, valid_entry
import selection_scope
from document_import import DocumentImport, ImportFailure


def member(entry):
    return dict(id=entry["id"],parent=entry["ancestors"][-1],kind=entry["kind"],path=entry["path"],
                ancestors=entry["ancestors"],etag=entry["etag"])


def previous(job, record):
    """The successful prior run owns the immutable membership pages."""
    owner = DocumentImport(dict(job.state,job=record["job"],scopedigest=record["scopedigest"]),job.blobs,job.credential)
    try:
        frozen = owner.saved("scope.json")
        if (digest(frozen)!=owner.state["scopedigest"] or frozen["binding"]["job"]!=owner.job
                or selection_scope.scope_key(frozen)!=job.state["scopekey"] or frozen["mode"]!=job.state["versionmode"]
                or frozen["binding"]["sync"] not in (frozen["mode"],"changes") or frozen["binding"]["limit"]):
            raise ImportFailure("SelectionBaselineRequired")
    except (ResourceNotFoundError,TypeError,KeyError,ValueError):
        raise ImportFailure("SelectionBaselineRequired") from None
    return owner,frozen["binding"]["sync"]!="changes"


def pages(job, owner, token, root):
    """Verify the manifest, its immutable pages and current scope before trusting a prior ID."""
    try:
        manifest = read(owner,"members",token)
        if (manifest["format"]!=1 or manifest["root"]!=root or not isinstance(manifest["pages"],list)
                or type(manifest["count"]) is not int or manifest["count"]<0):
            raise ImportFailure("SelectionBaselineRequired")
        rows = {}
        for page in manifest["pages"]:
            job.guard()
            records = read(owner,"member-page",page)
            if not isinstance(records,list) or not 1<=len(records)<=CHUNK:
                raise ImportFailure("SelectionBaselineRequired")
            for row in records:
                valid_entry(dict(row,drive=job.scope.drive),job.scope.drive)
                if (row["id"] in rows or not row["ancestors"] or row["ancestors"][0]!=root
                        or row!=member(row) or not row["etag"] or not job.scope.matches(row)):
                    raise ImportFailure("SelectionBaselineRequired")
                rows[row["id"]] = row
        if len(rows)!=manifest["count"]:
            raise ImportFailure("SelectionBaselineRequired")
        return rows
    except (ImportFailure,TypeError,KeyError,ValueError) as error:
        if isinstance(error,ImportFailure) and error.code not in ("InvalidSelection","SelectionUnavailable"):
            raise
        raise ImportFailure("SelectionBaselineRequired") from None


class Index:
    """Replay only committed operations. A speculative page has no external effect."""
    def __init__(self, job, state):
        self.prior = {}
        self.rows = {}
        self.children = defaultdict(set)
        self.paths = {}
        self.emitted = {}
        self.files = set()
        self.events = set()
        self.walked = set()
        self.after_baseline = False
        self.changes = bool(state["origin"])
        self.pending = []
        if self.changes:
            origin = state["origin"]
            owner,self.after_baseline = previous(job,origin)
            self.prior = pages(job,owner,origin["members"],state["root"])
            for row in self.prior.values():
                self.add(row)
        for token in [*state["parts"],None]:
            operations = read(job,"operations",token) if token else state["tail"]
            for action,value in operations:
                self.apply(action,value)

    def unbind(self, row):
        self.children[row["parent"]].discard(row["id"])
        self.paths.pop("/".join(row["path"]).casefold())

    def add(self, row):
        key = row["id"]
        path = "/".join(row["path"]).casefold()
        old = self.rows.get(key)
        if self.paths.get(path,key)!=key or old and old["kind"]!=row["kind"]:
            raise ImportFailure("SelectionReviewRequired")
        if old:
            self.unbind(old)
        self.rows[key] = row
        self.children[row["parent"]].add(key)
        self.paths[path] = key

    def apply(self, action, value):
        if action=="drop":
            pending = [value]
            while pending:
                key = pending.pop()
                if self.changes and key in self.emitted:
                    # A branch walk and the final feed observation disagree.
                    raise ImportFailure("SelectionReviewRequired")
                if key in self.rows:
                    self.unbind(self.rows.pop(key))
                pending.extend(self.children.pop(key,()))
        elif action=="event":
            self.events.add(value)
        elif action=="walked":
            self.walked.add(value)
        elif action=="shell":
            self.emitted[value] = None
        elif action=="member":
            self.add(value)
            self.emitted.setdefault(value["id"],digest(value))
            if value["kind"]=="file":
                self.files.add(value["id"])
        else:
            raise ImportFailure("InvalidSelection")

    def change(self, action, value):
        self.apply(action,value)
        self.pending.append([action,value])

    def checkpoint(self, job, state):
        tail = state["tail"]
        tail.extend(self.pending)
        self.pending.clear()
        while len(tail)>=CHUNK:
            state["parts"].append(store(job,"operations",tail[:CHUNK]))
            del tail[:CHUNK]

    def snapshot(self, job, root):
        for rule in job.scope.rules:
            if rule["include"] and rule["id"]!=root and rule["id"] not in self.rows:
                raise ImportFailure("SelectionBaselineRequired")
        ids = sorted(self.rows)
        chunks = []
        for offset in range(0,len(ids),CHUNK):
            job.guard()
            chunk = [self.rows[key] for key in ids[offset:offset+CHUNK]]
            chunks.append(store(job,"member-page",chunk))
        return store(job,"members",dict(format=1,root=root,count=len(ids),pages=chunks))
