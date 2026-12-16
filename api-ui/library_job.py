"""Durable library preview and new-file copy using verified, isolated document imports."""
from concurrent.futures import ThreadPoolExecutor
import base64
import gzip
import hashlib
import json
import os
import time
import urllib.error
from urllib.parse import quote
from uuid import UUID, uuid4, uuid5

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

from library_inventory import start_scan, scan_group, select_tree, revisions, compatible
from copy_timing import add, timed
from copy_pressure import LocalBackoff
from source_inventory import GRAPH, SourceGraph, inventory, read_revisions, validate_drive, segment, revision_author, utc_instant
from document_import import DocumentImport, ImportFailure
from version_comparison import compare_selected
import folder_metadata
import destination_location
import library_batches
import library_document
import job_control
import job_gate
import import_receipt
import selection_scope
import replacement

def matches_delta_file(row, item, drive):
    """Require a fresh identity and path check before using a delta observation."""
    if not row.get("deltaparent"):
        return True
    parent=item.get("parentReference") or {}
    return (item.get("id")==row["id"] and item.get("name")==row["path"].rsplit("/",1)[-1]
            and parent.get("driveId")==drive and parent.get("id")==row["deltaparent"]
            and isinstance(item.get("file"),dict) and not item.get("remoteItem")
            and item.get("size")==row["versions"][0]["bytes"])


def confirmed_move(item, staged, drive, parent, name, wanted):
    """Use a complete move response only as the first observation before final path verification."""
    if not isinstance(item,dict):
        return False
    location=item.get("parentReference") or {}
    return (item.get("id")==staged["id"] and item.get("name")==name
            and location.get("id")==parent and location.get("driveId")==drive
            and ("sharepointIds" not in item or (item.get("sharepointIds") or {}).get("listItemUniqueId")==wanted)
            and isinstance(item.get("file"),dict) and not item.get("remoteItem") and "folder" not in item
            and bool(item.get("eTag")) and bool(item.get("cTag"))
            and type(item.get("size")) is int and item["size"]==staged.get("size"))


def quick_xor(item):
    """Graph change marker only. Never count it as a cryptographic check."""
    try:
        value=item["file"]["hashes"]["quickXorHash"]
        if isinstance(value,str) and len(value)==28 and len(base64.b64decode(value,validate=True))==20:
            return value
    except (KeyError,TypeError,ValueError):
        pass
    return None


SCAN_BATCHES = 4


def claim_key(state):
    binding = state["desttenant"] + ":" + state["destdrive"]
    return "library-locks/" + hashlib.sha256(binding.encode()).hexdigest() + ".json"


def claim_destination(blobs, state):
    """Keep the library reserved across invocations, including ambiguous imports."""
    blob = blobs.get_blob_client("jobs", claim_key(state))
    try:
        blob.upload_blob(json.dumps({"job":state["job"]}).encode(), overwrite=False)
    except ResourceExistsError:
        previous = blob.download_blob()
        owner = json.loads(previous.readall())
        if owner["job"] != state["job"]:
            try:
                old = job_control.control_state(blobs.get_container_client(
                    "spmove-job-" + str(UUID(owner["job"]))).get_container_properties().metadata)
            except ResourceNotFoundError:
                old = {}
            if (job_control.unresolved(old) or old.get("phase") not in ("verified", "mismatch", "completed")
                    or old.get("job") != owner["job"] or old.get("destdrive") != state["destdrive"]
                    or old.get("desttenant") != state["desttenant"]):
                raise ValueError("Er loopt al een opdracht voor deze doelbibliotheek, of de uitkomst vereist controle.") from None
            if job_control.load(blobs, old)["status"] != "final":
                raise ValueError("De doelbibliotheek is nog gereserveerd.") from None
            blob.upload_blob(json.dumps({"job":state["job"]}).encode(), overwrite=True,
                             etag=previous.properties.etag, match_condition=MatchConditions.IfNotModified)


def release_destination(blobs, state):
    if not state.get("desttenant") and state.get("controlformat"):
        state = dict(state, desttenant=job_control.load(blobs,state)["tenant"])
    blob = blobs.get_blob_client("jobs", claim_key(state))
    try:
        found = blob.download_blob()
        if json.loads(found.readall())["job"] == state["job"]:
            blob.delete_blob(etag=found.properties.etag, match_condition=MatchConditions.IfNotModified)
    except ResourceNotFoundError:
        pass


class DestinationReader:
    def __init__(self, importer):
        self.importer = importer

    def metadata(self, url):
        return self.importer.request("library-read", url)


def read_progress(blobs, job):
    """Read the parent's single private checkpoint without opening a service client."""
    try:
        download = blobs.get_blob_client("jobs", str(UUID(job)) + "/library-progress.json").download_blob()
        raw = download.readall()
        return json.loads(gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw), download.properties.etag
    except ResourceNotFoundError:
        return {"documents":{}, "folders":{}, "warnings":{}}, None


