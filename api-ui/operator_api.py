"""Authenticated UI endpoints for the two-site trial behind the linked SWA backend."""
import base64
from datetime import datetime
from time import time
from publication_rate import rates
from import_clock import public_hour, public_idle, public_wait
import json
import os
import urllib.error
from urllib.parse import quote, unquote, urlsplit
from uuid import UUID, uuid4

import azure.functions as func
from azure.core.exceptions import ResourceModifiedError, ResourceNotFoundError

from job_worker import clients
import inventory_cancel
import package_continuation
import failure_index
import transfer_limits
import selection_browse
import selection_scope
import selection_profiles
from selection_rules import Drive
from source_inventory import GRAPH, SourceGraph, segment
from trial_import import Trial, TrialError
from library_inventory import options
from library_job import LibraryJob, claim_destination
from azure.core import MatchConditions
from site_access import (AccessError, begin_sign_in, finish_sign_in, verified_sites,
                         tenant_url, grant_plans, establish_grants)

ui = func.Blueprint()


def response(data, status=200):
    return func.HttpResponse(json.dumps(data), status_code=status, mimetype="application/json",
                             headers={"Cache-Control": "no-store"})


def operator(req, policy):
    encoded = req.headers.get("X-MS-CLIENT-PRINCIPAL", "")
    try:
        principal = json.loads(base64.b64decode(encoded, validate=True))
    except (ValueError, UnicodeError):
        raise PermissionError from None
    if not isinstance(principal, dict) or principal.get("identityProvider") != "aad":
        raise PermissionError
    account = policy["operators"].get(principal.get("userId", ""))
    if (not account or "authenticated" not in principal.get("userRoles", [])
            or principal.get("userDetails", "").casefold() != account["upn"].casefold()
            or account["tenant"] != os.environ["DESTINATION_TENANT_ID"]):
        raise PermissionError
    if req.method == "POST" and req.headers.get("Origin") != policy["origin"]:
        raise PermissionError
    return account


def libraries(graph, site):
    return [{k: d[k] for k in ("id", "name", "webUrl")} for d in
            graph.collection(GRAPH + "/sites/" + segment(site) + "/drives?$select=id,name,webUrl")]


def profile_request(action, blobs, account, policy, data):
    selection_profiles.validate_request(action,data)
    source,destination,sites = verified_sites(blobs,account,policy,data)
    for graph,site,side,drive in ((source,sites[0],"source","sourcedrive"),
                                  (destination,sites[1],"destination","destdrive")):
        selected(libraries(graph,site["id"]),site["webUrl"],data[side],data[drive])
    state = dict(submitter=account["id"],sourcetenant=os.environ["SOURCE_TENANT_ID"],
                 desttenant=os.environ["DESTINATION_TENANT_ID"],sourcesite=sites[0]["id"],destsite=sites[1]["id"],
                 sourcedrive=data["sourcedrive"],destdrive=data["destdrive"])
    return selection_profiles.handle(action,blobs,state,source,data)


def selected(libs, site, url, drive_id=None):
    def canonical(value):
        p = urlsplit(value)
        if p.scheme != "https" or p.username or p.password or p.query or p.fragment or p.port:
            raise ValueError("Ongeldige site- of bibliotheeklink.")
        return p.hostname, unquote(p.path).rstrip("/")
    pair = canonical(url)
    allowed = libs if pair == canonical(site) else [d for d in libs if canonical(d["webUrl"]) == pair]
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
    def __init__(self, trial):
        self.trial = trial

    def collection(self, url):
        while url:
            page = self.trial.request("destination-libraries", url)
            yield from page["value"]
            url = page.get("@odata.nextLink")


