"""Authenticated operator endpoints for the linked SWA backend."""
from time import time
import json
import os
import urllib.error
from urllib.parse import quote
from uuid import UUID, uuid4, uuid5

import azure.functions as func
from azure.core.exceptions import AzureError, ResourceModifiedError, ResourceNotFoundError

from job_worker import clients
import job_control
import job_index
import job_overview
from operator_identity import verified_operator
from job_summary import transfer_snapshot
import inventory_cancel
import package_continuation
import transfer_limits
import selection_browse
import destination_setup
import destination_location
import selection_scope
import selection_profiles
from selection_rules import Drive
from source_inventory import GRAPH, SourceGraph, segment
from document_import import DocumentImport, ImportFailure
from library_inventory import options
from library_job import LibraryJob, claim_destination
from azure.core import MatchConditions
from site_access import (AccessError, begin_sign_in, finish_sign_in, verified_sites,
                         tenant_url, sharepoint_url_key, grant_plans, establish_grants)

ui = func.Blueprint()


def response(data, status=200):
    return func.HttpResponse(json.dumps(data), status_code=status, mimetype="application/json",
                             headers={"Cache-Control": "no-store"})


def libraries(graph, site):
    return [{k: d[k] for k in ("id", "name", "webUrl")} for d in
            graph.collection(GRAPH + "/sites/" + segment(site) + "/drives?$select=id,name,webUrl")]


def profile_request(action, blobs, account, policy, data):
    selection_profiles.validate_request(action,data)
    source,destination,sites = verified_sites(blobs,account,policy,data)
    for graph,site,side,drive in ((source,sites[0],"source","sourcedrive"),
                                  (destination,sites[1],"destination","destdrive")):
        selected(libraries(graph,site["id"]),site["webUrl"],data[side],data[drive])
    state = dict(submitter=account["id"],instance=account["instance"],sourcetenant=os.environ["SOURCE_TENANT_ID"],
                 desttenant=os.environ["DESTINATION_TENANT_ID"],sourcesite=sites[0]["id"],destsite=sites[1]["id"],
                 sourcedrive=data["sourcedrive"],destdrive=data["destdrive"])
    state.update(destination_location.verify_input(destination, data["destdrive"], data))
    return selection_profiles.handle(action,blobs,state,source,data)


def selected(libs, site, url, drive_id=None):
    pair = sharepoint_url_key(url)
    allowed = libs
    if pair != sharepoint_url_key(site):
        allowed = [d for d in libs if sharepoint_url_key(d["webUrl"]) == pair]
        if len(allowed) != 1:
            raise ValueError("Selecteer één bibliotheek binnen de ingestelde site.")
    if not allowed or (drive_id is not None and drive_id not in {d["id"] for d in allowed}):
        raise ValueError("Selecteer een bibliotheek binnen de ingestelde site.")
    return allowed


