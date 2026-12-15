"""Fail closed at the control-record, immutable snapshot and member boundaries."""
import json
import re
from collections.abc import Mapping
from urllib.parse import quote
from uuid import UUID, uuid5

from azure.core.exceptions import ResourceNotFoundError

import job_gate
from selection_rules import Drive, Rules, digest, valid_entry
from document_import import ImportFailure
import destination_location

FORMAT = 1
PREFIX = "selected-v1/"
MARKERS = ("scopeformat","scopekey","scopedigest")
PAIR = ("submitter","sourcetenant","sourcesite","sourcedrive","desttenant","destsite","destdrive")
BINDING = (*PAIR,"sourceclient","destclient","site","job","limit","sync")


def selected(state: dict) -> bool:
    return isinstance(state,Mapping) and any(key in state for key in MARKERS)


def supported(state: dict) -> bool:
    return (state.get("scopeformat")==str(FORMAT) and state.get("kind")=="library"
            and all(isinstance(state.get(key),str) and re.fullmatch(r"[a-f0-9]{64}",state[key])
                    for key in ("scopekey","scopedigest")))


def control_state(metadata: dict) -> dict:
    """Unwrap only a complete v1 control. Older consumers see an inactive phase."""
    if not isinstance(metadata,Mapping):
        return {}
    phase = metadata.get("phase") or ""
    if not selected(metadata) and not phase.startswith("selected-"):
        return metadata
    if not supported(metadata) or not phase.startswith(PREFIX) or not phase.removeprefix(PREFIX):
        return dict(metadata,phase="selection-blocked",error="UnsupportedSelection")
    return dict(metadata,phase=phase.removeprefix(PREFIX))


def control_record(state: dict) -> dict:
    if not selected(state):
        return state
    if not supported(state) or state["phase"].startswith("selected-"):
        raise ImportFailure("UnsupportedSelection")
    return dict(state,phase=PREFIX+state["phase"])


def capability(policy: dict) -> str:
    value = policy.get("selection")
    return value if value in ("preview", "direct", "profiles") else ""


def paused(blobs, state: dict) -> bool:
    if not selected(state):
        return False
    policy = blobs.get_container_client("spmove-ui").get_container_properties().metadata["policy"]
    return json.loads(policy).get("selection") == "paused"


def binding(state: dict) -> dict:
    if not all(state.get(key) for key in (*PAIR,"job","sourceclient","destclient","site")):
        raise ImportFailure("InvalidSelection")
    value = {key:state.get(key) for key in BINDING}
    value.update(destination_location.binding(state))
    if "instance" in state:
        value["instance"] = state["instance"]
    return value


def pair(state: dict) -> list:
    """Keep the original shape for earlier snapshots with no installation field."""
    values = [state[key] for key in PAIR]
    if "instance" in state:
        values.append(state["instance"])
    if location := destination_location.binding(state):
        values.extend(location.values())
    if not all(isinstance(value,str) and value for value in values):
        raise ImportFailure("InvalidSelection")
    return values


def scope_key(snapshot: dict) -> str:
    return digest([pair(snapshot["binding"]),snapshot["rules"],snapshot["profile"]])


def parse(scope: dict, drive: str, *, profiles=False) -> Rules:
    if (not isinstance(scope,dict) or not (set(scope)=={"format","rules"}
            or profiles and set(scope)=={"format","rules","profile"} and isinstance(scope["profile"],dict))
            or type(scope["format"]) is not int or scope["format"]!=FORMAT):
        raise ImportFailure("UnsupportedSelection")
    return Rules(drive,scope["rules"])


def check_profile(state, rules, profile) -> None:
    if profile is None:
        if state.get("sync")=="changes":
            raise ImportFailure("SelectionBaselineRequired")
        return
    from selection_profiles import uuid
    if (not isinstance(profile,dict) or set(profile)!={"id","revision","digest"} or not uuid(profile["id"])
            or type(profile["revision"]) is not int or profile["revision"]<1 or profile["digest"]!=digest(rules.rules)):
        raise ImportFailure("InvalidSelection")


def freeze(job, rules: Rules, profile=None) -> dict:
    state = job.state
    check_profile(state,rules,profile)
    snapshot = dict(format=FORMAT,binding=binding(state),rules=rules.rules,
                    mode=state["versionmode"],profile=profile)
    if rules.drive!=state["sourcedrive"] or snapshot["mode"] not in ("history","current"):
        raise ImportFailure("InvalidSelection")
    job.report("scope.json",snapshot)
    return dict(scopeformat=str(FORMAT),scopekey=scope_key(snapshot),scopedigest=digest(snapshot))