def confirm_library(blobs, credential, account, policy, data):
    if not isinstance(data, dict) or "job" not in data or set(data)-{"job","mode","scopeformat"}:
        raise ValueError("Ongeldige bevestiging.")
    job = str(UUID(data["job"]))
    control = blobs.get_container_client("spmove-job-" + job)
    with control.acquire_lease(lease_duration=60) as lease:
        props = control.get_container_properties()
        state = selection_scope.control_state(props.metadata)
        if state.get("job")!=job or state.get("kind") != "library" or state.get("submitter") != account["id"]:
            raise PermissionError
        selective = selection_scope.selected(state)
        if (("scopeformat" in data)!=selective or selective and
                (data["scopeformat"]!="1" or policy.get("selection") not in ("preview","direct","profiles"))):
            raise TrialError("UnsupportedSelection")
        trial = LibraryJob(state, blobs, credential)
        selection = trial.saved("selection.json")
        delegated_source, delegated_destination, sites = verified_sites(blobs, account, policy, selection)
        if [site["id"] for site in sites] != [state["sourcesite"], state["destsite"]]:
            raise PermissionError
        if selective:
            for side, index, delegated, runtime in (("source",0,delegated_source,trial.source()),
                                                    ("destination",1,delegated_destination,DestinationGraph(trial))):
                drive = state["sourcedrive" if side=="source" else "destdrive"]
                for graph in (delegated,runtime):
                    selected(libraries(graph,sites[index]["id"]),sites[index]["webUrl"],selection[side],drive)
            rules = selection_scope.load(trial, verify=True)
            rules.verify(Drive(rules.drive,lambda url:delegated_source.request("selection",url)))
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
        frozen = trial.saved("library-inventory.json")
        selection_scope.inventory(trial,frozen)
        if mode == "current" and "currentbytes" in state:
            expected = (frozen["currentbytes"] if "pageSize" in frozen else
                        sum(row["versions"][0]["bytes"] for row in frozen["documents"]))
            if str(expected) != state["selectedbytes"]:
                raise ValueError("Onvolledige selectie.")
        from library_batches import accepts
        if not accepts(frozen, trial.settings(), state["versionmode"]):
            raise ValueError("De versie-instellingen zijn gewijzigd. Maak een nieuwe preview.")
        claim_destination(blobs, state)
        control.set_container_metadata(selection_scope.control_record(dict(state, phase="requested")), lease=lease, etag=props.etag,
                                       match_condition=MatchConditions.IfNotModified)
    return {"job":job}


def pilot_issue(blobs, credential, account, job):
    """Only the submitter can request a single mismatched pilot file."""
    key = str(UUID(job))
    state = blobs.get_container_client("spmove-job-" + key).get_container_properties().metadata
    if (state.get("job") != key or state.get("submitter") != account["id"] or state.get("kind") != "library"
            or state.get("phase") != "completed" or state.get("failed") != "1"
            or not state.get("limit","").isdecimal() or not 1 <= int(state["limit"]) <= 10):
        raise PermissionError
    job = LibraryJob(state,blobs,credential)
    progress = job.progress()
    ids = [i for i,o in progress.get("outcomes",{}).items() if o.get("outcome") == "failed"
           and o.get("reason") == "mismatch"]
    if len(ids) != 1:
        raise PermissionError
    row = progress["documents"][ids[0]]
    info = job.source().metadata(GRAPH+"/drives/"+segment(state["sourcedrive"])+"/items/"+segment(ids[0])+
                                  "?$select=id,eTag,file,package,createdBy,lastModifiedBy,sharepointIds")
    return dict(path=row["path"],unchanged=info.get("eTag")==row["etag"],package=bool(info.get("package")),
                applicationCreated=bool((info.get("createdBy") or {}).get("application")),
                applicationModified=bool((info.get("lastModifiedBy") or {}).get("application")),
                userCreated=bool((info.get("createdBy") or {}).get("user")),
                userModified=bool((info.get("lastModifiedBy") or {}).get("user")))


def flow_pause(metadata):
    try:
        pause=json.loads(metadata.get("diagnostics","{}"))["flowpause"]
        if pause in ("shared","source","destination"):
            return pause
    except (ValueError,TypeError,KeyError):
        pass
    return None


def verification_counts(metadata):
    try:
        counts=json.loads(metadata.get("diagnostics","{}"))["verifyprogress"]
        checked,total,finished=counts
        if all(type(n) is int for n in counts) and 0<=finished<=checked<=total<=4000 and total:
            return dict(checked=checked,total=total,finished=finished)
    except (ValueError,TypeError,KeyError):
        pass
    return None


def transfer_snapshot(metadata):
    """Return only totals by fixed stage from one existing coordinator sample."""
    if not metadata.get("downloadsample") or metadata.get("phase")!="preparing":
        return None
    try:
        stages=metadata["pipelinestages"].split(",")
        diagnostics=json.loads(metadata["diagnostics"])
        files=diagnostics["packagefiles"]
        sizes=diagnostics["packagebytes"]
        if (not isinstance(files,list) or not isinstance(sizes,list)
                or not 1<=len(stages)<=16 or len(files)!=len(stages) or len(sizes)!=len(stages)):
            return None
        totals={key:dict(packages=0,files=0,bytes=0)
                for key in ("download","package","prepared","import","status","verify")}
        for stage,count,size in zip(stages,files,sizes,strict=True):
            if type(count) is not int or not 1<=count<=249 or type(size) is not int or size<0:
                return None
            row=totals[{"ready":"package","readback":"verify"}.get(stage,stage)]
            row["packages"]+=1
            row["files"]+=count
            row["bytes"]+=size
            if row["bytes"]>2**53-1:
                return None
        held=(diagnostics.get("selection") or {}).get("folderhold") is True
        return dict(stages=totals,folderhold=held and bool(totals["import"]["packages"] or totals["status"]["packages"]))
    except (ValueError,TypeError,KeyError,AttributeError):
        return None