def library_counts(source, site, drive):
    """Use optional, read-only SharePoint totals solely as progress hints."""
    try:
        listing = source.request("library-count", GRAPH + "/drives/" + segment(drive) + "/list?$select=id")
        base = site["webUrl"].rstrip("/") + "/_api/web/lists(guid'" + str(UUID(listing["id"])) + "')"
        # StorageMetrics.TotalFileCount can be lower than the number of files
        # already enumerated. Only use the list total and count folders with files.
        value = source.request("library-count", base + "?$select=ItemCount").get("ItemCount")
        if type(value) in (str, int) and str(value).isascii() and str(value).isdecimal():
            return {"itemhint":str(int(value))}
    except (AccessError, OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return {}


class DestinationGraph:
    def __init__(self, importer):
        self.importer = importer

    def collection(self, url):
        while url:
            page = self.importer.request("destination-libraries", url)
            yield from page["value"]
            url = page.get("@odata.nextLink")


def confirm_library(blobs, credential, account, policy, data):
    if not isinstance(data, dict) or "job" not in data or set(data)-{"job","mode","scopeformat"}:
        raise ValueError("Ongeldige bevestiging.")
    job = str(UUID(data["job"]))
    control = blobs.get_container_client("spmove-job-" + job)
    with control.acquire_lease(lease_duration=60) as lease:
        props = control.get_container_properties()
        state = job_control.control_state(props.metadata)
        if (state.get("kind") != "library" or state.get("job") != job
                or state.get("submitter") != account["id"]):
            raise PermissionError
        decision = job_control.load(blobs, state)
        if decision["stop"] or decision["archived"]:
            raise job_control.Conflict
        selective = selection_scope.selected(state)
        if (("scopeformat" in data)!=selective or selective and
                (data["scopeformat"]!="1" or not selection_scope.capability(policy))):
            raise ImportFailure("UnsupportedSelection")
        importer = LibraryJob(state, blobs, credential)
        selection = importer.saved("selection.json")
        delegated_source, delegated_destination, sites = verified_sites(blobs, account, policy, selection)
        if [site["id"] for site in sites] != [state["sourcesite"], state["destsite"]]:
            raise PermissionError
        if selective:
            for side, index, delegated, runtime in (("source",0,delegated_source,importer.source()),
                                                    ("destination",1,delegated_destination,DestinationGraph(importer))):
                drive = state["sourcedrive" if side=="source" else "destdrive"]
                for graph in (delegated,runtime):
                    selected(libraries(graph,sites[index]["id"]),sites[index]["webUrl"],selection[side],drive)
            rules = selection_scope.load(importer, verify=True)
            rules.verify(Drive(rules.drive,lambda url:delegated_source.request("selection",url)))
        if target := destination_location.from_state(state):
            if not selective:
                for graph in (delegated_destination, DestinationGraph(importer)):
                    selected(libraries(graph, sites[1]["id"]), sites[1]["webUrl"],
                             selection["destination"], state["destdrive"])
            destination_location.resolve(delegated_destination.request, state["destdrive"], target)
            destination_location.verify_job(importer)
        if not all(row["ready"] for row in grant_plans(delegated_source, delegated_destination, sites)):
            raise ValueError("Controleer eerst de sitetoegang.")
        mode = data.get("mode", state["versionmode"])
        if mode not in ("history", "current") or (mode == "history" and state["versionmode"] != "history"):
            raise ValueError("Voor alle versies is een volledige versie-inventarisatie nodig.")
        if state["phase"] != "preview":
            if mode != state["versionmode"]:
                raise ValueError("De versiekeuze ligt al vast.")
            if state["phase"] in ("requested", "preparing", "completed"):
                return {"job":job}
            raise ValueError("De inventarisatie is nog niet klaar of is mislukt.")
        if inventory_cancel.requested(blobs, job):
            raise ValueError("Deze inventarisatie is afgebroken.")
        if mode != state["versionmode"]:
            if state.get("currentcompatible") != "yes" or not state.get("currentbytes", "").isdecimal():
                raise ValueError("Geen gecontroleerde selectie voor alleen huidige versies.")
            state = dict(state, versionmode=mode, versioncount=state["selected"],
                         selectedbytes=state["currentbytes"], compatible="yes")
            if selective:
                state["confirmedmode"] = mode
        if state.get("compatible") != "yes":
            raise ValueError("De doelbibliotheek kan de geselecteerde versies niet bewaren.")
        frozen = importer.saved("library-inventory.json")
        selection_scope.inventory(importer,frozen)
        if mode == "current" and "currentbytes" in state:
            expected = (frozen["currentbytes"] if "pageSize" in frozen else
                        sum(row["versions"][0]["bytes"] for row in frozen["documents"]))
            if str(expected) != state["selectedbytes"]:
                raise ValueError("Onvolledige selectie.")
        from library_batches import accepts
        if not accepts(frozen, importer.settings(), state["versionmode"]):
            raise ValueError("De versie-instellingen zijn gewijzigd. Maak een nieuwe preview.")
        job_control.confirm(blobs, state)
        claim_destination(blobs, state)
        control.set_container_metadata(job_control.control_record(dict(state, phase="requested")), lease=lease, etag=props.etag,
                                       match_condition=MatchConditions.IfNotModified)
    return {"job":job}


def check_viewer(req, account):
    # This optional precondition only restricts an authenticated request. The
    # caller's authority always comes from verified_operator and the job owner.
    expected = req.headers.get("X-SPMove-Viewer")
    if expected is not None and expected != account["id"]:
        raise PermissionError


def manage_job(blobs, account, policy, action, data):
    """Authorize against the actual parent. Decisions are independent of its Worker lease."""
    if not job_control.enabled():
        raise job_index.Unavailable
    state, decision = job_overview.authorize(blobs, account, policy, data.get("job"),
                                             supervision=action in ("stop", "cancel", "archive"))
    if action == "cancel" and set(data) == {"job"}:
        if state["submitter"].lower() != account["id"]:
            raise PermissionError
        key = str(uuid5(UUID(state["job"]), "cancel-inventory"))
        revision = decision["revision"]
    else:
        fields = {"job", "revision", "key"}
        if action == "archive":
            fields.add("archived")
            if type(data.get("archived")) is not bool:
                raise ValueError("Kies of je de opdracht wilt archiveren.")
            if not data["archived"]:
                action = "unarchive"
        if (set(data) != fields or not job_index.identifier(data["key"])
                or type(data["revision"]) is not int or data["revision"] < 0):
            raise ValueError("Ongeldig verzoek. Vernieuw de opdrachten.")
        key, revision = data["key"], data["revision"]
    value = job_control.decide(blobs, state, action=action, actor=account["id"], key=key, revision=revision)
    job_overview.refresh_job(blobs, state["job"])
    phase = job_control.phase(state, value)
    return response(dict(job=state["job"], phase=phase, revision=value["revision"], archived=value["archived"]),
                    202 if phase in job_control.DRAINING else 200)


def _destination_command(req: func.HttpRequest, command: str):
    """Authenticate each operation separately from both delegated sessions."""
    try:
        if req.method != "POST":
            return response({}, 405)
        with clients() as (blobs, _):
            policy = json.loads(blobs.get_container_client("spmove-ui").get_container_properties().metadata["policy"])
            account = verified_operator(blobs, req, policy)
            check_viewer(req, account)
            if req.headers.get("X-SPMove-Viewer") != account["id"]:
                raise PermissionError
            data = req.get_json()
            destination_setup.check_request(command, data)
            source, destination, sites = verified_sites(blobs, account, policy, data)
            site = sites[1]
            drives = libraries(destination, site["id"])
            if command == "library":
                return response(destination_setup.library(destination, site, drives, data), 201)
            selected(drives, site["webUrl"], data["destination"], data["destdrive"])
            if command == "folders":
                return response(destination_setup.folders(blobs, account, source, destination, sites, data))
            if command == "folder":
                from library_job import claim_key
                key = claim_key({"desttenant": account["tenant"], "destdrive": data["destdrive"]})
                try:
                    blobs.get_blob_client("jobs", key).get_blob_properties()
                except ResourceNotFoundError:
                    pass
                else:
                    return response({"operation": "destination-reserved", "message":
                                     "Deze doelbibliotheek is gereserveerd. Kies in Mijn opdrachten de optie "
                                     "‘Gearchiveerde opdrachten tonen’. De indiener kan daar een beëindigde "
                                     "import vrijgeven via ‘Reservering vrijgeven’ als dat veilig kan."}, 409)
                return response(destination_setup.folder(destination, data), 201)
            return response({}, 404)
    except destination_setup.AlreadyExists:
        return response({"message": "Deze naam bestaat al. Vernieuw de lijst en kies de bestaande locatie."}, 409)
    except destination_setup.Unconfirmed:
        return response({"message": "Aanmaken is nog niet bevestigd. Vernieuw eerst de lijst en controleer de naam."}, 409)
    except selection_browse.PageExpired:
        return response({"message": "De pagina is verlopen. Vernieuw de map.", "expired": True}, 409)
    except AccessError as error:
        if error.retry_after is not None:
            return response({"message": "SharePoint is tijdelijk bezet. Probeer het later opnieuw.",
                             "retryAfter": error.retry_after}, 429)
        if error.sign_in or error.operation == "owner-check":
            return response({"message": str(error), "operation": error.operation, "signInSide": error.side}, 403)
        if error.code == "HTTP403":
            return response({"message": "Onvoldoende toegang tot de gekozen bestemming.",
                             "operation": error.operation}, 403)
        return response({"message": "De bestemming kon niet worden gecontroleerd. Vernieuw de lijst."}, 409)
    except PermissionError:
        return response({"message": "Geen toegang tot deze bestemming."}, 403)
    except (ValueError, KeyError, TypeError):
        return response({"message": "Controleer de doelbibliotheek, de map en de naam. Gebruik één geldige naam zonder pad."}, 400)
    except (AzureError, OSError):
        return response({"message": "De bestemming is tijdelijk niet beschikbaar. Vernieuw de lijst."}, 503)


@ui.route(route="operator/destination/library", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def create_destination_library(req: func.HttpRequest):
    return _destination_command(req, "library")


@ui.route(route="operator/destination/folders", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def destination_folders(req: func.HttpRequest):
    return _destination_command(req, "folders")


@ui.route(route="operator/destination/folder", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def create_destination_folder(req: func.HttpRequest):
    return _destination_command(req, "folder")


@ui.route(route="operator/{action}", methods=["GET", "POST"], auth_level=func.AuthLevel.ANONYMOUS)
def operator_route(req: func.HttpRequest):
    """Handle a request in the currently authenticated SWA session."""
    try:
        with clients() as (blobs, credential):
            policy = json.loads(blobs.get_container_client("spmove-ui").get_container_properties().metadata["policy"])
            account = verified_operator(blobs, req, policy)
            check_viewer(req, account)
            action = req.route_params["action"]
            capability = selection_scope.capability(policy)
            if req.method == "GET" and action in ("jobs", "all-jobs"):
                return response(job_overview.list_jobs(blobs, account, policy, action, req.params))
            if req.method == "POST" and action == "children" and capability:
                data = req.get_json()
                selection_browse.validate_request(data)
                source, destination, sites = verified_sites(blobs, account, policy, data)
                selected(libraries(source, sites[0]["id"]), sites[0]["webUrl"], data["source"], data["sourcedrive"])
                return response(selection_browse.children(blobs, account, source, destination, sites, data))
            if req.method=="POST" and action in selection_profiles.ACTIONS and capability=="profiles":
                return response(profile_request(action,blobs,account,policy,req.get_json()))
            if req.method != "POST" or action not in ("continue", "limits", "sync", "file-log", "import-receipt", "pause", "resume", "release", "cancel", "stop", "archive", "counts", "libraries", "grants", "submit", "preview", "confirm"):
                return response({}, 404)
            data = req.get_json()
            if not isinstance(data, dict):
                raise ValueError("Ongeldige invoer.")
            scope = None
            if "scope" in data:
                if (action not in ("preview","sync") or not capability
                        or action=="sync" and capability=="preview"):
                    raise ImportFailure("UnsupportedSelection")
                scope = data.pop("scope")
                if not isinstance(scope,dict):
                    raise ImportFailure("InvalidSelection")
            if action == "release" and req.headers.get("X-SPMove-Viewer") != account["id"]:
                raise PermissionError
            if action in ("stop", "archive", "cancel", "pause", "resume", "release"):
                return manage_job(blobs, account, policy, action, data)
            if action in ("continue", "limits", "file-log", "import-receipt", "confirm"):
                state, decision = job_overview.authorize(blobs, account, policy, data.get("job"),
                                                         supervision=action in ("file-log", "import-receipt"))
                if action == "import-receipt":
                    from review_imports import receipt
                    if set(data) != {"job", "revision"} or type(data.get("revision")) is not int:
                        raise ValueError("Ongeldig verzoek voor importtellers.")
                    if data["revision"] != decision["revision"]:
                        raise job_control.Conflict
                    totals = receipt(blobs, credential, policy, state, decision)
                    if totals is None:
                        return response({"message": "De eindtellers van deze import zijn niet beschikbaar."}, 409)
                    return response(totals)
                if action == "file-log":
                    from file_log import read_page
                    return response(read_page(blobs, credential, dict(state, phase=job_control.phase(state, decision)), data))
                if decision["stop"] or decision["archived"] or decision.get("release") or decision["status"] in job_control.PAUSES:
                    raise job_control.Conflict
            if action == "continue":
                try:
                    result = package_continuation.continue_remaining(blobs,credential,account,data)
                    job_overview.refresh_job(blobs, state["job"])
                    return response(result, 202)
                except (ImportFailure,ResourceModifiedError,ResourceNotFoundError,ValueError,KeyError):
                    return response({"message":"De pakketstatus kon niet veilig worden bevestigd. Vernieuw de opdracht."},409)
            if action == "limits":
                try:
                    result = transfer_limits.update(blobs,account,data)
                    job_overview.refresh_job(blobs, state["job"])
                    return response(result)
                except ResourceModifiedError:
                    return response({"message":"De instellingen zijn intussen gewijzigd. Vernieuw de opdracht."},409)
            if action == "confirm":
                result = confirm_library(blobs, credential, account, policy, data)
                job_overview.refresh_job(blobs, state["job"])
                return response(result, 202)
            limits = None
            if action == "sync" and isinstance(data,dict) and "limits" in data:
                limits = transfer_limits.validate(data.pop("limits"))
                if limits.get("sampling") and data.get("sync")!="current":
                    raise ValueError("Steekproeven zijn alleen beschikbaar bij de eerste kopie van huidige versies.")
            keys = {"source", "destination"}
            if action == "counts":
                keys.add("sourcedrive")
            if action == "submit":
                keys |= {"sourcedrive", "destdrive", "file"}
            if action == "sync":
                keys |= {"sourcedrive","destdrive","sync"}
                if "copyflow" in data:
                    keys.add("copyflow")
            if action == "preview":
                keys |= {"sourcedrive", "destdrive", "mode", "limit"}
            if "target" in data and action in ("submit", "sync", "preview"):
                destination_location.validate(data["target"])
                keys.add("target")
            if (not isinstance(data, dict) or set(data) != keys
                    or not all(isinstance(data[k], str) and data[k] for k in keys - {"limit", "target"})):
                raise ValueError("Ongeldige invoer.")
            if action == "sync":
                from library_sync import MODES
                if data["sync"] not in MODES or data["sourcedrive"] == data["destdrive"]:
                    raise ValueError("Ongeldige synchronisatie.")
            if action == "preview":
                # Legacy preview remains available to earlier clients.
                options(data["mode"], data["limit"])
                if data["sourcedrive"] == data["destdrive"]:
                    raise ValueError("Bron- en doelbibliotheek moeten verschillen.")
            rules = selection_scope.parse(scope,data["sourcedrive"],profiles=capability=="profiles") if scope is not None else None
            if "copyflow" in data:
                if (data["sync"] not in ("current", "history")
                        or data["copyflow"] not in ("whole", "folders")
                        or (data["copyflow"] == "whole" and (scope is not None or "target" in data))
                        or (data["copyflow"] == "folders" and (not rules or any(
                            r["kind"] != "folder" or not r["path"] or not r["include"] for r in scope["rules"])))
                        or (limits or {}).get("sampling")):
                    raise ValueError("Kies een volledige bibliotheek of één of meer bronmappen.")
                limits = dict(limits or transfer_limits.DEFAULT, trustImport=True)
            if rules and data.get("sync")=="changes" and "profile" not in scope:
                raise ImportFailure("SelectionBaselineRequired")
            delegated_source, delegated_destination, sites = verified_sites(blobs, account, policy, data)
            source_site, destination_site = sites
            if action == "grants":
                return response({"grants":establish_grants(delegated_source, delegated_destination, sites)})
            source_libs = selected(libraries(delegated_source, source_site["id"]), source_site["webUrl"], data["source"], data.get("sourcedrive"))
            if action == "counts":
                return response(library_counts(delegated_source, source_site, data["sourcedrive"]))
            dest_libs = libraries(delegated_destination, destination_site["id"])
            if dest_libs or action != "libraries":
                dest_libs = selected(dest_libs, destination_site["webUrl"], data["destination"], data.get("destdrive"))
            if rules:
                rules.verify(Drive(rules.drive,lambda url:delegated_source.request("selection",url)),scope["rules"])
            if action == "libraries":
                return response({"source": source_libs, "destination": dest_libs,
                                 "grants":grant_plans(delegated_source, delegated_destination, sites)})
            if not all(p["ready"] for p in grant_plans(delegated_source, delegated_destination, sites)):
                raise ValueError("Stel eerst de getoonde sitetoegang voor beide uitvoeringsidentiteiten in.")
            state = {"site": destination_site["webUrl"], "sourcesite": source_site["id"], "destsite":destination_site["id"],
                     "sourcetenant":os.environ["SOURCE_TENANT_ID"], "desttenant":os.environ["DESTINATION_TENANT_ID"],
                     "sourceclient":os.environ["SOURCE_CLIENT_ID"], "destclient":os.environ["AZURE_CLIENT_ID"],
                     "job": str(uuid4()), "upn": account["upn"],
                     "submitter": account["id"], "instance":account["instance"], "phase": "requested"}
            if "target" in data:
                state["destdrive"] = data["destdrive"]
                state.update(destination_location.verify_input(delegated_destination, data["destdrive"], data))
            importer = DocumentImport(state, blobs, credential)
            # Delegated ownership does not prove either unattended identity can read the selected library.
            try:
                source = SourceGraph(os.environ["SOURCE_TENANT_ID"], os.environ["SOURCE_CLIENT_ID"], os.environ["SOURCE_CLIENT_SECRET"])
                selected(libraries(source, source_site["id"]), source_site["webUrl"], data["source"], data["sourcedrive"])
                if rules:
                    rules.verify(Drive.runtime(rules.drive,source),scope["rules"])
            except urllib.error.URLError as cause:
                if isinstance(cause, urllib.error.HTTPError):
                    cause.close()
                error = AccessError("source", "runtime-read", "SourceRuntimeAccessFailed")
                error.site, error.principal = source_site["webUrl"], state["sourceclient"]
                raise error from None
            try:
                selected(libraries(DestinationGraph(importer), destination_site["id"]), destination_site["webUrl"], data["destination"], data["destdrive"])
                destination_location.verify_job(importer)
            except ImportFailure as cause:
                error = AccessError("destination", "runtime-read", cause.code)
                error.site, error.principal = destination_site["webUrl"], state["destclient"]
                raise error from None
            if action in ("sync","preview"):
                if action == "preview" and not rules:
                    state.update(library_counts(delegated_source, source_site, data["sourcedrive"]))
                elif action=="sync":
                    data = dict(data,mode="current",limit=None)
                state.update(kind="library", filelog="1", phase="inventory-requested", versionmode=data["mode"],
                    limit="" if data["limit"] is None else str(data["limit"]), sourcedrive=data["sourcedrive"], destdrive=data["destdrive"],
                    sourcename=quote(next(row["name"] for row in source_libs if row["id"] == data["sourcedrive"]), safe=""),
                    destname=quote(next(row["name"] for row in dest_libs if row["id"] == data["destdrive"]), safe=""))
                if policy.get("authorMapJob"):
                    state["authormapjob"] = str(UUID(policy["authorMapJob"]))
                profile = None
                if action == "sync":
                    from library_sync import start
                    state.update(ratestart=str(int(time())),sync=data["sync"],phase="requested",stage="sync")
                    if "copyflow" in data:
                        state["copyflow"] = data["copyflow"]
                    state["versionmode"] = state["sync"] if rules or state.get("copyflow") else start(LibraryJob(state,blobs,credential))["mode"]
                if rules and "profile" in scope:
                    profile,state["versionmode"] = selection_profiles.authorize(blobs,state,rules,scope["profile"])
                    if state.get("copyflow"):
                        # Freeze the authorized folders only. A reusable profile must not select a delta feed.
                        profile = None
                if action=="sync":
                    from library_inventory import compatible
                    settings = LibraryJob(state,blobs,credential).settings()
                    if not compatible([],settings,state["versionmode"]) or not int(settings["EffectiveBasePermissions"]["Low"]) & (1<<30):
                        raise ValueError("De doelbibliotheek moet versiebeheer en volledige toegang toestaan.")
                if rules:
                    state.update(selection_scope.freeze(LibraryJob(state,blobs,credential),rules,profile))
                importer.report("selection.json", {key:data[key] for key in ("source", "destination")})
                if action == "sync":
                    if limits is not None:
                        transfer_limits.save(blobs,state["job"],limits)
                    claim_destination(blobs,state)
                job_overview.create_job(blobs, state)
                return response({"job":state["job"]}, 202)
            name = data["file"].strip()
            parts = name.split("/")
            if any(not p or p in (".","..") or any(ord(c)<32 or c==chr(92) for c in p) for p in parts):
                raise ValueError("Geef een bestandspad binnen de geselecteerde bronbibliotheek op.")
            base = GRAPH + "/drives/" + segment(data["sourcedrive"]) + "/root:/" + "/".join(segment(p) for p in parts)
            item = source.metadata(base + "?$select=id,name,file")
            if "file" not in item:
                raise ValueError("De bron moet een bestand zijn.")
            versions = list(source.collection(GRAPH + "/drives/" + segment(data["sourcedrive"]) + "/items/" + segment(item["id"]) + "/versions?$select=id"))
            if "target" in data:
                from destination_single import require_empty
                require_empty(importer, item["name"])
            listing = importer.request("destination-list", GRAPH + "/drives/" + segment(data["destdrive"]) + "/list?$select=id")
            api = importer.site + "/_api/web"
            settings = importer.request("destination-versioning", api + "/lists(guid'" + str(UUID(listing["id"])) + "')?$select=EnableVersioning,EnableMinorVersions,MajorVersionLimit,EffectiveBasePermissions")
            perm = settings["EffectiveBasePermissions"]
            if not int(perm["Low"]) & (1 << 30):
                raise PermissionError
            if (not versions or not settings["EnableVersioning"] or sum(v["id"].endswith(".0") for v in versions) > int(settings["MajorVersionLimit"])
                    or (any(not v["id"].endswith(".0") for v in versions) and not settings["EnableMinorVersions"])):
                raise ValueError("De doelbibliotheek kan deze versiegeschiedenis niet bewaren.")
            login = "i:0#.f|membership|" + account["upn"]
            user = importer.request("resolve-submitter", api + "/ensureuser", {"logonName":login})
            if user["LoginName"].casefold() != login.casefold():
                raise PermissionError
            importer.package_user(user, account["id"])
            state.update({k:data[k] for k in ("sourcedrive","destdrive")}, file=quote(item["name"], safe=""), sourceitem=item["id"], encodedfile="yes")
            for name, drive, choices in (("sourcename","sourcedrive",source_libs), ("destname","destdrive",dest_libs)):
                label = next((row.get("name") for row in choices if row["id"] == data[drive]), None)
                if label:
                    state[name] = quote(label, safe="")
            if policy.get("authorMapJob"):
                state["authormapjob"] = str(UUID(policy["authorMapJob"]))
            claim_destination(blobs, state)
            job_overview.create_job(blobs, state)
            return response({"job":state["job"]}, 202)
    except (job_control.Conflict, job_control.Stopping):
        if action == "release":
            return response({"message":"De reservering kon niet veilig worden vrijgegeven. Vernieuw het overzicht en controleer de opdracht."},409)
        return response({"message":"De opdracht of de lijst is intussen gewijzigd. Vernieuw het overzicht."}, 409)
    except (job_index.Unavailable, job_control.Unavailable):
        return response({"message":"Het overzicht of de bediening is tijdelijk niet beschikbaar."}, 503)
    except selection_browse.PageExpired:
        return response({"message":"De pagina is verlopen. Open de map opnieuw.", "expired":True}, 409)
    except AccessError as error:
        if error.retry_after is not None:
            return response({"message":"SharePoint is tijdelijk bezet. Probeer het later opnieuw.",
                             "retryAfter":error.retry_after}, 429)
        if (action in ("children",*selection_profiles.ACTIONS) and error.code.startswith("HTTP")
                and error.code not in ("HTTP401","HTTP403") and not error.sign_in):
            return response({"message":"De bron kon niet worden gecontroleerd. Probeer het opnieuw."},502)
        retry_sign_in = error.sign_in or (error.operation == "owner-check" and error.code == "SiteOwnerRequired")
        detail = " · ".join(str(v) for v in (str(error), error.site, error.principal) if v)
        return response({"message":detail, "side":error.side, "operation":error.operation,
                         "site":error.site, "principal":error.principal,
                         "signInSide":error.side if retry_sign_in else None}, 403)
    except PermissionError:
        return response({"message":"Dit account heeft geen toegang tot deze opdracht."}, 403)
    except ValueError as error:
        return response({"message":str(error)[:160]}, 400)
    except (ResourceNotFoundError, KeyError):
        return response({"message":"De configuratie of koppeling ontbreekt."}, 503)
    except AzureError:
        return response({"message":"De opslag is tijdelijk niet beschikbaar. Vernieuw het overzicht."}, 503)
    except ImportFailure as error:
        if error.code=="ProfileUnavailable":
            return response({"message":"Dit profiel is niet beschikbaar voor deze bibliotheken."},404)
        if error.code=="ProfileChanged":
            return response({"message":"Het profiel is intussen gewijzigd. Open het opnieuw en controleer je keuzes."},409)
        if error.code=="SelectionBaselineRequired":
            return response({"message":"Start eerst een directe kopie van dit profiel met dezelfde versiekeuze."},409)
        if error.code in ("SelectionUnavailable","InvalidSelection","SelectionReviewRequired","UnsupportedSelection"):
            return response({"message":"Controleer de versie en inhoud van je selectie. Open de bronbibliotheek opnieuw."},409)
        if error.code == "FullSyncRequired":
            return response({"message":"Voer voor deze bibliotheken eerst een volledige synchronisatie uit."}, 409)
        return response({"message":"SharePoint-controle mislukt: " + error.code}, 409)
    except Exception:
        return response({"message":"De aanvraag kon niet worden verwerkt. Controleer het bronbestand en de sitekoppeling."}, 409)


@ui.route(route="operator/session/{side}/start", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def session_start(req: func.HttpRequest):
    try:
        with clients() as (blobs, _):
            policy = json.loads(blobs.get_container_client("spmove-ui").get_container_properties().metadata["policy"])
            account = verified_operator(blobs, req, policy)
            check_viewer(req, account)
            data = req.get_json()
            if not isinstance(data, dict) or set(data) != {"source", "destination"}:
                raise ValueError("Ongeldige sitekeuze.")
            selection = {side:tenant_url(data[side], policy[side]) for side in ("source", "destination")}
            return response({"url":begin_sign_in(blobs, account, policy, req.route_params["side"], selection)})
    except (PermissionError, AccessError):
        return response({"message":"Aanmelden is niet toegestaan."}, 403)
    except (ValueError, TypeError):
        return response({"message":"Ongeldige sitekeuze."}, 400)
    except (KeyError, ResourceNotFoundError):
        return response({"message":"De delegated aanmeldconfiguratie ontbreekt."}, 503)


@ui.route(route="operator/session/{side}/callback", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def session_callback(req: func.HttpRequest):
    try:
        with clients() as (blobs, _):
            policy = json.loads(blobs.get_container_client("spmove-ui").get_container_properties().metadata["policy"])
            account = verified_operator(blobs, req, policy)
            # Only the same-origin callback page relays a code. Never accept tokens,
            # identities or callback values from the URL, or return provider errors.
            if len(req.get_body()) > 20000:
                raise ValueError
            data = req.get_json()
            if (not isinstance(data, dict) or set(data) not in ({"state", "code"}, {"state", "error"})
                    or not all(isinstance(value, str) and value for value in data.values())
                    or len(data["state"]) != 36):
                raise ValueError
            selection = finish_sign_in(blobs, account, policy, req.route_params["side"], data)
            from urllib.parse import urlencode
            return response({"redirect":"/?" + urlencode(selection)})
    except (PermissionError, AccessError, ValueError, TypeError, ResourceNotFoundError, ResourceModifiedError):
        return response({"message":"Aanmelden of toestemming mislukt. Keer terug en meld opnieuw aan."}, 403)
    except KeyError:
        return response({"message":"De delegated aanmeldconfiguratie ontbreekt."}, 503)
