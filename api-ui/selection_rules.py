"""Identity, ancestry and inclusion rules shared by previews and direct jobs."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from urllib.error import HTTPError

import graph_metadata
from library_inventory import component
from selection_browse import identity, item_kind
from source_inventory import GRAPH, segment
from document_import import ImportFailure

FIELDS = "id,name,file,folder,parentReference,remoteItem,deleted,eTag,size,root"
CHOICE = {"drive", "id", "kind", "path", "ancestors", "include"}
INVALID = "De selectie is ongeldig. Controleer de bestanden en mappen."


def digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def valid_entry(entry: dict, drive: str) -> None:
    ancestors, path = entry["ancestors"], entry["path"]
    if (entry["drive"] != drive or entry["kind"] not in ("file", "folder")
            or not isinstance(ancestors, list) or not isinstance(path, list)
            or len(path) != len(ancestors) or len(path) > 256
            or not path and entry["kind"] != "folder"
            or any(len(component(part)) > 255 for part in path)
            or len("/".join(path)) > 2048):
        raise ValueError(INVALID)
    if len({identity(value) for value in [*ancestors, entry["id"]]}) != len(ancestors)+1:
        raise ValueError(INVALID)


def included(choices: dict, entry: dict) -> bool:
    for key in reversed([*entry["ancestors"], entry["id"]]):
        if key in choices:
            return choices[key]
    return False


class Rules:
    """Keep only changes in inheritance. Never merge choices based on visible children."""
    def __init__(self, drive: str, rules: list):
        self.drive = identity(drive)
        if (not isinstance(rules, list) or not 1 <= len(rules) <= 256
                or len(json.dumps(rules)) > 524288):
            raise ValueError(INVALID)
        self.paths, self.locations = {}, {}
        self.choices, self.rules = {}, []
        explicit = set()
        for rule in rules:
            if (not isinstance(rule, dict) or set(rule) != CHOICE
                    or type(rule["include"]) is not bool):
                raise ValueError(INVALID)
            valid_entry(rule, drive)
            if rule["id"] in explicit:
                raise ValueError(INVALID)
            explicit.add(rule["id"])
            self.check_location(rule, remember=True)
        for rule in sorted(rules, key=lambda x:(len(x["ancestors"]),x["id"])):
            if included(self.choices, rule) != rule["include"]:
                self.choices[rule["id"]] = rule["include"]
                self.rules.append(rule)
        if not any(self.choices.values()):
            raise ValueError("Kies minstens één bestand of map.")

    def check_location(self, entry: dict, *, remember=False) -> None:
        """Check both directions so a replacement at an excluded path fails closed."""
        for depth, key in enumerate([*entry["ancestors"], entry["id"]]):
            path = "/".join(entry["path"][:depth])
            location = (path, entry["kind"] if depth==len(entry["ancestors"]) else "folder")
            if self.locations.get(key, location) != location or self.paths.get(path.casefold(), key) != key:
                raise ImportFailure("SelectionReviewRequired")
            if remember:
                self.locations[key], self.paths[path.casefold()] = location, key

    def matches(self, entry: dict) -> bool:
        self.check_location(entry)
        return included(self.choices, entry)

    def verify(self, source, requested=None) -> None:
        # Check even redundant choices before dropping them at the API boundary.
        expected_rules = self.rules if requested is None else requested
        source.prime(expected["id"] for expected in expected_rules)
        for expected in expected_rules:
            actual = source.resolve(expected["id"])
            if any(expected[k] != actual[k] for k in CHOICE - {"include"}):
                raise ImportFailure("SelectionReviewRequired")


class Drive:
    """Resolve each parent once in a validation pass. Only metadata GETs are accepted."""
    def __init__(self, drive: str, read, *, graph=None, check=None):
        self.drive = identity(drive)
        self.base = GRAPH + "/drives/" + segment(drive)
        self.read = read
        self.graph = graph
        self.check = check
        self.cache = {}
        self.pending = {}

    @classmethod
    def runtime(cls, drive, graph, check=None):
        return cls(drive,graph.metadata,graph=graph,check=check)

    def metadata(self, route: str, *, read=None) -> dict:
        if self.check:
            self.check()
        try:
            return (read or self.read)(self.base + route + "?$select=" + FIELDS)
        except HTTPError as error:
            if error.code not in (400,403,404):
                raise
            error.close()
            raise ImportFailure("SelectionReviewRequired") from None

    def prime(self, keys) -> None:
        """Bound independent GETs to one wave at a time. Resolve parents serially
        from returned metadata so no client-supplied ancestor triggers a read."""
        keys = list(dict.fromkeys(keys))
        if len(keys)<4:
            return
        self.root()
        keys = [identity(key) for key in keys if key not in self.cache and key not in self.pending]
        if len(keys)<4:
            return
        # Delegated GETs already use separate openers. Worker threads each
        # obtain a reusable fixed-origin connection for this validation pass.
        with graph_metadata.readers(self.graph) as reader, ThreadPoolExecutor(max_workers=4) as pool:
            fetch = self.read if self.graph is None else reader.metadata
            def observe(key):
                return self.metadata("/items/"+segment(key),read=fetch)
            pending = {}
            for offset in range(0,len(keys),4):
                group = keys[offset:offset+4]
                pending.update(zip(group,pool.map(observe,group)))
        self.pending.update(pending)

    def root(self) -> dict:
        if not self.cache:
            item = self.metadata("/root")
            try:
                key = identity(item["id"])
                if item_kind(item, self.drive) != "folder":
                    raise PermissionError
            except (TypeError, KeyError, ValueError, PermissionError):
                raise ImportFailure("SelectionReviewRequired") from None
            self.root_id = key
            self.cache[key] = dict(drive=self.drive,id=key,kind="folder",ancestors=[],path=[],etag=item.get("eTag"))
        return self.cache[self.root_id]

    def child(self, parent: dict, item: dict) -> dict:
        try:
            kind = item_kind(item, self.drive, parent["id"])
            if "root" in item or parent["kind"] != "folder":
                raise PermissionError
            entry = dict(drive=self.drive,id=item["id"],kind=kind,etag=item.get("eTag"),
                         ancestors=[*parent["ancestors"],parent["id"]],path=[*parent["path"],item["name"]])
            valid_entry(entry, self.drive)
            if kind == "file":
                entry["size"] = item.get("size")
            return entry
        except (AttributeError, TypeError, KeyError, ValueError, PermissionError):
            raise ImportFailure("SelectionReviewRequired") from None

    def resolve(self, key: str, visiting=frozenset()) -> dict:
        self.root()
        try:
            identity(key)
            if key in visiting or len(visiting)>256:
                raise ValueError
            if key not in self.cache:
                item = self.pending.pop(key) if key in self.pending else self.metadata("/items/" + segment(key))
                if item["id"] != key:
                    raise ValueError
                parent = self.resolve(item["parentReference"]["id"], visiting | {key})
                self.cache[key] = self.child(parent, item)
            return self.cache[key]
        except (TypeError, ValueError, KeyError):
            raise ImportFailure("SelectionReviewRequired") from None
