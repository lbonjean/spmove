"""Run the controlled import against the two explicitly selected SharePoint sites."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from http.client import HTTPException
import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import UUID, uuid5

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import ContainerClient, ContentSettings
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from checkpoint import stage_revision
import job_gate
from copy_timing import timed, add
from copy_pressure import CoordinatorPressure, LocalBackoff, Pressure
from copy_pressure import width
from author_resolution import DirectoryUnavailable, resolve_revisions
from migration_manifest import package_manifests
from source_inventory import GRAPH, SourceGraph, find_acceptance_fixture, find_document, inventory, segment, transfer_opener
from version_comparison import compare_selected


class TrialError(Exception):
    def __init__(self, code, retry_after=""):
        self.code = code
        self.retry_after = retry_after
        super().__init__(code)


def status_error_category(response):
    """Keep only the documented progress error codes, never the error text."""
    try:
        body=json.loads(response.read(8192))
        value=body.get("error",body.get("odata.error",{})).get("code","")
        code=str(value).partition(",")[0].strip()
        return {"-2147213145":"JobNotFound","-2147213146":"JobStatusExpired"}.get(code,"Internal")
    except (ValueError,TypeError,AttributeError,OSError,HTTPException,RecursionError):
        return "Internal"


class Trial:
    def __init__(self, state, blobs, credential):
        self.job = str(UUID(state["job"]))
        self.state = dict(state)
        if state.get("encodedfile") == "yes":
            self.state["file"] = urllib.parse.unquote(state["file"])
        self.blobs = blobs
        self.credential = credential
        self.site = state["site"].rstrip("/")
        parsed = urllib.parse.urlsplit(self.site)
        if (parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".sharepoint.com")
                or parsed.netloc != parsed.hostname or parsed.query or parsed.fragment):
            raise TrialError("InvalidTarget")
        self.origin = "https://" + parsed.hostname
        self.web_path = parsed.path
        self.operation = "preflight"
        self.http = transfer_opener()

    def request(self, operation, url, body=None, *, method=None, etag=None, dispatch=None, page_totals=None):
        self.operation = operation
        pressure = getattr(getattr(self,"guard",None),"pressure",None)
        if pressure:
            pressure.check()
        if (body is not None or method not in (None, "GET")) and getattr(self, "guard", None):
            self.guard()
        for field, setting in (("sourcetenant", "SOURCE_TENANT_ID"), ("desttenant", "DESTINATION_TENANT_ID"),
                               ("sourceclient", "SOURCE_CLIENT_ID"), ("destclient", "AZURE_CLIENT_ID")):
            if self.state.get(field) and self.state[field].casefold() != os.environ[setting].casefold():
                raise TrialError("JobIdentityConfigurationChanged")
        if url.startswith(GRAPH + "/"):
            resource = "https://graph.microsoft.com"
        elif url.startswith(self.site + "/_api/"):
            resource = self.origin
        else:
            raise TrialError("InvalidResource")
        category = ("destination-sharepoint" if resource==self.origin else
                    "destination-write" if body is not None or method not in (None,"GET") else "destination-info")
        token = self.credential.get_token(resource + "/.default").token
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, method=method, headers={
            "Content-Type": "application/json;odata=nometadata", "Accept": "application/json;odata=nometadata"
            if resource == self.origin else "application/json"})
        request.add_unredirected_header("Authorization", "Bearer " + token)
        if etag:
            request.add_header("If-Match", etag)
        create_url=self.site+"/_api/site/CreateMigrationJobEncrypted"
        gate = job_gate.of(self)
        reservation = nullcontext()
        if operation=="create-migration-job" or dispatch is not None or url==create_url:
            if (operation!="create-migration-job" or url!=create_url
                    or not callable(dispatch) or not data or request.get_method()!="POST" or etag):
                raise TrialError("InvalidDispatchState")
            # A local quota gate or token acquisition can stop this delivery
            # without a POST. Save the intent only at the transport boundary.
            if pressure:
                pressure.check()
            if gate is not None:
                gate.dispatch(self.job, dispatch, self.guard)
            else:
                dispatch("dispatching")
                if getattr(self,"guard",None):
                    self.guard()
        elif gate is not None and request.get_method() != "GET":
            # These conditional moves and cleanup belong to an already admitted
            # import. A fresh folder or an independent metadata write does not.
            protected = etag and (
                method == "PATCH" and operation in ("publish-new-file", "park-verified-copy", "restore-verified-copy")
                or method == "DELETE" and operation in ("recycle-verified-backup", "remove-empty-staging-folder"))
            retired = (operation in ("recycle-retired-file", "recycle-retired-folder") and method == "DELETE"
                       and etag and gate.value["status"] == "final")
            restore = operation == "parser-update" and body == {"ParserDisabled": False}
            if operation == "resolve-mapped-user":
                gate.check()
            elif not protected and not restore and not retired:
                reservation = gate.write(self.job, operation, url, data)
        try:
            reads = vars(pressure).get("destination_reads") if pressure else None
            if (reads is not None and category == "destination-info" and not etag
                    and url.startswith(GRAPH + "/drives/") and operation in (
                        "destination-item", "sample-versions", "destination-path", "plan-folder",
                        "read-staged-file", "published-revisions")):
                if operation=="plan-folder" and page_totals is not None:
                    return reads.get(url,token,pressure,page_totals=page_totals)
                return reads.get(url, token, pressure)
            timeout=5 if operation=="observe-section-size" else 60
            with reservation, self.http.open(request, timeout=timeout) as response:
                if pressure:
                    pressure.observe(response.status,response.headers,category)
                return {} if response.status == 204 else json.load(response)
        except LocalBackoff:
            raise
        except urllib.error.HTTPError as error:
            if pressure:
                # Only optional_item's non-root Graph path lookup expects
                # absence. Preserve all error handling and the quota reset.
                if (error.code==404 and operation=="destination-path" and category=="destination-info"
                        and isinstance(pressure,CoordinatorPressure)
                        and vars(pressure.job).get("queue_coordinator") is True
                        and url.startswith(GRAPH+"/drives/"+segment(self.state["destdrive"])+"/root:/")):
                    category="destination-absent"
                pressure.observe(error.code,error.headers,category)
            delay = (error.headers or {}).get("Retry-After", "")
            failure=TrialError("HTTP" + str(error.code), delay)
            if operation=="migration-progress" and error.code==500:
                failure.status_category=status_error_category(error)
            if operation=="publish-new-file" and error.code==423 and "section_delivery" in vars(self):
                from section_lock import refusal
                failure.lock_code=refusal(error)
            if (operation=="publish-new-file" and method=="PATCH" and etag and category=="destination-write"
                    and error.code in (429,503) and isinstance(pressure,Pressure)
                    and vars(pressure).get("publishing") is True):
                from graph_refusal import observe_move
                observe_move(pressure,error,delay)
            error.close()
            raise failure from None

    def report(self, name, data):
        blob = self.blobs.get_blob_client("jobs", self.job + "/" + name)
        try:
            blob.upload_blob(json.dumps(data).encode(), overwrite=False)
        except ResourceExistsError:
            if self.saved(name) != data:
                raise TrialError("JobEvidenceChanged") from None

    def saved(self, name):
        # The same immutable records are read during staging checks and final
        # publication. Only the leased verifier supplies this in-memory store.
        evidence = getattr(getattr(self,"guard",None),"publication_evidence",None)
        records = None
        if (isinstance(evidence,dict) and self.state.get("package")==evidence["package"]
                and self.state.get("trustImport") is True and name in ("intent.json","inventory.json")):
            records = evidence["records"]
            key = (self.job,name)
            if key in records:
                return json.loads(records[key])
        raw = self.blobs.get_blob_client("jobs", self.job + "/" + name).download_blob().readall()
        result = json.loads(raw)
        if records is not None and len(raw)<=16384:
            records[key]=raw
        return result

    def destination_drive(self):
        graph_site = self.request("graph-site", GRAPH + "/sites/" + self.origin[8:] + ":" + self.web_path)
        if graph_site["webUrl"].rstrip("/") != self.site:
            raise TrialError("SiteMismatch")
        if self.state.get("destsite") and graph_site["id"] != self.state["destsite"]:
            raise TrialError("SiteMismatch")
        drive_url = GRAPH + "/sites/" + segment(graph_site["id"]) + "/drive"
        if self.state.get("destdrive"):
            available = self.request("destination-libraries", GRAPH + "/sites/" + segment(graph_site["id"]) + "/drives")
            if self.state["destdrive"] not in [d["id"] for d in available["value"]]:
                raise TrialError("UnexpectedDestinationLibrary")
            drive_url = GRAPH + "/drives/" + segment(self.state["destdrive"])
        return graph_site,drive_url

    def staging_folder(self,drive_id,*,create=True):
        try:
            return self.saved("folder.json")
        except ResourceNotFoundError:
            if not create:
                raise TrialError("MissingStagingFolder") from None
        created = self.request("create-trial-folder", GRAPH + "/drives/" + segment(drive_id) + "/root/children",
                               {"name": "spmove-" + self.job, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"})
        folder = {"id": created["id"], "webUrl": created["webUrl"]}
        self.report("folder.json", folder)
        return folder

    def submit(self, save):
        job_gate.check(self, force=True)
        stats = getattr(self,"timing",None)
        with timed(stats,"targetsetup"):
            api = self.site + "/_api"
            graph_site,drive_url = self.destination_drive()
        members = getattr(self, "members", [self])
        def finish_setup():
            with timed(stats,"targetsetup"):
                drive = self.request("graph-library", drive_url)
                library = self.request("graph-list", drive_url + "/list?$select=id,webUrl")
                web = self.request("sharepoint-web", api + "/web?$select=Id,ServerRelativeUrl,UIVersion")
                settings = self.request("library-settings", api + "/web/lists(guid'" + str(UUID(library["id"])) +
                                        "')?$select=EnableVersioning,EnableMinorVersions,MajorVersionLimit")
                if not settings["EnableVersioning"]:
                    raise TrialError("VersioningDisabled")
            self.operation = "source-inventory"
            with timed(stats,"sourceauth"):
                source = SourceGraph(os.environ["SOURCE_TENANT_ID"], os.environ["SOURCE_CLIENT_ID"],
                                     os.environ["SOURCE_CLIENT_SECRET"])
            return drive,library,web,settings,source

        setup,prepared = setup_with_evidence(self,members,finish_setup,stats)
        drive,library,web,settings,source = setup
        mode = self.state.get("versionmode", "history")
        source.pressure = getattr(getattr(self,"guard",None),"pressure",None)
        if gate := job_gate.of(self):
            source.read_boundary = gate.check
        if self.state.get("kind") == "library-document":
            buffer = {"remaining":16*1024*1024, "payloads":{}}
            for member in members:
                member.buffer = buffer
        # The submitter is fixed for a single submission.
        submitters = {}
        for member in members:
            member.submitters = submitters
        blob_lanes=4
        if getattr(self,"prepared_package",False):
            blob_lanes=azure_width(self,source.pressure)
            if prepared is None:
                with timed(stats,"evidence"):
                    prepared = prepared_evidence(members,workers=blob_lanes)
        elif len(members) > 1 and mode == "current":
            prepared = prepare_current(members, source, api, settings,stats)
        else:
            prepared = [child.prepare_source(source, api, settings, save if child is self else lambda *a, **k: None)
                        for child in members]
        with timed(stats,"provision"):
            job_gate.check(self, force=True)
            provision = self.request("provision-import-containers", api + "/site/ProvisionMigrationContainers", {})
            if "ProvisionMigrationContainers" in provision:
                provision = provision["ProvisionMigrationContainers"]
            key = base64.b64decode(provision["EncryptionKey"], validate=True)
            if len(key) != 32:
                raise TrialError("InvalidPackageKey")
            content = package_container(provision["DataContainerUri"])
            manifests = package_container(provision["MetadataContainerUri"])
        try:
            # Keep parallel timings private to each member until all uploads join.
            if stats is not None:
                for member in members:
                    if member is not self:
                        member.timing = {}
            with timed(stats,"stage"):
                if len(members)>1 and mode=="current":
                    if blob_lanes>4:
                        blob_lanes=azure_width(self,source.pressure,prepared)
                        self.progress["package"]["blobLanes"]=blob_lanes
                    payloads = stage_current(self, members, prepared, source, content, key, drive, workers=blob_lanes)
                else:
                    payloads = []
                    for child, (source_rows, resolved) in zip(members, prepared):
                        staged = child.stage_content(source, source_rows, content, key, drive,
                                                     self.job, "" if child is self else child.job + "-")
                        payloads.append((source_rows, staged, resolved))
            for member in members:
                add(stats,"crypto",getattr(member,"cipher_ns",0))
                if stats is not None and member is not self:
                    for metric, elapsed in member.timing.items():
                        add(stats,metric,elapsed)
            with timed(stats,"targetfolder"):
                early = getattr(self,"prepared_package",False) and self.progress["package"].get("folderReady") is True
                folder = self.staging_folder(drive["id"],create=not early)
                fields = "id,name,webUrl,sharepointIds,folder,parentReference,remoteItem" if early else "sharepointIds"
                item = self.request("resolve-trial-folder", GRAPH + "/drives/" + segment(drive["id"]) + "/items/" +
                                   segment(folder["id"]) + "?$select=" + fields)
                ids = item["sharepointIds"]
                if early:
                    from staging_allocation import validate_folder
                    validate_folder(self.job,drive,folder,item)
                folder_path = urllib.parse.unquote(urllib.parse.urlsplit(folder["webUrl"]).path)
                list_path = urllib.parse.unquote(urllib.parse.urlsplit(drive["webUrl"]).path)
                if not folder_path.startswith(self.web_path + "/"):
                    raise TrialError("DestinationPathMismatch")
                try:
                    target = self.saved("target.json")
                except ResourceNotFoundError:
                    newest = self.request("destination-item-number", api + "/web/lists(guid'" + str(UUID(library["id"])) +
                                          "')/items?$select=Id&$orderby=Id%20desc&$top=1")["value"]
                    root = self.request("library-root", api + "/web/lists(guid'" + str(UUID(library["id"])) +
                                        "')/RootFolder?$select=UniqueId")
                    first = max(int(entry["Id"]) for entry in newest) + 1
                    ordered=(getattr(self,"prepared_package",False) and mode=="current"
                             and self.state.get("sync")=="current" and self.state.get("trustImport") is True
                             and (self.progress["package"].get("orderTrial") is True
                                  or self.progress["package"].get("preferredOrder") is True)
                             and not self.progress["package"].get("deferred")
                             and 64<=len(members)<=249)
                    gap=0
                    if getattr(self,"prepared_package",False):
                        from pipeline_store import reserve
                        if ordered and self.progress["package"].get("spacedOrder") is True:
                            from pipeline_buffer import MAX_PACKAGES
                            gap=MAX_PACKAGES
                        first = reserve(self.job_owner,first,len(members),ids.get("listItemId"),gap=gap)
                    target = dict(rootFolderId=root["UniqueId"], itemNumber=first, siteUrl=self.site, webPath=self.web_path, webId=web["Id"], listId=library["id"],
                                  folderId=ids["listItemUniqueId"], fileId=str(uuid5(UUID(self.job), self.state["file"])),
                                  folderPath=folder_path, listPath=list_path, relativeFolder=folder_path[len(self.web_path)+1:],
                                  name=self.state["file"], buildVersion="16.0.0.0", databaseVersion="11552",
                                  siteVersion=str(web["UIVersion"]))
                    if ordered:
                        # The immutable target fixes the XML order on redelivery.
                        target["highestFirst"]=True
                        if gap:
                            target["numberGap"]=gap
                    self.report("target.json", target)
            with timed(stats,"manifest"):
                job_gate.check(self, force=True)
                self.operation = "stage-manifests"
                documents = []
                from staging_names import assign
                leaves = (assign(members) if mode=="current" and self.state.get("sync")=="current"
                          else (child.state["file"] for child in members))
                for number, (child,payload,leaf) in enumerate(zip(members,payloads,leaves,strict=True)):
                    destination = dict(target, itemNumber=target["itemNumber"] + number, name=leaf,
                                       fileId=str(uuid5(UUID(child.job), child.state["file"])))
                    documents.append((destination, *payload))
                queued_current=(getattr(self,"prepared_package",False) and mode=="current"
                                and self.state.get("sync")=="current")
                save_intents(members,documents,drive["id"],folder["id"],graph_site["id"],
                             parallel=queued_current,workers=min(blob_lanes,azure_width(self,source.pressure)))
                if queued_current:
                    self.progress["package"]["firstNumber"]=target["itemNumber"]
                    if target.get("highestFirst") is True:
                        self.progress["package"]["highestFirst"]=True
                        if target.get("numberGap"):
                            self.progress["package"]["numberGap"]=target["numberGap"]
                files = package_manifests(documents, mode=mode)
                compare = queued_current and manifest_trial(self, source.pressure, len(members), files)
                stage_manifests(self, files, manifests, key, stats, compare=compare)
            with timed(stats,"sourcetag"):
                job_gate.check(self, force=True)
                progress = None
                if (getattr(self,"prepared_package",False) and mode=="current"
                        and self.job_owner.state.get("sync")=="current"):
                    progress = self.progress
                verify_before_dispatch(source,members,progress)
            with timed(stats,"dispatch"):
                result = self.request("create-migration-job", api + "/site/CreateMigrationJobEncrypted",
                                      {"gWebId": web["Id"], "azureContainerSourceUri": provision["DataContainerUri"],
                                       "azureContainerManifestUri": provision["MetadataContainerUri"], "azureQueueReportUri": None,
                                       "options": {"AES256CBCKey": provision["EncryptionKey"]}},dispatch=save)
            job_id = result.get("value") or result.get("CreateMigrationJobEncrypted")
            save("submitted", importid=str(UUID(job_id)))
            if self.state.get("kind") == "library-document":
                return
            # The log container and decryption key are available only in this invocation.
            try:
                trace = migration_trace(manifests, key)
                if trace:
                    save("submitted", trace=trace)
            except Exception:
                # The durable progress endpoint still owns the outcome.
                pass
        finally:
            manifests.close()
            content.close()

    def author_map(self):
        try:
            mapping = json.loads(self.blobs.get_blob_client("jobs", "author-map.json").download_blob().readall())
        except ResourceNotFoundError:
            mapping = {}
        if self.state.get("authormapjob"):
            reference = str(UUID(self.state["authormapjob"])) + "/author-map.json"
            approved = json.loads(self.blobs.get_blob_client("jobs", reference).download_blob().readall())
            for tenant, entries in approved.items():
                target_map = mapping.setdefault(tenant, {})
                for source_id, target_account in entries.items():
                    if source_id in target_map and target_map[source_id] != target_account:
                        raise TrialError("ExistingMappingConflict")
                    target_map[source_id] = target_account
        return mapping

    def prepare_source(self, source, api, settings, save, source_rows=None, *, saved_maps=None):
        site_id = self.state.get("sourcesite") or os.environ["SOURCE_SITE_ID"]
        if self.state.get("scanfixture") == "yes":
            fixture = find_acceptance_fixture(source, site_id)
            self.report("fixture.json", fixture)
            save("preparing", inspected=str(fixture["inspected"]),
                 candidate=urllib.parse.quote(fixture["candidate"] or "", safe=""))
        if self.state.get("sourcedrive"):
            drive_id = self.state["sourcedrive"]
            item_id = self.state.get("sourceitem") or source.metadata(GRAPH + "/drives/" + segment(drive_id) + "/root:/" +
                                      segment(self.state["file"]) + "?$select=id")["id"]
        else:
            drive_id, item_id = find_document(source, site_id, self.state["file"])
        mode = self.state.get("versionmode", "history")
        if saved_maps is not None:
            # Only the queue stage consumes an immutable inventory written by download.
            if source_rows is not None or self.state.get("mapalias"):
                raise TrialError("InvalidPackageMembers")
            source_rows = self.saved("inventory.json")
            if (source_rows["siteId"], source_rows["driveId"], source_rows["itemId"]) != (site_id, drive_id, item_id):
                raise TrialError("PackageIdentityMismatch")
        elif source_rows is None:
            with timed(getattr(self,"timing",None),"source"):
                source_rows = inventory(source, site_id, drive_id, item_id, mode=mode,
                                        buffer=getattr(self,"buffer",None), expected_etag=self.state.get("sourceetag"),
                                        trust_import=self.state.get("trustImport") is True)
        rows = source_rows["revisions"]
        save("preparing", labels=",".join(r["label"] for r in rows),
             authorcount=str(len({r["authorId"] for r in rows})))
        if mode == "history" and (int(settings["MajorVersionLimit"]) < sum(r["label"].endswith(".0") for r in rows) or
                (not settings["EnableMinorVersions"] and any(not r["label"].endswith(".0") for r in rows))):
            raise TrialError("VersionSettingsIncompatible")
        if saved_maps is None:
            self.report("inventory.json", source_rows)
        login = "i:0#.f|membership|" + self.state["upn"]
        submitters = getattr(self,"submitters",{})
        lookup = (api,login,self.state["submitter"])
        if lookup not in submitters:
            user = self.request("resolve-submitter", api + "/web/ensureuser", {"logonName": login})
            if user["LoginName"].casefold() != login.casefold():
                raise TrialError("SubmitterMismatch")
            submitters[lookup] = self.package_user(user, self.state["submitter"])
        if saved_maps is None:
            mapping = self.author_map()
        else:
            # This cache belongs to one preparation delivery. Never cache alias edits.
            key = self.state.get("authormapjob") or None
            if key not in saved_maps:
                saved_maps[key] = self.author_map()
            mapping = saved_maps[key]
        requested_source = None
        if self.state.get("mapalias"):
            self.operation = "identify-source-author"
            item_url = GRAPH + "/drives/" + segment(drive_id) + "/items/" + segment(item_id)
            versions = list(source.collection(item_url + "/versions"))
            alias = self.state["mapalias"].casefold()
            matches = set()
            for version in versions:
                identity = version.get("lastModifiedBy") or {}
                user_info = identity.get("user") or {}
                claims = [user_info.get("email"), user_info.get("userPrincipalName"),
                          (identity.get("siteUser") or {}).get("loginName")]
                for claim in filter(None, claims):
                    address = claim.split("|")[-1].casefold()
                    if "@" in address and alias in (address, address.split("@")[0]):
                        matches.add(str(UUID(user_info["id"])))
            if len(matches) != 1:
                raise TrialError("SourceLoginNotUniquelyIdentified")
            requested_source = matches.pop()
            tenant_map = mapping.setdefault(os.environ["SOURCE_TENANT_ID"], {})
            entry = {"id": str(UUID(self.state["mapobject"])), "login": self.state["maplogin"]}
            if requested_source in tenant_map and tenant_map[requested_source] != entry:
                raise TrialError("ExistingMappingConflict")
            tenant_map[requested_source] = entry
            self.report("author-map.json", mapping)
        resolved = resolve_revisions(rows, os.environ["SOURCE_TENANT_ID"], mapping,
                                     submitters[lookup],
                                     self.resolve_mapping)
        self.report("resolutions.json", resolved)
        if requested_source:
            mapped = [v for v, r in resolved.items() if r["sourceAuthorId"] == requested_source]
            if not mapped or any(resolved[v]["substitution"] for v in mapped):
                raise TrialError("RequestedMappingUnresolved")
            save("preparing", mapped=",".join(mapped),
                 fallback=",".join(v for v, r in resolved.items() if r["substitution"]))

        save("preparing", mapped=",".join(v for v,r in resolved.items() if not r["substitution"]),
             fallback=",".join(v for v,r in resolved.items() if r["substitution"]))
        return source_rows, resolved

    def stage_private(self,blob,source,url,row,site_id,drive_id,item_id,destination,package_id):
        job_gate.check(self)
        if (row.get("trustImport") is True) != (self.state.get("trustImport") is True):
            raise TrialError("StagedRevisionMismatch")
        stage_revision(blob, source, url, row,
                private_identity(self,row,site_id,drive_id,item_id,destination,package_id),
                payload=getattr(self,"buffer",{}).get("payloads",{}).pop(url,None))

    def stage_content(self, source, source_rows, content, key, drive, package_id, prefix, *,
                      private_slots=None, snapshot_check=None):
        site_id, drive_id, item_id = (source_rows[k] for k in ("siteId", "driveId", "itemId"))
        mode = self.state.get("versionmode", "history")
        rows = source_rows["revisions"]
        self.operation = "stage-revisions"
        staged = {}
        item = GRAPH + "/drives/" + segment(drive_id) + "/items/" + segment(item_id)
        for i, row in enumerate(rows):
            job_gate.check(self)
            path = "/content" if i == 0 else "/versions/" + segment(row["label"]) + "/content"
            name = prefix + f"revision-{i}.dat"
            blob = self.blobs.get_blob_client("content", self.job + "/" + name)
            stats = getattr(self,"timing",None)
            snapshot=None
            if snapshot_check:
                self.guard()
                source.pressure.check()
            if snapshot_check=="direct" and not source.pressure.low:
                # Read the immutable snapshot's own metadata, not a separate
                # HEAD on the base blob before the snapshot is created.
                try:
                    with timed(stats,"privatesnapshot"):
                        snapshot=blob.create_snapshot()["snapshot"]
                except ResourceNotFoundError:
                    pass
            direct=snapshot is not None
            if not direct:
                # Only this path can need a source read. Preserve its cap.
                with timed(stats,"restage"), (private_slots if private_slots is not None else nullcontext()):
                    self.stage_private(blob,source,item+path,row,site_id,drive_id,item_id,drive["id"],package_id)
                with timed(stats,"privatesnapshot"):
                    snapshot = blob.create_snapshot()["snapshot"]
            if snapshot_check and (not isinstance(snapshot,str) or not snapshot):
                raise TrialError("StagedRevisionMismatch")
            data = self.blobs.get_blob_client("content", self.job + "/" + name, snapshot=snapshot)
            digest = None if row.get("trustImport") is True else hashlib.sha256()
            with timed(stats,"azuretransfer"):
                with timed(stats,"privateinitial"):
                    download = data.download_blob()
                if download.size != row["bytes"]:
                    raise TrialError("StagedRevisionMismatch")
                if snapshot_check:
                    expected=private_identity(self,row,site_id,drive_id,item_id,drive["id"],package_id)
                    expected["verification"]="metadata"
                    metadata=getattr(getattr(download,"properties",None),"metadata",None)
                    if metadata==expected and getattr(data,"snapshot",None)==snapshot:
                        self.snapshot_check="direct" if direct else "matched"
                    elif direct or metadata:
                        raise TrialError("StagedRevisionMismatch")
                stream = job_gate.guarded_chunks(self, download.chunks())
                overlap = (digest is None and mode == "current" and self.state.get("sync") == "current"
                           and self.state.get("package") and download.size >= 96*1024*1024)
                with (snapshot_stream(stream,download.size,stats) if overlap else nullcontext(stream)) as chunks:
                    cost = upload_encrypted(content, name, chunks, key, digest, size=download.size)
            self.cipher_ns = getattr(self,"cipher_ns",0) + cost
            if digest is not None and digest.hexdigest() != row["sha256"]:
                raise TrialError("StagedRevisionMismatch")
            staged[row["label"]] = dict(name=name, snapshot=snapshot, bytes=row["bytes"],
                **(dict(trustImport=True) if digest is None else dict(sha256=digest.hexdigest())))
        # Frozen library files are ETag-checked immediately before dispatch.
        # Only the full and sample modes hash content during encrypted upload.
        if not self.state.get("sourceetag") and inventory(source, site_id, drive_id, item_id, mode=mode) != source_rows:
            raise TrialError("SourceChanged")
        return staged

    def resolve_mapping(self, entry):
        api = self.site + "/_api"
        picker = "/SP.UI.ApplicationPages.ClientPeoplePickerWebServiceInterface.clientPeoplePickerResolveUser"
        try:
            result = self.request("resolve-mapped-user", api + picker, {"queryParams": {
                "QueryString": entry["login"], "AllowEmailAddresses": False,
                "PrincipalSource": 15, "PrincipalType": 1, "MaximumEntitySuggestions": 1}})
        except TrialError as error:
            if error.code in ("HTTP429", "HTTP500", "HTTP502", "HTTP503", "HTTP504"):
                raise DirectoryUnavailable from None
            raise
        entity = json.loads(result["value"] if "value" in result else result["ClientPeoplePickerResolveUser"])
        if entity.get("IsResolved") is False and not entity.get("MultipleMatches"):
            return None
        if not entity.get("IsResolved"):
            raise TrialError("AmbiguousAccount")
        target_id = str(UUID(entry["id"]))
        found_id = entity.get("EntityData", {}).get("ObjectId")
        if not found_id:
            raise TrialError("UnverifiedAccount")
        if str(UUID(found_id)) != target_id:
            return None
        site_user = self.request("ensure-mapped-user", api + "/web/ensureuser", {"logonName": entity["Key"]})
        if site_user["LoginName"].casefold() != entity["Key"].casefold():
            raise TrialError("MappedLoginMismatch")
        return self.package_user(site_user, target_id)

    def package_user(self, user, object_id):
        identity = user.get("UserId")
        if not identity or not identity.get("NameId"):
            url = self.site + "/_api/web/getuserbyid(" + str(int(user["Id"])) + ")?$select=UserId"
            identity = self.request("read-user-system-id", url).get("UserId") or {}
        puid = str(identity.get("NameId", "")).strip().lower().removeprefix("0x")
        if not re.fullmatch(r"[a-f0-9]{16}", puid):
            raise TrialError("InvalidUserSystemId")
        return {"id": object_id, "login": user["LoginName"], "systemId": puid}

    def verify(self, save):
        job_id = str(UUID(self.state["importid"]))
        cursor = int(self.state.get("cursor", "0"))
        # A legacy checkpoint may predate event tracking. Replay its event
        # stream once, never the submission, to recover the last known state.
        if cursor and self.state.get("lastevent")=="pending" and not self.state.get("eventreplay"):
            cursor = 0
        with timed(getattr(self,"timing",None),"poll"):
            progress = self.request("migration-progress", self.site + f"/_api/site/GetMigrationJobProgress(jobId='{job_id}',nextToken={cursor})")
        # The service returns a list of serialized migration event records.
        payload = progress.get("GetMigrationJobProgress", progress)
        logs = payload["Logs"]
        if isinstance(logs, dict):
            logs = logs["results"]
        events = [json.loads(e) if isinstance(e, str) else e for e in logs]
        events = [event for event in events if "JobId" not in event or str(UUID(str(event["JobId"]))) == job_id]
        if logs and not events:
            raise TrialError("UnexpectedMigrationJob")
        if "service_clock" in vars(self):
            from import_clock import observe
            observe(self.service_clock,job_id,events,report=vars(self).get("service_report"),
                    section=vars(self).get("section_status") is True)
        issues = [e for e in events if e.get("Event") in ("JobFatalError", "JobError", "JobWarning")]
        end = next((e for e in events if e.get("Event") == "JobEnd"), None)
        if issues and "service_clock" in vars(self):
            from import_diagnostics import notice
            notice(self.service_clock,job_id,issues,end is not None)
        def summary(event):
            text = str(event.get("Message") or event.get("ErrorMessage") or event.get("ErrorCode") or "unspecified")
            text = re.sub(r"https?://\S+|[\w.+-]+@[\w.-]+|[A-Za-z0-9+/=_-]{24,}", "[redacted]", text)
            return re.sub(r"[^a-zA-Z0-9 ,.:_()/'-]", " ", text)[:350]
        notes = ""
        if not getattr(self,"status_only",False):
            issues.sort(key=lambda e: e.get("Event") == "JobWarning")
            notes = " | ".join(dict.fromkeys(summary(e) for e in issues))[:2300] or self.state.get("detail", "")
        if not end:
            if any(e.get("Event") == "JobFatalError" for e in issues):
                save("failed", operation="migration-service", error="FatalError", detail=notes)
                return
            recognized=("JobQueued","JobStart","JobProgress","JobWarning","JobError")
            if vars(self).get("service_report",{}).get("event")=="JobPostponed":
                recognized+=("JobPostponed",)
            names=[e.get("Event") for e in events if e.get("Event") in recognized]
            save("submitted", cursor=str(int(payload["NextToken"])), detail=notes,
                 eventreplay=self.state.get("eventreplay") or ("yes" if not cursor else ""),
                 lastevent=names[-1] if names else self.state.get("lastevent","pending"))
            return
        if int(end.get("TotalErrors", 0)):
            save("failed", operation="migration-service", error="ImportErrors", detail=notes,
                 errors=str(end["TotalErrors"]), files=str(end.get("FilesCreated", "")))
            return
        if getattr(self,"status_only",False):
            save("imported")
            return
        with timed(getattr(self,"timing",None),"readback"):
            self.read_back(save)

    def read_back(self, save, recovering=False):
        if recovering and self.state.get("trustImport") is True:
            raise TrialError("ImportConfirmationRequired")
        intent = self.saved("intent.json")
        if recovering:
            settings = self.request("destination-version-settings", self.site + "/_api/web/lists(guid'" +
                                    str(UUID(intent["target"]["listId"])) + "')?$select=EnableMinorVersions,ForceCheckout")
            save("dispatching", minor=str(bool(settings["EnableMinorVersions"])).lower(),
                 checkout=str(bool(settings["ForceCheckout"])).lower())
        source = self.saved("inventory.json")
        from staging_index import take_observation, staged_by_name
        item = None if recovering else take_observation(self,intent)
        if item is None and not recovering:
            item = staged_by_name(self,intent)
        self.used_listing = item is not None
        section=False
        if item is None:
            url = (GRAPH + "/drives/" + segment(intent["driveId"]) + "/items/" +
                   segment(intent["folderId"]) + ":/" + segment(intent["name"]) +
                   "?$select=id,eTag,cTag,size,sharepointIds,file")
            section=(not recovering and vars(self).get("section_versions") is True
                     and vars(self).get("confirmed_current_import") is True
                     and self.state.get("trustImport") is True and self.state.get("versionmode")=="current"
                     and self.state.get("sync")=="current" and intent["name"].casefold().endswith(".one"))
            if section:
                # The ordinary staging GET remains authoritative. Never persist
                # expanded data, response links, labels, identities or authors.
                try:
                    from section_lock import SECTION_FIELDS
                    item = self.request("destination-item", url+SECTION_FIELDS)
                except TrialError as error:
                    if error.code not in ("HTTP400","HTTP403","HTTP405","HTTP501"):
                        raise
                    section=False
            if not section:
                item = self.request("destination-item",url)
        if UUID(item["sharepointIds"]["listItemUniqueId"]) != UUID(intent["target"]["fileId"]):
            raise TrialError("DestinationIdentityMismatch")
        if self.state.get("trustImport") is True:
            # Keep only safe evidence from this same metadata response. A missing
            # concurrency token is not evidence that SharePoint changed the size.
            actual = item.get("size")
            valid_size = type(actual) is int and 0 <= actual < 2**63
            tag = item.get("eTag")
            valid_tag = isinstance(tag, str) and bool(tag.strip())
            expected = source["revisions"][0]["bytes"]
            if not valid_tag or not valid_size or actual != expected:
                fields = []
                extra = {}
                if not valid_tag:
                    fields.append("missingETag")
                if not valid_size:
                    fields.append("invalidSize")
                elif actual != expected:
                    fields.append("bytes")
                    extra["stagedbytes"] = str(actual)
                    if section and valid_tag:
                        from section_lock import bound_section, initial_revision_sizes
                        if bound_section(item,intent["driveId"],intent["folderId"]):
                            extra.update(initial_revision_sizes(item))
                save("mismatch",fields=",".join(fields),differences=str(len(fields)),**extra)
                return
            save("verified",assurance="metadata",stagedid=item["id"],destinationetag=item["eTag"],differences="0")
            return
        resolved = self.saved("resolutions.json")
        if getattr(self,"metadata_only",False) is True and not recovering:
            from sample_check import metadata
            observed=metadata(self,intent,item,source,resolved)
            if observed is not None:
                self.report("metadata-comparison.json",dict(metadataVerified=True,observed=[observed]))
                save("verified",revisions="1",differences="0",destinationetag=item["eTag"],
                     assurance="metadata",contentproof=dict(id=item["id"],ctag=item["cTag"],
                     etag=item["eTag"],revision=observed))
                return
        graph = SourceGraph.__new__(SourceGraph)
        graph.side = "destination"
        graph.http = self.http
        graph.pressure = getattr(getattr(self,"guard",None),"pressure",None)
        graph.token = self.credential.get_token("https://graph.microsoft.com/.default").token
        self.operation = "destination-readback"
        reads = vars(graph.pressure).get("destination_reads") if graph.pressure else None
        if (reads is not None and not recovering and isinstance(item.get("file"),dict)
                and item.get("eTag") and type(item.get("size")) is int):
            reads.validate(graph,self.credential,intent["siteId"],intent["driveId"])
            try:
                dest = inventory(graph, intent["siteId"], intent["driveId"], item["id"], staged_item=item)
            except ValueError as error:
                if not self.used_listing or str(error) not in (
                        "Revision size changed or transfer was incomplete","Source file changed during inventory"):
                    raise
                # The folder view may predate a SharePoint metadata refresh.
                # Consume the hint only once and repeat with a fresh path read.
                return self.read_back(save)
        else:
            dest = inventory(graph, intent["siteId"], intent["driveId"], item["id"])
        result = compare_selected(source["revisions"], dest["revisions"], resolved, self.state.get("versionmode", "history"))
        self.report("recovery-comparison.json" if recovering else "comparison.json", dict(result, observed=dest["revisions"]))
        fields = ",".join(sorted({d["field"] for d in result["differences"]}))
        proof = {}
        if (result["verified"] and not recovering and self.state.get("package")
                and self.state.get("versionmode") == "current" and len(dest["revisions"]) == 1
                and item.get("cTag") and item.get("eTag")):
            proof["contentproof"] = dict(id=item["id"],ctag=item["cTag"],etag=item["eTag"],
                                         revision=dest["revisions"][0])
        save("verified" if result["verified"] else "mismatch", revisions=str(len(dest["revisions"])),
             differences=str(len(result["differences"])), fields=fields, recovered="yes" if recovering else "no",
             destinationetag=item.get("eTag", ""), **proof)


def migration_trace(container, key):
    """Retain only SharePoint/.NET method names from service diagnostics."""
    for attempt in range(10):
        for entry in container.list_blobs(include=["metadata"]):
            if not entry.name.lower().endswith((".log", ".err")) or entry.size > 2_000_000:
                continue
            data = container.get_blob_client(entry.name).download_blob().readall()
            metadata = {k.lower(): v for k, v in (entry.metadata or {}).items()}
            if metadata.get("iv"):
                iv = base64.b64decode(metadata["iv"], validate=True)
                decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
                data = decryptor.update(data) + decryptor.finalize()
            lines = data.decode("utf-8", errors="ignore").replace("\x00", "")
            methods = re.findall(r"\bat ((?:Microsoft\.SharePoint|System)\.[A-Za-z0-9._]+)\(", lines)
            if methods:
                return " ".join(dict.fromkeys(methods))[:1500]
        if attempt < 9:
            time.sleep(8)
    return ""


def package_container(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".blob.core.windows.net"):
        raise TrialError("UnexpectedPackageContainer")
    return ContainerClient.from_container_url(url)


@contextmanager
def snapshot_stream(chunks,size,stats):
    """Read one chunk ahead from a single immutable private snapshot."""
    source=iter(chunks)
    end=object()
    with ThreadPoolExecutor(max_workers=1) as reader:
        def ordered():
            remaining=size
            pending=reader.submit(next,source,end)
            while True:
                with timed(stats,"privatewait"):
                    chunk=pending.result()
                if chunk is end:
                    if remaining:
                        raise TrialError("StagedRevisionMismatch")
                    return
                if not chunk or len(chunk)>remaining:
                    raise TrialError("StagedRevisionMismatch")
                remaining-=len(chunk)
                pending=reader.submit(next,source,end)
                yield chunk

        stream=ordered()
        try:
            yield stream
        finally:
            stream.close()


def upload_encrypted(container, name, chunks, key, digest=None, *, size=None):
    start = time.thread_time_ns()
    iv = os.urandom(16)
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    padder = padding.PKCS7(128).padder()

    cipher_ns = time.thread_time_ns()-start
    transport_md5 = hashlib.md5(usedforsecurity=False)

    def ciphertext():
        nonlocal cipher_ns
        for chunk in chunks:
            if digest is not None:
                digest.update(chunk)
            start = time.thread_time_ns()
            block = encryptor.update(padder.update(chunk))
            cipher_ns += time.thread_time_ns()-start
            if block:
                transport_md5.update(block)
                yield block
        start = time.thread_time_ns()
        tail = encryptor.update(padder.finalize()) + encryptor.finalize()
        cipher_ns += time.thread_time_ns()-start
        transport_md5.update(tail)
        yield tail

    blob = container.get_blob_client(name)
    metadata={"IV": base64.b64encode(iv).decode()}
    if size is not None and 0<=size<=4*1024*1024:
        # A known small snapshot fits in one Put Blob including its ciphertext MD5.
        payload=b"".join(ciphertext())
        if len(payload)!=(size//16+1)*16:
            raise TrialError("StagedRevisionMismatch")
        blob.upload_blob(payload, metadata=metadata, overwrite=False,
                         content_settings=ContentSettings(content_md5=transport_md5.digest()))
    else:
        # The SDK consumes the cipher stream in order and parallelizes only
        # complete block transfers. Commit remains conditional on absence.
        options={"max_concurrency":3} if size is not None and size>=16*1024*1024 else {}
        blob.upload_blob(ciphertext(), metadata=metadata, overwrite=False, **options)
        blob.set_http_headers(ContentSettings(content_md5=transport_md5.digest()))
    blob.create_snapshot()
    return cipher_ns


def prepare_current(members, source, api, settings, stats=None):
    """Parallelize only source reads, retaining ordered evidence and serial destination writes."""
    lanes = min(width(members[0].state),len(members))
    if stats is not None:
        stats["reused"] = stats.get("reused",0)+sum(bool(vars(m).get("prefetched")) for m in members)
    def read(group):
        reader = source.independent_reader()
        buffer = {"remaining":16*1024*1024//max(4,lanes), "payloads":{}}
        results = []
        for child in group:
            job_gate.check(child)
            cached = vars(child).pop("prefetched",None)
            if cached:
                _,rows,child.buffer = cached
                results.append(rows)
                continue
            child.buffer = buffer
            state = child.state
            try:
                results.append(inventory(reader,state["sourcesite"],state["sourcedrive"],state["sourceitem"],
                                         mode="current",buffer=buffer,expected_etag=state["sourceetag"],
                                         trust_import=state.get("trustImport") is True))
            except (ValueError, urllib.error.HTTPError) as error:
                # A private index allows the scheduler to isolate just this member.
                error.member_index = members.index(child)
                raise
        return results

    with timed(stats,"source"):
        with ThreadPoolExecutor(max_workers=lanes) as pool:
            groups = list(pool.map(read,[members[i::lanes] for i in range(lanes)]))
    with timed(stats,"authors"):
        return [child.prepare_source(source,api,settings,lambda *a,**k: None,groups[i%lanes][i//lanes])
                for i,child in enumerate(members)]

SMALL_BLOB=512*1024


def private_identity(child,row,site,drive,item,destination,package):
    return dict(job=child.job,revision=row["label"],item=item,library=drive,
                sourcetenant=os.environ["SOURCE_TENANT_ID"],sourcesite=site,
                destinationlibrary=destination,destinationfolder="spmove-"+package)


def azure_width(package,pressure,prepared=None):
    """Recheck the live pressure and the immutable revisions before widening Azure transfers."""
    width=vars(package).get("blob_lanes")
    if (type(width) is not int or width not in (6,8) or not pressure or pressure.status or pressure.low
            or package.state.get("versionmode")!="current" or package.state.get("sync")!="current"
            or package.state.get("trustImport") is not True):
        return 4
    if prepared is not None:
        for rows,_ in prepared:
            versions=rows["revisions"]
            if (len(versions)!=1 or versions[0].get("trustImport") is not True
                    or not 0<=versions[0]["bytes"]<=SMALL_BLOB):
                return 4
    return width


def manifest_trial(package,pressure,count,files):
    """Only compare independent XML uploads after all direct snapshot reads matched."""
    if (azure_width(package,pressure)<=4 or not 228<=count<=249
            or package.state.get("phase")!="preparing" or package.state.get("importid")
            or getattr(getattr(package,"guard",None),"pressure",None) is not pressure or len(files)!=8
            or any(len(xml)>4*1024*1024 for xml in files.values())):
        return False
    work=package.progress["package"]
    return (work.get("child")==package.job and work.get("snapshotMatches")==count
            and work.get("snapshotReadsSaved")==count-3)


def stage_manifests(package,files,container,key,stats,*,compare):
    """Each file has its own conditional checkpoint, IV and encrypted snapshot."""
    # Independent of the low bit used for the third transfer lane comparison.
    parallel=compare and bool(UUID(package.job).int & 16)
    def upload(pair):
        name,xml=pair
        job_gate.check(package)
        if parallel:
            package.guard()
            package.guard.pressure.check()
        blob=package.blobs.get_blob_client("manifest",package.job+"/"+name)
        try:
            blob.upload_blob(xml,overwrite=False)
        except ResourceExistsError:
            if blob.download_blob().readall()!=xml:
                raise TrialError("ManifestCheckpointMismatch") from None
        blob.create_snapshot()
        job_gate.check(package)
        if parallel:
            package.guard()
            package.guard.pressure.check()
        return upload_encrypted(container,name,[xml],key,size=len(xml))

    timer=timed(stats,"xmlparallel" if parallel else "xmlserial") if compare else nullcontext()
    with timer:
        if parallel:
            with ThreadPoolExecutor(max_workers=4) as pool:
                costs=list(pool.map(upload,files.items()))
            package.guard()
            package.guard.pressure.check()
        else:
            costs=list(map(upload,files.items()))
    for cost in costs:
        if isinstance(cost,int):
            add(stats,"crypto",cost)


def save_intents(members,documents,drive,folder,site,*,parallel,workers=4):
    """Keep ordered manifest inputs and join all immutable evidence writes before dispatch."""
    def save(pair):
        child,document=pair
        target=document[0]
        if getattr(child,"guard",None):
            child.guard()
        child.report("intent.json",dict(driveId=drive,folderId=folder,name=target["name"],siteId=site,target=target))
    pairs=zip(members,documents,strict=True)
    if parallel and len(members)>=8:
        if len(set(child.job for child in members))!=len(members):
            raise TrialError("InvalidPackageMembers")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(save,pairs))
    else:
        for pair in pairs:
            save(pair)


def setup_with_evidence(package,members,setup,stats):
    """Overlap private reads only after the selected destination drive is confirmed."""
    if vars(package).get("prepared_package") is not True:
        return setup(),None
    guard=getattr(package,"guard",None)
    pressure=getattr(guard,"pressure",None)
    workers=azure_width(package,pressure)
    if (workers<=4 or not 228<=len(members)<=249 or package.state.get("phase")!="preparing"
            or package.state.get("importid") or not guard):
        return setup(),None

    from threading import BoundedSemaphore
    reduced=BoundedSemaphore(4)
    def read(child):
        guard()
        start=time.perf_counter_ns()
        with reduced if pressure.low else nullcontext():
            if pressure.status:
                pressure.check()
            evidence=read_evidence(child)
        return evidence,start,time.perf_counter_ns()

    # The existing lane selection already proved a fresh, leased small-mail
    # assignment. Only the caller performs Graph calls or updates timing.
    guard()
    pressure.check()
    pool=ThreadPoolExecutor(max_workers=workers)
    try:
        tasks=pool.map(read,members)
        start=time.perf_counter_ns()
        result=setup()
        end=time.perf_counter_ns()
        joined=list(tasks)
    finally:
        pool.shutdown(wait=True,cancel_futures=True)
    guard()
    pressure.check()
    before=min(entry[1] for entry in joined)
    after=max(entry[2] for entry in joined)
    add(stats,"evidence",after-before)
    add(stats,"evidenceoverlap",max(0,min(end,after)-max(start,before)))
    return result,[entry[0] for entry in joined]


def read_evidence(child):
    return child.saved("inventory.json"),child.saved("resolutions.json")


def prepared_evidence(members,*,workers=4):
    """Read immutable private evidence in member order before provisioning."""
    if len(members)==1:
        return [read_evidence(members[0])]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(read_evidence,members))


def stage_current(package,members,prepared,source,content,key,drive,*,workers=4):
    """Stage independent encrypted blobs with the original per-child evidence."""
    def stage(index):
        child = members[index]
        rows,resolved = prepared[index]
        if child.guard:
            child.guard()
        staged = child.stage_content(source.independent_reader(),rows,content,key,drive,
                                     package.job,child.job+"-",**options)
        return rows,staged,resolved

    if len(set(child.job for child in members)) != len(members) or len(members) != len(prepared):
        raise TrialError("InvalidPackageMembers")
    # A single large file must not halve the throughput of every small file.
    from threading import BoundedSemaphore
    large_slots=BoundedSemaphore(2)
    options={"private_slots":BoundedSemaphore(4)} if workers>4 else {}
    def bounded(index):
        if any(row["bytes"]>4*1024*1024 for row in prepared[index][0]["revisions"]):
            with large_slots:
                return stage(index)
        return stage(index)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        if (workers<=4 or vars(package).get("prepared_package") is not True
                or not snapshot_group(package,members,prepared,source,drive,workers)):
            return list(pool.map(bounded,range(len(members))))
        work=package.progress["package"]
        options["snapshot_check"]="compare"
        result=list(pool.map(bounded,range(3)))
        if (all(vars(c).get("snapshot_check")=="matched" for c in members[:3])
                and not source.pressure.low and not source.pressure.status):
            options["snapshot_check"]="direct"
        result.extend(pool.map(bounded,range(3,len(members))))
        work["snapshotMatches"]=sum(vars(c).get("snapshot_check") in ("direct","matched") for c in members)
        work["snapshotReadsSaved"]=sum(vars(c).get("snapshot_check")=="direct" for c in members)
        return result


def snapshot_group(package,members,prepared,source,drive,workers):
    """Only on the widened, first, current-only mail upload, prior to dispatch."""
    if (workers not in (6,8) or not 228<=len(members)<=249 or workers!=azure_width(package,source.pressure,prepared)
            or package.state.get("phase")!="preparing" or package.state.get("importid")
            or package.progress["package"].get("singleRevisionBlobs") is not True):
        return False
    for child,(rows,_) in zip(members,prepared,strict=True):
        state=child.state
        if (state.get("package")!=package.job or state.get("trustImport") is not True
                or state.get("versionmode")!="current" or state.get("sync")!="current"
                or type(rows["revisions"][0].get("bytes")) is not int
                or not state.get("sourceetag") or state.get("destdrive")!=drive["id"]
                or not all(state.get(key) and state[key]==rows.get(field)
                           for key,field in (("sourcesite","siteId"),("sourcedrive","driveId"),("sourceitem","itemId")))
                or "snapshot_check" in vars(child)):
            return False
    return True


def verify_before_dispatch(source,members,progress=None):
    """All source versions must still match before recording the dispatch intent."""
    from graph_metadata import readers
    def verify(pair):
        index,member = pair
        if member.state.get("sourceetag"):
            url = GRAPH + "/drives/" + segment(member.state["sourcedrive"]) + "/items/" + segment(member.state["sourceitem"])
            if reader.metadata(url + "?$select=eTag")["eTag"] != member.state["sourceetag"]:
                error = TrialError("SourceChangedSincePreview")
                error.member_index = index
                raise error
    if len(members)==1:
        reader = source
        verify((0,members[0]))
        return
    with readers(source) as reader, ThreadPoolExecutor(max_workers=4) as pool:
        from dispatch_check import grouped, MIN_PER_PAGE
        checked = grouped(reader,members,progress) if progress is not None and len(members)>=MIN_PER_PAGE else set()
        list(pool.map(verify,(pair for pair in enumerate(members) if pair[0] not in checked)))