@ui.route(route="operator/{action}", methods=["GET", "POST"], auth_level=func.AuthLevel.ANONYMOUS)
def operator_route(req: func.HttpRequest):
    try:
        with clients() as (blobs, credential):
            policy = json.loads(blobs.get_container_client("spmove-ui").get_container_properties().metadata["policy"])
            account = operator(req, policy)
            action = req.route_params["action"]
            capability = policy.get("selection")
            if capability not in ("preview", "direct", "profiles"):
                capability = ""
            if req.method == "GET" and action == "jobs":
                out = []
                for row in blobs.list_containers(name_starts_with="spmove-job-", include_metadata=True):
                    m = selection_scope.control_state(row.metadata)
                    if m.get("submitter") == account["id"] and m.get("kind") != "library-document":
                        item = {k: unquote(m.get(k,"")) if k in ("file", "sourcename", "destname") else m.get(k) for k in (
                            "job","file","phase","kind","sync","deleted","checkpoint","sourcename","destname","versionmode","limit","selected","available",
                            "currentbytes","currentcompatible","selectedbytes","writtenbytes","versioncount","foldercount","compatible","scanned","created","updated",
                            "skipped","conflicted","failed","notebookfailed","warnings","fieldwarnings","cleaned","revisions","differences","mapped","fallback","operation","error",
                            "metadataonly","metadatabytes","sampledstopped","sampled","importactive","importlimit","importwaiting","downloaddepth","downloadfiles","downloadready","downloadempty","downloadsample",
                            "scannedfolders","stage","retryafter","itemhint","sourcedrive","previouslyclosed","scopeformat")}
                        if selection_scope.selected(m):
                            item.pop("itemhint",None)
                        if (m.get("kind") == "library" and m.get("phase") in (*inventory_cancel.INVENTORY, "preview")
                                and inventory_cancel.requested(blobs, m["job"])):
                            item["phase"] = "cancelled" if m["phase"] == "preview" else "cancelling"
                        if (m.get("kind")=="library" and m.get("sync") in ("current","changes","history")
                                and m.get("phase") in ("requested","preparing")):
                            item["limits"]=transfer_limits.load(blobs,m["job"])[0]
                            stages=(m.get("pipelinestages") or "").split(",")
                            item["downloadactive"]=stages.count("download")
                            item["packaging"]=stages.count("package")
                            if snapshot:=transfer_snapshot(m):
                                item["transfer"]=snapshot
                            if m.get("downloadsample") and (pause:=flow_pause(m)):
                                item["flowpause"]=pause
                            item["uploading"]=stages.count("import")
                            item["submitted"]=stages.count("status")
                            if not item["submitted"] and not item["uploading"] and (idle:=public_idle(m)):
                                item["importidle"]=idle
                            if item["submitted"] and (wait:=public_wait(m)):
                                item["importwait"]=wait
                            item["awaitingverification"]=stages.count("readback")
                            if "verify" in stages:
                                item["verification"]=verification_counts(m)
                        if package_continuation.eligible(m):
                            item["continueRemaining"]=True
                        if package_continuation.status_eligible(m):
                            item["continueStatus"]=True
                        if m.get("unconfirmed"):
                            item["unconfirmed"]=m["unconfirmed"]
                        if m.get("withheldslots"):
                            item["withheldslots"]=m["withheldslots"]
                            item["withheldfiles"]=m["withheldfiles"]
                        if (m.get("phase") in ("preparing","completed") or item.get("continueRemaining")) and m.get("sync"):
                            now = datetime.fromisoformat(m["ended"]).timestamp() if m.get("ended") else time()
                            item.update(rates(m,int(now)))
                            if info:=public_hour(m):
                                item["servicehour"]=info
                            if failure:=failure_index.public_issue(m):
                                item["packageissue"]=failure
                            if causes:=failure_index.public_causes(m):
                                item["reportedcauses"]=causes
                        item["lastchange"] = row.last_modified.isoformat()
                        out.append(item)
                return response({"jobs": out, "source": policy["source"], "destination": policy["destination"],
                                 "selection": capability})
            if req.method == "POST" and action == "children" and capability:
                data = req.get_json()
                selection_browse.validate_request(data)
                source, destination, sites = verified_sites(blobs, account, policy, data)
                selected(libraries(source, sites[0]["id"]), sites[0]["webUrl"], data["source"], data["sourcedrive"])
                return response(selection_browse.children(blobs, account, source, destination, sites, data))
            if req.method=="POST" and action in selection_profiles.ACTIONS and capability=="profiles":
                return response(profile_request(action,blobs,account,policy,req.get_json()))
            if req.method != "POST" or action not in ("continue", "limits", "sync", "pilot-issue", "cancel", "counts", "libraries", "grants", "submit", "preview", "confirm"):
                return response({}, 404)
            data = req.get_json()
            scope = None
            if isinstance(data,dict) and "scope" in data:
                if (action not in ("preview","sync") or not capability
                        or action=="sync" and capability=="preview"):
                    raise TrialError("UnsupportedSelection")
                scope = data.pop("scope")
                if not isinstance(scope,dict):
                    raise TrialError("InvalidSelection")
            if action == "continue":
                try:
                    return response(package_continuation.continue_remaining(blobs,credential,account,data),202)
                except (TrialError,ResourceModifiedError,ResourceNotFoundError,ValueError,KeyError):
                    return response({"message":"De pakketstatus kon niet veilig worden bevestigd. Vernieuw de opdracht."},409)
            if action == "limits":
                try:
                    return response(transfer_limits.update(blobs,account,data))
                except ResourceModifiedError:
                    return response({"message":"De instellingen zijn intussen gewijzigd. Vernieuw de opdracht."},409)
            if action == "pilot-issue":
                return response(pilot_issue(blobs, credential, account, data["job"]))
            if action == "cancel":
                return response(inventory_cancel.request_stop(blobs, account, data), 202)
            if action == "confirm":
                return response(confirm_library(blobs, credential, account, policy, data), 202)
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
            if action == "preview":
                keys |= {"sourcedrive", "destdrive", "mode", "limit"}
            if (not isinstance(data, dict) or set(data) != keys
                    or not all(isinstance(data[k], str) and data[k] for k in keys - {"limit"})):
                raise ValueError("Ongeldige invoer.")
            if action == "sync":
                from library_sync import MODES
                if data["sync"] not in MODES or data["sourcedrive"] == data["destdrive"]:
                    raise ValueError("Ongeldige synchronisatie.")
            if action == "preview":
                options(data["mode"], data["limit"])
                if data["sourcedrive"] == data["destdrive"]:
                    raise ValueError("Bron- en doelbibliotheek moeten verschillen.")
            rules = selection_scope.parse(scope,data["sourcedrive"],profiles=capability=="profiles") if scope is not None else None
            if rules and data.get("sync")=="changes" and "profile" not in scope:
                raise TrialError("SelectionBaselineRequired")
            delegated_source, delegated_destination, sites = verified_sites(blobs, account, policy, data)
            source_site, destination_site = sites
            if action == "grants":
                return response({"grants":establish_grants(delegated_source, delegated_destination, sites)})
            source_libs = selected(libraries(delegated_source, source_site["id"]), source_site["webUrl"], data["source"], data.get("sourcedrive"))
            if action == "counts":
                return response(library_counts(delegated_source, source_site, data["sourcedrive"]))
            dest_libs = selected(libraries(delegated_destination, destination_site["id"]), destination_site["webUrl"], data["destination"], data.get("destdrive"))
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
                     "submitter": account["id"], "phase": "requested"}
            trial = Trial(state, blobs, credential)
            # Delegated ownership does not prove either unattended identity can read the selected library.
            try:
                source = SourceGraph(os.environ["SOURCE_TENANT_ID"], os.environ["SOURCE_CLIENT_ID"], os.environ["SOURCE_CLIENT_SECRET"])
                selected(libraries(source, source_site["id"]), source_site["webUrl"], data["source"], data["sourcedrive"])
                if rules:
                    rules.verify(Drive(rules.drive,source.metadata),scope["rules"])
            except urllib.error.URLError as cause:
                if isinstance(cause, urllib.error.HTTPError):
                    cause.close()
                error = AccessError("source", "runtime-read", "SourceRuntimeAccessFailed")
                error.site, error.principal = source_site["webUrl"], state["sourceclient"]
                raise error from None
            try:
                selected(libraries(DestinationGraph(trial), destination_site["id"]), destination_site["webUrl"], data["destination"], data["destdrive"])
            except TrialError as cause:
                error = AccessError("destination", "runtime-read", cause.code)
                error.site, error.principal = destination_site["webUrl"], state["destclient"]
                raise error from None
            if action in ("sync","preview"):
                if action == "preview" and not rules:
                    state.update(library_counts(delegated_source, source_site, data["sourcedrive"]))
                elif action=="sync":
                    data = dict(data,mode="current",limit=None)
                state.update(kind="library", phase="inventory-requested", versionmode=data["mode"],
                    limit="" if data["limit"] is None else str(data["limit"]), sourcedrive=data["sourcedrive"], destdrive=data["destdrive"],
                    sourcename=quote(next(row["name"] for row in source_libs if row["id"] == data["sourcedrive"]), safe=""),
                    destname=quote(next(row["name"] for row in dest_libs if row["id"] == data["destdrive"]), safe=""))
                if policy.get("authorMapJob"):
                    state["authormapjob"] = str(UUID(policy["authorMapJob"]))
                profile = None
                if action == "sync":
                    from library_sync import start
                    state.update(ratestart=str(int(time())),sync=data["sync"],phase="requested",stage="sync")
                    state["versionmode"] = state["sync"] if rules else start(LibraryJob(state,blobs,credential))["mode"]
                if rules and "profile" in scope:
                    profile,state["versionmode"] = selection_profiles.authorize(blobs,state,rules,scope["profile"])
                if action=="sync":
                    from library_inventory import compatible
                    settings = LibraryJob(state,blobs,credential).settings()
                    if not compatible([],settings,state["versionmode"]) or not int(settings["EffectiveBasePermissions"]["Low"]) & (1<<30):
                        raise ValueError("De doelbibliotheek moet versiebeheer en volledige toegang toestaan.")
                if rules:
                    state.update(selection_scope.freeze(LibraryJob(state,blobs,credential),rules,profile))
                trial.report("selection.json", {key:data[key] for key in ("source", "destination")})
                if action == "sync":
                    if limits is not None:
                        transfer_limits.save(blobs,state["job"],limits)
                    claim_destination(blobs,state)
                blobs.create_container("spmove-job-" + state["job"], metadata=selection_scope.control_record(state))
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
            listing = trial.request("destination-list", GRAPH + "/drives/" + segment(data["destdrive"]) + "/list?$select=id")
            api = trial.site + "/_api/web"
            settings = trial.request("destination-versioning", api + "/lists(guid'" + str(UUID(listing["id"])) + "')?$select=EnableVersioning,EnableMinorVersions,MajorVersionLimit,EffectiveBasePermissions")
            perm = settings["EffectiveBasePermissions"]
            if not int(perm["Low"]) & (1 << 30):
                raise PermissionError
            if (not versions or not settings["EnableVersioning"] or sum(v["id"].endswith(".0") for v in versions) > int(settings["MajorVersionLimit"])
                    or (any(not v["id"].endswith(".0") for v in versions) and not settings["EnableMinorVersions"])):
                raise ValueError("De doelbibliotheek kan deze versiegeschiedenis niet bewaren.")
            login = "i:0#.f|membership|" + account["upn"]
            user = trial.request("resolve-submitter", api + "/ensureuser", {"logonName":login})
            if user["LoginName"].casefold() != login.casefold():
                raise PermissionError
            trial.package_user(user, account["id"])
            state.update({k:data[k] for k in ("sourcedrive","destdrive")}, file=quote(item["name"], safe=""), sourceitem=item["id"], encodedfile="yes")
            if policy.get("authorMapJob"):
                state["authormapjob"] = str(UUID(policy["authorMapJob"]))
            claim_destination(blobs, state)
            blobs.create_container("spmove-job-" + state["job"], metadata=state)
            return response({"job":state["job"]}, 202)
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
        return response({"message":"Dit account heeft geen toegang tot deze proef."}, 403)
    except ValueError as error:
        return response({"message":str(error)[:160]}, 400)
    except (ResourceNotFoundError, KeyError):
        return response({"message":"De configuratie of koppeling ontbreekt."}, 503)
    except TrialError as error:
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
            account = operator(req, policy)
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
            account = operator(req, policy)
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