class LibraryJob(DocumentImport):
    def request(self, operation, url, *args, **kwargs):
        stats=vars(self).get("publication_times")
        if stats is None:
            return super().request(operation,url,*args,**kwargs)
        key={"destination-path":"pubpath","published-revisions":"pubversions",
             "read-staged-file":"pubstage","publish-new-file":"pubmove"}.get(operation,"pubother")
        with timed(stats,key):
            return super().request(operation,url,*args,**kwargs)

    def check_cancel(self, force=False):
        """The leased worker installs a throttled cancellation check during preview."""

    def source(self):
        # A LibraryJob belongs to a single leased worker invocation.
        if not hasattr(self, "_source"):
            self._source = SourceGraph(os.environ["SOURCE_TENANT_ID"], os.environ["SOURCE_CLIENT_ID"], os.environ["SOURCE_CLIENT_SECRET"])
        self._source.pressure = getattr(getattr(self,"guard",None),"pressure",None)
        return self._source

    def progress(self):
        progress, self._progress_etag = read_progress(self.blobs, self.job)
        fresh = self._progress_etag is None
        if fresh and selection_scope.selected(self.state) and self.state.get("phase") not in ("inventory-requested","requested"):
            raise ImportFailure("SelectionUnavailable")
        selection_scope.progress_binding(self.state,progress,fresh=fresh)
        return progress

    def checkpoint(self, progress):
        selection_scope.progress_binding(self.state,progress)
        if getattr(self, "guard", None):
            self.guard()
        blob = self.blobs.get_blob_client("jobs", self.job + "/library-progress.json")
        etag = getattr(self, "_progress_etag", None)
        kwargs = {"overwrite":False} if etag is None else {
            "overwrite":True, "etag":etag, "match_condition":MatchConditions.IfNotModified}
        started = time.perf_counter_ns()
        raw = json.dumps(progress,separators=(",",":")).encode()
        # Save CPU on tiny records and retain plain JSON for the preview workflow.
        if "sync" in progress and len(raw) >= 16384:
            raw = gzip.compress(raw,compresslevel=1,mtime=0)
        result = blob.upload_blob(raw, **kwargs)
        self._progress_etag = result["etag"]
        add(progress.get("sync",{}).get("timing"),"checkpoint",time.perf_counter_ns()-started)

    def settings(self):
        listing = self.request("library-list", GRAPH + "/drives/" + segment(self.state["destdrive"]) + "/list?$select=id")
        return self.request("library-settings", self.site + "/_api/web/lists(guid'" + str(UUID(listing["id"])) +
                            "')?$select=EnableVersioning,EnableMinorVersions,MajorVersionLimit,ForceCheckout,EffectiveBasePermissions")

    def step(self, save):
        destination_location.verify_job(self)
        selection_scope.load(self,verify=True)
        if self.state["sourcetenant"] == self.state["desttenant"] or self.state["sourcedrive"] == self.state["destdrive"]:
            raise ImportFailure("SourceDestinationMustDiffer")
        if self.state["phase"] in ("inventory-requested", "inventorying"):
            self.preview(save)
        elif self.state["phase"] in ("requested", "preparing"):
            if self.state.get("sync"):
                from library_sync import run
                run(self, save)
            else:
                self.copy(save)

    def scan_tree(self, source, progress, save):
        self.operation = "source-tree"
        rules = vars(self).get("scope")
        if bool(rules)!=selection_scope.selected(self.state):
            raise ImportFailure("InvalidSelection")
        if "scan" not in progress:
            progress["scan"] = start_scan(self.state["sourcedrive"],rules)
        scan = progress["scan"]
        if bool(rules)!=("scope" in scan):
            raise ImportFailure("InvalidSelection")
        # Older scans have no folder counter. Recover it once from the committed parts.
        if "folders" not in scan:
            scan["folders"] = sum(len(self.saved(part)) for part in scan["parts"]) - scan["documents"]
        for _ in range(SCAN_BATCHES):
            deadline = time.monotonic() + 25
            rows = []
            with ThreadPoolExecutor(max_workers=4) as readers:
                for _ in range(128):
                    if not scan["pending"]:
                        break
                    self.check_cancel()
                    if rules:
                        from library_inventory import selected_page
                        rows.extend(selected_page(self.scope_source,scan,rules))
                    else:
                        rows.extend(scan_group(source, scan, readers))
                    if time.monotonic() >= deadline or len(rows) >= 10000:
                        break
            if rows or scan["pending"]:
                # An interrupted upload cannot replace a part referenced by a newer cursor.
                part = "tree/" + str(uuid4()) + ".json"
                self.report(part, rows)
                scan["parts"].append(part)
                scan["folders"] += sum(row[3] for row in rows)
                self.checkpoint(progress)
            if not scan["pending"]:
                break
            save("inventorying", stage="tree", scanned=str(scan["documents"]),
                 scannedfolders=str(scan["folders"]), retries="0", retryafter="")
        if scan["pending"]:
            return None

        def all_rows():
            for part in scan["parts"]:
                self.check_cancel()
                yield from self.saved(part)

        limit = int(self.state["limit"]) if self.state.get("limit") else None
        selection = select_tree(all_rows(), limit)
        if selection["available"] != scan["documents"]:
            raise ImportFailure("IncompleteEnumeration")
        if rules:
            for kind in ("documents","folders"):
                for row in selection[kind]:
                    selection_scope.member(self,row,folder=kind=="folders",seal=True)
        selection = library_batches.partition(self, selection)
        if rules:
            selection["scopedigest"] = self.state["scopedigest"]
        self.report("library-tree.json", selection)
        return selection

    def preview(self, save):
        source = self.source()
        if job_gate.of(self):
            source.read_boundary = self.check_cancel
        progress = self.progress()
        try:
            selection = self.saved("library-tree.json")
        except ResourceNotFoundError:
            selection = self.scan_tree(source, progress, save)
            if selection is None:
                return
        progress.pop("scan", None)
        if selection.get("scopedigest")!=self.state.get("scopedigest"):
            raise ImportFailure("InvalidSelection")
        if "pageSize" in selection:
            return library_batches.preview(self, source, selection, progress, save)
        self.operation = "source-revisions"
        # A bounded number of files per delivery avoids an HTTP-bound preview.
        pending = [row for row in selection["documents"] if row["id"] not in progress["documents"]]
        for row in pending[:5]:
            self.check_cancel()
            selection_scope.member(self,row)
            progress["documents"][row["id"]] = dict(row, versions=revisions(
                source, self.state["sourcedrive"], row, self.state["versionmode"]))
            self.checkpoint(progress)
        if len(pending) > 5:
            save("inventorying", stage="versions", scanned=str(len(progress["documents"])),
                 selected=str(len(selection["documents"])), available=str(selection["available"]),
                 retries="0", retryafter="")
            return
        documents = [progress["documents"][row["id"]] for row in selection["documents"]]
        settings = self.settings()
        if not int(settings["EffectiveBasePermissions"]["Low"]) & (1 << 30):
            raise ImportFailure("DestinationFullControlRequired")
        result = dict(selection, documents=documents, settings=settings, inline=True)
        warnings = progress["warnings"]
        columns = {}
        if result["folders"]:
            try:
                columns = folder_metadata.schema(source, self.state["sourcesite"], self.state["sourcedrive"])
            except (ImportFailure, ValueError, OSError):
                folder_metadata.warning(warnings, "", "*", "schema", "SourceFolderSchemaUnavailable")
        for folder in result["folders"]:
            self.check_cancel()
            selection_scope.member(self,folder,folder=True)
            if not folder.get("shell"):
                folder["attributes"] = folder_metadata.snapshot(source, self.state["sourcedrive"], folder, columns, warnings)
        self.checkpoint(progress)
        self.report("library-inventory.json", result)
        save("preview", stage="preview", **selection_scope.inventory_marker(self,result),
             scanned=str(len(documents)), selected=str(len(documents)), available=str(selection["available"]),
             foldercount=str(len(selection["folders"])),
             selectedbytes=str(sum(v["bytes"] for row in documents for v in row["versions"])),
             versioncount=str(sum(len(row["versions"]) for row in documents)),
             warnings=str(len(warnings)),
             currentbytes=str(sum(row["versions"][0]["bytes"] for row in documents)),
             currentcompatible="yes" if compatible(documents, settings, "current") else "no",
             compatible="yes" if compatible(documents, settings, self.state["versionmode"]) else "no")

    def optional_item(self, path, *, expand_versions=False):
        base = GRAPH + "/drives/" + segment(self.state["destdrive"])
        target = destination_location.from_state(self.state)
        url = destination_location.item_base(self.state["destdrive"], target)
        if path:
            url += ":/" + "/".join(segment(p) for p in path.split("/"))
        fields = "?$select=id,name,eTag,cTag,size,file,folder,sharepointIds,parentReference"
        if expand_versions:
            fields += ",remoteItem,package&$expand=versions"
        try:
            try:
                found = self.request("destination-path", url + fields)
                if target and not path and (found.get("id") != target["id"] or "folder" not in found):
                    raise ImportFailure("DestinationFolderChanged")
                return found
            except ImportFailure as error:
                if error.code != "HTTP403" or expand_versions or not path or not self.state.get("sync"):
                    raise
                # Resolve one segment relative to a verified parent. Never treat a
                # forbidden path as absent or reuse the ID of a moved parent.
                parent, _, name = path.rpartition("/")
                if not parent:
                    raise
                folder = self.optional_item(parent)
                if not folder or "folder" not in folder:
                    raise ImportFailure("HTTP403") from None
                relative = base + "/items/" + segment(folder["id"]) + ":/" + segment(name)
                item = self.request("destination-relative", relative + fields)
                if item.get("parentReference",{}).get("id") != folder["id"]:
                    raise ImportFailure("DestinationParentMismatch")
                return item
        except ImportFailure as error:
            if error.code == "HTTP404":
                if (self.state.get("sync") in ("history","changes") and not expand_versions
                        and "~" in path.rsplit("/",1)[-1]):
                    from path_identity import existing_tilde
                    return existing_tilde(self,path)
                return None
            raise

    def copy(self, save):
        job_gate.check(self, force=True)
        frozen = self.saved("library-inventory.json")
        selection_scope.inventory(self,frozen)
        claim_destination(self.blobs, self.state)
        progress = self.progress()
        if not library_batches.accepts(frozen, self.settings(), self.state["versionmode"]):
            raise ImportFailure("VersionSettingsChanged")
        if "pageSize" in frozen:
            return library_batches.copy(self, frozen, progress, save, DestinationReader(self))
        if frozen["folders"]:
            source = self.source()
            for folder in frozen["folders"]:
                job_gate.check(self)
                selection_scope.member(self,folder,folder=True,current=vars(self).get("scope_source"))
                found = source.metadata(GRAPH + "/drives/" + segment(self.state["sourcedrive"]) +
                                        "/items/" + segment(folder["id"]) + "?$select=eTag")
                if found["eTag"] != folder["etag"]:
                    raise ImportFailure("SourceFolderChangedSincePreview")
        # Preview rows and execution outcomes are separate durable records.
        outcomes = progress.setdefault("outcomes", {})
        if "" not in progress["folders"]:
            root = self.optional_item("")
            if not root or "folder" not in root:
                raise ImportFailure("DestinationRootUnavailable")
            progress["folders"][""] = {"id":root["id"], "created":False}
        for folder in frozen["folders"]:
            job_gate.check(self)
            path = folder["path"]
            if path in progress["folders"]:
                continue
            if not self.prepare_folder(progress, path):
                return
            self.checkpoint(progress)
        if frozen["folders"] and not progress.get("folderfieldschecked"):
            try:
                columns = folder_metadata.schema(DestinationReader(self), self.state["destsite"], self.state["destdrive"])
            except (ImportFailure, ValueError):
                columns = {}
                folder_metadata.warning(progress["warnings"], "", "*", "schema", "DestinationFolderSchemaUnavailable")
            for folder in frozen["folders"]:
                job_gate.check(self)
                target = progress["folders"][folder["path"]]
                if not target.get("blocked") and not folder.get("shell"):
                    folder_metadata.apply(self, self.state["destdrive"], folder, target, columns, progress["warnings"])
            progress["folderfieldschecked"] = True
            self.checkpoint(progress)
        if frozen.get("inline"):
            progress["inline"] = True
        deadline = time.monotonic() + 100
        for row in library_batches.selected_rows(frozen["documents"], self.state["versionmode"]):
            job_gate.check(self)
            if outcomes.get(row["id"], {}).get("outcome") == "indeterminate":
                break
            if outcomes.get(row["id"], {}).get("outcome"):
                continue
            selection_scope.member(self,row,current=vars(self).get("scope_source"))
            self.process_document(row, progress)
            self.checkpoint(progress)
            if (not progress.get("inline") or outcomes[row["id"]].get("outcome") in (None, "indeterminate")
                    or time.monotonic() >= deadline or len(outcomes) == len(frozen["documents"])):
                break
            self.summary(save, frozen, progress)
        self.summary(save, frozen, progress)

    def prepare_folder(self, progress, path):
        parent, _, name = path.rpartition("/")
        existing = self.optional_item(path)
        if existing and "folder" not in existing:
            progress["folders"][path] = {"blocked":True}
            progress["warnings"][path + ":folder"] = "DestinationFolderConflict"
        elif existing:
            progress["folders"][path] = {"id":existing["id"], "created":False,
                                         "nameverified":existing.get("name")==name}
        elif progress["folders"][parent].get("blocked"):
            progress["folders"][path] = {"blocked":True}
        else:
            destination_location.verify_parent(self, parent, progress["folders"][parent]["id"])
            try:
                result = self.request("create-library-folder", GRAPH + "/drives/" + segment(self.state["destdrive"]) +
                    "/items/" + segment(progress["folders"][parent]["id"]) + "/children",
                    {"name":name, "folder":{}, "@microsoft.graph.conflictBehavior":"fail"})
                progress["folders"][path] = {"id":result["id"], "created":True,
                                             "nameverified":result.get("name")==name}
            except ImportFailure as error:
                if error.code != "HTTP409":
                    raise
                return False  # Re-read a racing creation on the next leased delivery.
        return True

    def process_document(self, row, progress):
        selection_scope.member(self,row)
        if selection_scope.selected(self.state) and not progress.get("inline"):
            raise ImportFailure("InvalidSelection")
        # A filtered package shares each result with the durable checkpoint,
        # but has its own mapping. Preserve that shared result on errors too.
        result = progress["outcomes"].setdefault(row["id"], {})
        parent = row["path"].rpartition("/")[0]
        if progress["folders"][parent].get("blocked"):
            result.update(outcome="conflicted", reason="DestinationFolderConflict")
        else:
            try:
                self.document(row, progress)
            except ImportFailure as error:
                if error.code in ("HTTP408", "HTTP429", "HTTP500", "HTTP502", "HTTP503", "HTTP504"):
                    raise
                result.update(outcome="failed", reason=error.code)
            except ValueError as error:
                if (not row.get("workid","").endswith("/individual")
                        or result.get("import",{}).get("phase") != "preparing"
                        or str(error) not in ("Revision size changed or transfer was incomplete",
                                              "Source file changed during inventory")):
                    raise
                result.update(outcome="failed",reason="UnstableRevisionRead")
            except LocalBackoff:
                raise
            except urllib.error.HTTPError as error:
                code = "HTTP" + str(error.code)
                delay = (error.headers or {}).get("Retry-After", "")
                error.close()
                if code in ("HTTP408", "HTTP429", "HTTP500", "HTTP502", "HTTP503", "HTTP504"):
                    raise ImportFailure(code, delay) from None
                result.update(outcome="failed", reason=code)

    def baseline_blob(self, row, mode=None):
        key = ":".join((self.state["sourcetenant"], self.state["sourcedrive"], row["id"],
                        self.state["desttenant"], self.state["destdrive"], mode or self.state["versionmode"], row["path"]))
        if location := destination_location.binding(self.state):
            key = json.dumps([key, location], sort_keys=True)
        return self.blobs.get_blob_client("jobs", "library-baselines/" + hashlib.sha256(key.encode()).hexdigest() + ".json")

    def publication_reads(self,source,url,row):
        """Join the two live observations before a conditional move can start."""
        pressure=getattr(source,"pressure",None)
        pool=vars(pressure).get("source_reads") if pressure else None
        stats=vars(self).get("publication_times")
        def read_source():
            with timed(stats,"pubsource"):
                return pool.metadata(source,url) if pool is not None else source.metadata(url)
        readers=vars(self).get("paired_reads")
        if (readers is None or pool is None or pressure is not getattr(self.guard,"pressure",None)
                or pressure.low or pressure.status or stats is None):
            return read_source(),False,None
        pressure.check()
        start=time.perf_counter_ns()
        task=readers.submit(read_source)
        try:
            existing=self.optional_item(row["path"])
        finally:
            # Drain the source reader even on a failed path lookup. A hard
            # limit from either tenant takes precedence over a local error.
            try:
                current=task.result()
            finally:
                pressure.check()
        elapsed=time.perf_counter_ns()-start
        add(stats,"puboverlap",max(0,stats["pubsource"]+stats.get("pubpath",0)-elapsed))
        # A long source GET must not age an early absence observation.
        # A visible item always goes to the ordinary identity check.
        return current,existing is not None or elapsed<=1_000_000_000,existing

    def document(self, row, progress):
        outcomes = progress["outcomes"]
        outcome = outcomes.setdefault(row["id"], {})
        if "import" in outcome:
            selection_scope.child(self,outcome["import"],row=row)
        if "import" in outcome and outcome["import"]["phase"] in ("dispatching", "submitted"):
            child = library_document.advance(self, progress, outcome, outcome["import"])
            if child["phase"] in ("dispatching", "submitted"):
                return
            if child["phase"] == "indeterminate":
                outcome.update(outcome="indeterminate", reason="ChildImportUncertain")
                return
        already_verified = progress.get("inline") and outcome.get("import",{}).get("phase") == "verified"
        if already_verified and self.state.get("copyflow"):
            # The package already checked the source at submission. Reuse its
            # receipt. A resumed move may have reached the destination.
            child = DocumentImport(outcome["import"], self.blobs, self.credential)
            child.guard = getattr(self, "guard", None)
            resumed = outcome.get("publishing") and not vars(self).get("first_placement")
            existing = self.optional_item(row["path"]) if resumed else None
            if not outcome.get("publishing"):
                outcome["publishing"] = True
                self.checkpoint(progress)
            self.publish(row, progress, child, existing)
            return
        fields = "eTag"
        if row.get("deltaparent"):
            fields += ",id,name,parentReference,file,remoteItem,size"
        url = GRAPH + "/drives/" + segment(self.state["sourcedrive"]) + "/items/" + segment(row["id"]) + "?$select=" + fields
        from dispatch_check import fresh_publication
        fresh=(already_verified and outcome.get("publishing") and not outcome.get("previous")
               and outcome["import"].get("trustImport") is True and fresh_publication(self,row))
        path_read=False
        if fresh:
            self.used_publication_source=True
        else:
            current,path_read,existing=self.publication_reads(self.source(),url,row)
            fresh=current["eTag"]==row["etag"] and matches_delta_file(row,current,self.state["sourcedrive"])
        if not fresh:
            if outcome.get("previous", {}).get("parked"):
                replacement.restore(self, progress, row)
            if outcome.get("child"):
                child = outcome.get("import") or job_control.control_state(self.blobs.get_container_client(
                    "spmove-job-" + outcome["child"]).get_container_properties().metadata)
                if child["phase"] in ("dispatching", "submitted") or ("import" not in outcome and child["phase"] in ("requested", "preparing")):
                    return
                if child["phase"] == "indeterminate":
                    outcome.update(outcome="indeterminate", reason="ChildImportUncertain")
                    return
            outcome.update(outcome="failed", reason="SourceChangedSincePreview")
            return
        if not path_read:
            existing = self.optional_item(row["path"])
        if not outcome.get("child") and existing:
            replacement.classify(self, row, existing, outcome)
            if outcome.get("outcome"):
                return
        child_id = str(uuid5(UUID(self.job), row.get("workid", row["id"])))
        initial = dict(library_document.import_context(self.state), job=child_id, kind="library-document", parent=self.job, phase="requested",
            sourceitem=row["id"], sourceetag=row["etag"], file=quote(row["path"].rsplit("/", 1)[-1], safe=""), encodedfile="yes")
        selection_scope.bind_child(self,row,initial)
        for key in ("ended", "selected", "selectedbytes", "compatible", "scanned", "cleaned"):
            initial.pop(key, None)
        initial.pop("ratewindow",None)
        if self.state.get("copyflow") or vars(self).get("transfer_limits",{}).get("trustImport") is True:
            initial["trustImport"]=True
            if outcome.get("previous"):
                initial["replacement"]=True
        if progress.get("inline"):
            child_state = library_document.advance(self, progress, outcome, initial)
            if child_state["phase"] == "verified" and not already_verified and not self.state.get("copyflow"):
                fresh = self.source().metadata(GRAPH + "/drives/" + segment(self.state["sourcedrive"]) +
                                               "/items/" + segment(row["id"]) + "?$select=eTag")
                if fresh["eTag"] != row["etag"]:
                    outcome.update(outcome="failed", reason="SourceChangedSincePreview")
                    return
                existing = self.optional_item(row["path"])
        else:
            control = self.blobs.get_container_client("spmove-job-" + child_id)
            try:
                child_state = job_control.control_state(control.get_container_properties().metadata)
            except ResourceNotFoundError:
                job_gate.check(self, force=True)
                child_state = initial
                self.blobs.create_container("spmove-job-" + child_id, metadata=job_control.control_record(child_state))
        outcome["child"] = child_id
        if child_state["phase"] == "indeterminate":
            outcome.update(outcome="indeterminate", reason="ChildImportUncertain")
        elif child_state["phase"] in ("failed", "mismatch"):
            outcome.update(outcome="failed", reason=child_state.get("error") or child_state["phase"])
        elif child_state["phase"] == "verified":
            if not outcome.get("publishing"):
                outcome["publishing"] = True
                self.checkpoint(progress)
            child = DocumentImport(child_state, self.blobs, self.credential)
            child.guard = getattr(self,"guard",None)
            with timed(progress.get("sync",{}).get("solo") if not child_state.get("package") else None,"publish"):
                self.publish(row, progress, child, existing)

    def revalidate(self, child, item, *, publication=False):
        if child.state.get("trustImport") is True:
            from import_metadata import matches
            return matches(child, item, self.state["destdrive"])
        graph = SourceGraph.__new__(SourceGraph)
        graph.side = "destination"
        graph.pressure = getattr(getattr(self,"guard",None),"pressure",None)
        graph.http, graph.token = self.http, self.credential.get_token("https://graph.microsoft.com/.default").token
        site,drive=self.state["destsite"],self.state["destdrive"]
        guard=getattr(self,"guard",None)
        if (publication and self.state.get("sync")=="current" and self.state["versionmode"]=="current"
                and child.state.get("package") and child.state.get("phase")=="verified"
                and item.get("eTag") and "file" in item and "size" in item and not item.get("remoteItem")
                and getattr(guard,"verify_credential",None) is self.credential and self.credential is not None):
            # The final path read in publish() supplies the mandatory second
            # ETag/identity check. No byte, version or author check is skipped.
            graph._validated_drive=getattr(guard,"verified_drive",None)
            validate_drive(graph,site,drive)
            guard.verified_drive=(site,drive)
            url=GRAPH+"/drives/"+segment(drive)+"/items/"+segment(item["id"])
            revisions=read_revisions(graph,url,item,"history")
        else:
            revisions=inventory(graph,site,drive,item["id"])["revisions"]
        expected = child.saved("inventory.json")["revisions"]
        if any(v.get("trustImport") for v in expected):
            return False  # A full check cannot be inferred from earlier metadata.
        verified = compare_selected(expected, revisions,
                                    child.saved("resolutions.json"), self.state["versionmode"])["verified"]
        if verified and self.state["versionmode"] == "current" and len(revisions) == 1:
            child.verified_label = revisions[0]["label"]
        return verified

    def unchanged_content(self, child, staged, final):
        """Check staged evidence against the same file after an acknowledged move."""
        proof = child.state.get("contentproof")
        if (self.state.get("sync")!="current" or self.state.get("versionmode")!="current"
                or not proof or not staged or not final or not child.state.get("package")
                or child.state.get("phase")!="verified" or not proof.get("ctag")
                or not proof.get("etag") or proof["etag"]!=staged.get("eTag")
                or not final.get("eTag") or not proof.get("id")
                or staged.get("cTag")!=proof["ctag"] or not final.get("cTag")
                or any(item.get("id")!=proof["id"] for item in (staged,final))):
            return False
        # The staging ETag binds this read to the verified revision. For an
        # unselected metadata check the move may advance the content tag.
        before,after=quick_xor(staged),quick_xor(final)
        if before and after and before!=after:
            return False
        if final["cTag"]!=proof["ctag"] and (child.state.get("assurance")!="metadata"
                or not before or before!=after or staged.get("size")!=final.get("size")):
            return False
        observed=proof["revision"]
        if final.get("size")!=observed["bytes"] or (child.state.get("assurance")!="metadata"
                and len(observed.get("sha256",""))!=64):
            return False
        url=GRAPH+"/drives/"+segment(self.state["destdrive"])+"/items/"+segment(final["id"])+"/versions?$top=2"
        try:
            page=self.request("published-revisions",url)
        except ImportFailure as error:
            if error.code not in ("HTTP400","HTTP404"):
                raise
            return False
        if page.get("@odata.nextLink") or len(page.get("value",[]))!=1:
            return False
        version=page["value"][0]
        try:
            if (version["id"]!=observed["label"] or version["size"]!=observed["bytes"]
                    or revision_author(version)!=observed["authorId"]
                    or utc_instant(version["lastModifiedDateTime"])!=observed["utc"]):
                return False
        except (ValueError, KeyError, TypeError):
            return False
        child.verified_label=observed["label"]
        return True

    def publish(self, row, progress, child, existing):
        selection_scope.publication(self,child.state,row)
        outcome = progress["outcomes"][row["id"]]
        intent = child.saved("intent.json")
        wanted = intent["target"]["fileId"]
        if self.state.get("copyflow"):
            from service_copy import place
            place(self, child, row, progress, intent, existing)
            return
        previous = outcome.get("previous")
        if previous and existing and existing["id"] == previous["id"]:
            if existing.get("eTag") != previous["etag"] or previous.get("parked"):
                outcome.update(outcome="conflicted", reason="DestinationChangedBeforePublish",
                               conflictStage="previousParked" if previous.get("parked") else "previousETag")
                return
            old, existing = existing, None
        else:
            old = None
        if existing and existing.get("sharepointIds", {}).get("listItemUniqueId") != wanted:
            outcome.update(outcome="conflicted", reason="DestinationChangedBeforePublish",
                           conflictStage="targetOccupied")
            return
        base = GRAPH + "/drives/" + segment(self.state["destdrive"])
        staged = None
        acknowledged = False
        if not existing:
            from staging_index import current_media,move_observation,publication_item,staged_by_name
            if not previous and child.state.get("package"):
                staged=current_media(self,child,intent,row)
                if staged is not None:
                    outcome["mediaById"]=True
                else:
                    staged = publication_item(vars(self).get("publication_index"),child,intent,row)
            if staged is None:
                staged=staged_by_name(child,intent)
            if staged is None:
                fields="id,eTag,cTag,size,file,sharepointIds"
                if "section_delivery" in vars(self) or child.state.get("serviceConfirmed"):
                    fields+=",name,parentReference,publication,malware,remoteItem,folder,package,deleted"
                staged = self.request("read-staged-file", base + "/items/" + segment(intent["folderId"]) + ":/" + segment(intent["name"]) +
                                      "?$select="+fields)
            elif not outcome.get("mediaById"):
                outcome["publicationlisted"] = True
            if staged.get("sharepointIds", {}).get("listItemUniqueId") != wanted:
                raise ImportFailure("StagedIdentityMismatch")
            directory = row["path"].rpartition("/")[0]
            parent = progress["folders"][directory]["id"]
            destination_location.verify_parent(self, directory, parent)
            if child.state.get("serviceConfirmed"):
                if (previous or not import_receipt.staging_file(staged, intent) or staged["id"] != child.state.get("stagedid")
                        or staged["eTag"] != child.state.get("destinationetag")
                        or staged["cTag"] != child.state.get("stagedctag")
                        or staged["size"] != import_receipt.stage_size(child.state, row["versions"][0]["bytes"])):
                    raise ImportFailure("VerifiedStagingChanged")
            if "section_delivery" in vars(self):
                from section_lock import verify
                verify(self,row,child,intent,staged,parent)
            if not child.state.get("destinationetag") or not staged.get("eTag"):
                raise ImportFailure("VerifiedStagingChanged")
            if staged["eTag"] != child.state["destinationetag"]:
                if not progress.get("inline") or not self.revalidate(child, staged):
                    raise ImportFailure("VerifiedStagingChanged")
                # The conditional move still requires this exact rechecked ETag.
                outcome["rechecked"] = True
            if previous and child.state.get("trustImport") and not self.revalidate(child, staged):
                outcome.update(outcome="failed",reason="StagedMetadataMismatch")
                return
            if previous:
                try:
                    replacement.park(self, progress, row, old, intent)
                except ImportFailure as error:
                    if error.code in ("HTTP409", "HTTP412", "DestinationChangedBeforePublish"):
                        outcome.update(outcome="conflicted", reason="DestinationChangedBeforePublish",
                                       conflictStage="park"+error.code if error.code.startswith("HTTP") else "previousMissing")
                        return
                    if error.code == "BackupMoveUncertain":
                        outcome.update(outcome="indeterminate", reason=error.code)
                        return
                    raise
            # Move only the verified new file; conflict=fail protects an external creation.
            try:
                moved = self.request("publish-new-file", base + "/items/" + segment(staged["id"]) +
                    "?@microsoft.graph.conflictBehavior=fail", {"parentReference":{"id":parent},
                    "name":row["path"].rsplit("/", 1)[-1]}, method="PATCH", etag=staged["eTag"])
            except ImportFailure as error:
                if error.code in ("HTTP409", "HTTP412"):
                    if previous:
                        replacement.restore(self, progress, row)
                    outcome.update(outcome="conflicted", reason="DestinationChangedBeforePublish",
                                   conflictStage="move"+error.code)
                    if error.code=="HTTP412" and not previous and outcome.get("mediaById"):
                        outcome["moveObservation"]=move_observation(self,staged,intent)
                    return
                if error.code=="HTTP423" and not previous and "section_delivery" in vars(self):
                    from section_lock import postpone
                    postpone(self,row,child,intent,staged,parent,error,time.time())
                if error.code in ("HTTP400","HTTP423"):
                    outcome["failureStage"]="publish-new-file"
                raise
            if (not previous and self.state.get("sync")=="current" and child.state.get("package")
                    and confirmed_move(moved,staged,self.state["destdrive"],parent,row["path"].rsplit("/",1)[-1],wanted)):
                # Graph can omit sharepointIds on PATCH. The exact staged Graph
                # ID was bound to this GUID before the conditional move. Require
                # the GUID independently on the final path read below.
                existing = moved
                acknowledged = True
                outcome["moveobserved"] = True
            else:
                existing = self.optional_item(row["path"])
        if not acknowledged and (not existing or existing.get("sharepointIds", {}).get("listItemUniqueId") != wanted):
            raise ImportFailure("PublishedIdentityMismatch")
        reused = not previous and not child.state.get("trustImport") and self.unchanged_content(child,staged,existing)
        if not reused and child.state.get("contentproof"):
            proof=child.state["contentproof"]
            if not staged:
                outcome["fullcheck"]="resumed"
            elif staged.get("eTag")!=proof.get("etag"):
                outcome["fullcheck"]="staging-etag"
            elif any(x.get("cTag")!=proof.get("ctag") for x in (staged,existing)):
                outcome["fullcheck"]="content-tag"
            else:
                outcome["fullcheck"]="audit"
        probe=vars(self).get("version_checks")
        by_id=acknowledged and not previous and child.state.get("trustImport") is True and "~" in row["path"].rsplit("/",1)[-1]
        candidate=probe and acknowledged and not previous and child.state.get("trustImport") is True and not by_id
        combined=None
        if candidate:
            from import_metadata import combined_check, compare_expansion
            combined=combined_check(self,row["path"],child,existing,wanted,probe)
        if combined is not None:
            verified,after=combined
        else:
            verified = reused or self.revalidate(child, existing, publication=not previous and staged is not None)
            if by_id and verified:
                # This is the mandatory final observation. A soft advisory
                # on the source must not turn it into a missing destination.
                from path_identity import anchored_item
                after,detail=anchored_item(self,row["path"],staged["id"],parent,wanted)
                if after and (after["eTag"]!=existing["eTag"] or after["cTag"]!=existing["cTag"]
                              or after["size"]!=existing["size"]):
                    after,detail=None,"changed"
                outcome["pathIdentity"]=detail
            elif candidate and verified and vars(child).get("verified_metadata"):
                after=compare_expansion(self,row["path"],child,existing,wanted,probe)
            else:
                after = self.optional_item(row["path"])
        if (verified and acknowledged and not by_id and after is None and child.state.get("trustImport") is True
                and not previous and not getattr(getattr(vars(self).get("guard"),"pressure",None),"low",False)):
            # A staging move can be acknowledged before the path is visible.
            # Repeat only the missing observation, never the move. A visible
            # different identity is final and never triggers this branch.
            fresh=self.optional_item(row["path"])
            if (confirmed_move(fresh,staged,self.state["destdrive"],parent,row["path"].rsplit("/",1)[-1],wanted)
                    and fresh.get("sharepointIds",{}).get("listItemUniqueId")==wanted):
                after=fresh
                outcome["pathVisibleOnSecondRead"]=True
        if verified and after and after["id"] == existing["id"] and after["eTag"] != existing["eTag"]:
            # A post-move metadata update can advance the ETag again. Repeat
            # the audit check only if content continuity has never been lost.
            existing = after
            reused = (reused and existing.get("sharepointIds",{}).get("listItemUniqueId")==wanted
                      and self.unchanged_content(child,staged,existing))
            if not reused and child.state.get("contentproof"):
                outcome["fullcheck"]="refresh"
            verified = reused or self.revalidate(child, existing, publication=not previous and staged is not None)
            after = self.optional_item(row["path"])
        advisory = import_receipt.observation(self, child, row, intent, progress, staged, existing, after, verified)
        needs_report = child.state.get("serviceConfirmed") and child.state.get("fields")
        if ((not verified or needs_report) and not advisory or not after
                or after["id"] != existing["id"] or after["eTag"] != existing["eTag"]
                or after.get("sharepointIds",{}).get("listItemUniqueId")!=wanted):
            if child.state.get("trustImport") is True:
                fields=vars(child).get("metadata_fields") or "identity"
                if verified:
                    if not after:
                        fields="path-missing"
                    elif after.get("id")!=existing["id"]:
                        fields="path-item"
                    elif after.get("eTag")!=existing.get("eTag"):
                        fields="etag"
                    else:
                        fields="path-guid"
                child.state["fields"]=fields
                outcome["import"]["fields"]=fields
            outcome.update(outcome="failed", reason="PublishedVerificationMismatch")
            return
        if reused:
            if (after.get("cTag")!=existing["cTag"] or after.get("size")!=existing["size"]
                    or (quick_xor(existing) and quick_xor(after)!=quick_xor(existing))):
                outcome.update(outcome="failed",reason="PublishedVerificationMismatch")
                return
            outcome["contentverified"]=("metadata" if child.state.get("assurance")=="metadata"
                                        else "staged-sha256-and-ctag")
        if child.state.get("trustImport") is True:
            outcome["contentverified"]="metadata"
        proof = dict(sourceetag=row["etag"],destinationid=existing["id"],destinationetag=existing["eTag"])
        if self.state["versionmode"] == "current" and isinstance(getattr(child,"verified_label",None),str):
            proof["destinationlabel"] = child.verified_label
        if outcome.get("contentverified")=="metadata":
            proof["metadataChild"]=child.job
            if child.state.get("trustImport") is True:
                proof["trustImport"]=True
        if child.state.get("sampled") is True:
            outcome["sampled"]=True
        if advisory:
            # Never grant a later replacement permission on the strength of a discrepancy.
            outcome.update(contentverified="service", observation=advisory)
        else:
            self.baseline_blob(row).upload_blob(json.dumps(proof).encode(), overwrite=True)
        outcome.update(written=sum(v["bytes"] for v in row["versions"]))
        if previous:
            replacement.finish(self, progress, row, existing)
        else:
            outcome["outcome"] = "created"
        if not child.state.get("lastInPackage", True):
            return
        from staging_allocation import release_empty
        warning = release_empty(self, self.state["destdrive"], intent["folderId"])
        if warning:
            progress["warnings"][row["id"] + ":staging"] = warning

    def summary(self, save, frozen, progress):
        outcomes = progress.get("outcomes", {})
        cursor = progress.get("copy", {})
        counts = {name:cursor.get(name, 0) + sum(row.get("outcome") == name for row in outcomes.values())
                  for name in ("created", "skipped", "conflicted", "failed")}
        total = frozen["documents"] if "pageSize" in frozen else len(frozen["documents"])
        done = sum(counts.values()) == total
        uncertain = any(row.get("outcome") == "indeterminate" for row in outcomes.values())
        for row in outcomes.values():
            if row.get("outcome") == "failed" and row.get("child"):
                child = row.get("import") or job_control.control_state(self.blobs.get_container_client(
                    "spmove-job-" + row["child"]).get_container_properties().metadata)
                if child["phase"] in ("dispatching", "submitted") or ("import" not in row and child["phase"] in ("requested", "preparing")):
                    done = False
                if child["phase"] == "indeterminate":
                    uncertain = True
        phase = "indeterminate" if uncertain else "completed" if done else "preparing"
        save(phase, stage="copy", retries="0", retryafter="", **{key:str(value) for key,value in counts.items()}, updated="0",
             writtenbytes=str(cursor.get("writtenbytes", 0) + sum(row.get("written", 0) for row in outcomes.values())),
             warnings=str(cursor.get("warnings", 0) + len(progress["warnings"])), error="ChildImportUncertain" if uncertain else "")
        if done and not uncertain and self.state.get("parserrestore") != "pending" and not job_gate.of(self):
            release_destination(self.blobs, self.state)