def load(job, *, verify=False) -> Rules | None:
    """Read fresh private evidence on each delivery, independently of any editable profile."""
    state = job.state
    if not selected(state):
        return None
    if not supported(state):
        raise ImportFailure("UnsupportedSelection")
    try:
        value = job.saved("scope.json")
        if (set(value)!={"format","binding","rules","mode","profile"} or type(value["format"]) is not int
                or value["format"]!=FORMAT or value["mode"] not in ("history","current")
                or digest(value)!=state["scopedigest"] or value["binding"]!=binding(state)
                or scope_key(value)!=state["scopekey"] or state["job"]!=job.job):
            raise ImportFailure("InvalidSelection")
        if state["versionmode"]!=value["mode"] and not (
                not state.get("sync") and value["mode"]=="history" and state["versionmode"]=="current"
                and state.get("confirmedmode")=="current"):
            raise ImportFailure("InvalidSelection")
        rules = Rules(state["sourcedrive"],value["rules"])
        check_profile(state,rules,value["profile"])
        if rules.rules!=value["rules"]:
            raise ImportFailure("InvalidSelection")
    except ResourceNotFoundError:
        raise ImportFailure("SelectionUnavailable") from None
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ImportFailure("InvalidSelection") from None
    job.scope = rules
    job.scope_profile = value["profile"]
    if verify:
        gate = job_gate.of(job)
        check = gate.check if gate and not gate.settling and gate.value["status"]!="completing" else None
        job.scope_source = Drive.runtime(rules.drive,job.source(),check)
        rules.verify(job.scope_source)
    return rules


def progress_binding(state: dict, progress: dict, *, fresh=False) -> None:
    location = destination_location.binding(state)
    if fresh and location:
        progress["location"] = location
    if progress.get("location") != (location or None):
        raise ImportFailure("DestinationFolderChanged")
    if location:
        root = progress.get("folders", {}).get("")
        if root is not None and root.get("id") != location["destfolder"]:
            raise ImportFailure("DestinationFolderChanged")
    if fresh and selected(state):
        progress["scopedigest"] = state["scopedigest"]
    if state.get("scopedigest") != progress.get("scopedigest"):
        raise ImportFailure("InvalidSelection")


def retry_safe(job) -> bool:
    """A rejected lookup may free the destination only with no outstanding dispatch or move."""
    try:
        progress = job.progress()
    except (ImportFailure,ValueError,ResourceNotFoundError):
        return False
    cursor = progress.get("sync",{})
    if (progress.get("pipeline") or progress.get("package") or progress.get("adopted")
            or cursor.get("withheldImports") or cursor.get("withheldDispatches")):
        return False
    for row in progress.get("outcomes",{}).values():
        if (row.get("outcome")=="indeterminate" or row.get("previous",{}).get("parked")
                or row.get("publishing") and not row.get("outcome")
                or row.get("import",{}).get("phase") in ("dispatching","submitted","indeterminate")):
            return False
    return True


def member(job, row: dict, *, folder=False, seal=False, current=None) -> None:
    """Bind the approved identity and original location to this parent."""
    if not selected(job.state):
        if "scopeproof" in row:
            raise ImportFailure("InvalidSelection")
        return
    rules = vars(job).get("scope")
    if not rules:
        raise ImportFailure("SelectionUnavailable")
    try:
        entry = dict(drive=rules.drive,id=row["id"],kind="folder" if folder else "file",
                     path=row["path"].split("/"),ancestors=row["ancestors"])
        valid_entry(entry,rules.drive)
        shell = row.get("shell",False)
        if shell:
            if not folder or rules.matches(entry) or not any(
                    r["include"] and entry["id"] in r["ancestors"] for r in rules.rules):
                raise ImportFailure("InvalidSelection")
        elif not rules.matches(entry):
            raise ImportFailure("InvalidSelection")
        proof = digest([job.state["scopedigest"],entry,shell])
        if seal:
            row["scopeproof"] = proof
        if row.get("scopeproof")!=proof:
            raise ImportFailure("InvalidSelection")
        if current is not None:
            live = current.resolve(entry["id"])
            if any(live[k]!=entry[k] for k in entry):
                raise ImportFailure("SelectionReviewRequired")
            if live["etag"]!=row["etag"]:
                raise ImportFailure("SourceChangedSincePreview")
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ImportFailure("InvalidSelection") from None


def approval(row: dict) -> dict:
    return {key:row[key] for key in ("id","path","etag","ancestors","scopeproof","workid") if key in row}


def bind_child(job, row: dict, state: dict) -> None:
    member(job,row)
    if selected(job.state):
        state["scopeitem"] = approval(row)


def child(job, state: dict, *, row=None, current=None, decoded=False) -> None:
    """Validate a private import against the parent and its original member."""
    destination_location.check_import(job.state, state)
    if not selected(job.state):
        if selected(state) or "scopeitem" in state or row and "scopeproof" in row:
            raise ImportFailure("InvalidSelection")
        return
    try:
        approved = state["scopeitem"]
        member(job,approved,current=current)
        name = approved["path"].rsplit("/",1)[-1]
        if (row is not None and approved!=approval(row)
                or any(state.get(k)!=job.state.get(k) for k in (*PAIR,*MARKERS,"sourceclient","destclient",
                                                               "site","sync","versionmode"))
                or state["job"]!=str(uuid5(UUID(job.job),approved.get("workid",approved["id"])))
                or state["parent"]!=job.job or state["sourceitem"]!=approved["id"]
                or state["sourceetag"]!=approved["etag"] or state.get("encodedfile")!="yes"
                or state["file"]!=(name if decoded else quote(name,safe=""))):
            raise ImportFailure("InvalidSelection")
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ImportFailure("InvalidSelection") from None


def current_members(job, states) -> None:
    """Revalidate rule locations and live ancestors just before a transfer or submission."""
    if not selected(job.state):
        return
    load(job,verify=True)
    for state in states:
        child(job,state,current=job.scope_source)


def publication(job, state, row) -> None:
    destination_location.check_import(job.state, state)
    if selected(job.state):
        # The owner validates all choices per delivery. Use a fresh reader for
        # this item and its entire ancestry, even on a parallel publication lane.
        live = Drive(job.state["sourcedrive"],job.source().metadata)
        child(job,state,row=row,current=live,decoded=True)


def inline(job, progress: dict, reviewed=None) -> None:
    """Reconstruct the exact assignment from the reviewed page or the active direct batch."""
    if "destfolder" in job.state:
        package = progress["package"]
        if "import" in package:
            destination_location.check_import(job.state, package["import"])
        for key in package["ids"]:
            destination_location.check_import(job.state, progress["outcomes"][key].get("import"))
    if not selected(job.state):
        return
    try:
        work = progress["package"]
        rows = reviewed if reviewed is not None else progress["batch"]["documents"]
        approved = {row["id"]:row for row in rows}
        local = dict(package=work,batch=dict(documents=[approved[key] for key in work["ids"]]),
                     outcomes={key:progress["outcomes"][key] for key in work["ids"]},
                     sync=dict(mode=job.state["versionmode"]))
        assignment(job,dict(parent=job.job,key=work["child"],local=local))
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ImportFailure("InvalidSelection") from None


def assignment(job, data: dict, parent=None) -> None:
    """The package has its own lease. Its approval remains with the active parent."""
    local = data["local"]
    rows = local["batch"]["documents"]
    if "import" in local["package"]:
        destination_location.check_import(job.state, local["package"]["import"])
    if "destfolder" in job.state:
        for outcome in local["outcomes"].values():
            destination_location.check_import(job.state, outcome.get("import"))
        folders = local.get("folders", {})
        if "" in folders and folders[""].get("id") != job.state["destfolder"]:
            raise ImportFailure("DestinationFolderChanged")
        if parent is not None:
            progress_binding(job.state, parent)
            paths = set() if local["package"].get("parentPending") else {r["path"].rpartition("/")[0] for r in rows}
            if (set(folders) != paths or any(v.get("blocked") or not v.get("id")
                    or parent["folders"].get(k, {}).get("id") != v["id"] for k, v in folders.items())):
                raise ImportFailure("DestinationFolderChanged")
    if not selected(job.state):
        if (any("scopeproof" in row for row in rows)
                or any(selected(o.get("import",{})) for o in local["outcomes"].values())
                or selected(local["package"].get("import",{}))):
            raise ImportFailure("InvalidSelection")
        return
    try:
        key = data["key"]
        work = local["package"]
        ids = [row["id"] for row in rows]
        if (not ids or len(ids)!=len(set(ids)) or set(ids)!=set(local["outcomes"])
                or work["child"]!=key or data["parent"]!=job.job or local["sync"]["mode"]!=job.state["versionmode"]
                or key!=str(uuid5(UUID(job.job),"package/"+rows[0].get("workid",rows[0]["id"])))):
            raise ImportFailure("InvalidSelection")
        if parent is not None:
            progress_binding(job.state,parent)
            groups = [g for g in parent["pipeline"] if g["child"]==key]
            approved = {row["id"]:row for row in parent["batch"]["documents"]}
            paths = set() if work.get("parentPending") else {r["path"].rpartition("/")[0] for r in rows}
            if (len(groups)!=1 or groups[0]["ids"]!=ids
                    or set(local["folders"])!=paths
                    or any(value.get("blocked") or parent["folders"][path].get("blocked")
                           or value["id"]!=parent["folders"][path]["id"] for path,value in local["folders"].items())
                    or any((approval(approved[r["id"]]),approved[r["id"]]["versions"])!=(approval(r),r["versions"])
                           for r in rows)):
                raise ImportFailure("InvalidSelection")
        for row in rows:
            result = local["outcomes"][row["id"]]
            state = result["import"]
            if state["package"]!=key or state["job"]!=result["child"]:
                raise ImportFailure("InvalidSelection")
            child(job,state,row=row)
        if "import" in work:
            state = work["import"]
            if state["job"]!=key or state["package"]!=key or state["sourceitem"] not in ids:
                raise ImportFailure("InvalidSelection")
            original = local["outcomes"][state["sourceitem"]]
            child(job,dict(state,job=original["child"]),row=original["import"]["scopeitem"])
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ImportFailure("InvalidSelection") from None


def inventory(job, frozen: dict) -> None:
    if selected(job.state) and (frozen.get("scopedigest")!=job.state["scopedigest"]
                               or digest(frozen)!=job.state.get("inventorydigest")):
        raise ImportFailure("InvalidSelection")


def inventory_marker(job, frozen: dict) -> dict:
    return {"inventorydigest":digest(frozen)} if selected(job.state) else {}
