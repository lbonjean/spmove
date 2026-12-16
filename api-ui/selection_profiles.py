"""Operator-private profile catalog, immutable choices and policy-specific change points."""
import json
import re
from uuid import UUID, uuid4

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError

from selection_browse import identity
from selection_rules import Drive, Rules, digest
import selection_scope as scope
from document_import import ImportFailure


ACTIONS = ("profiles","profile","save-profile")
POLICIES = ("current","history")


def validate_request(action: str, data: dict) -> None:
    fields = {"source","destination","sourcedrive","destdrive"}
    if isinstance(data, dict) and "target" in data:
        from destination_location import validate
        validate(data["target"])
        fields.add("target")
    if action=="profile":
        fields.add("id")
    if action=="save-profile":
        fields.update(("scope","name"))
        if isinstance(data,dict) and ("id" in data or "edit" in data):
            fields.update(("id","edit"))
    if (not isinstance(data,dict) or set(data)!=fields
            or any(not isinstance(data[k],str) or not 1<=len(data[k])<=2048 for k in ("source","destination"))
            or identity(data["sourcedrive"])==identity(data["destdrive"])):
        raise ValueError("Ongeldige aanvraag voor een selectieprofiel.")


def uuid(value) -> bool:
    try:
        return isinstance(value,str) and str(UUID(value))==value
    except ValueError:
        return False


def hashed(value) -> bool:
    return isinstance(value,str) and bool(re.fullmatch(r"[a-f0-9]{64}",value))


def named(value) -> bool:
    return isinstance(value,str) and 1<=len(value)<=120 and value==value.strip() and value.isprintable()


def download(blob):
    try:
        result = blob.download_blob()
    except ResourceNotFoundError:
        return None,None
    try:
        return json.loads(result.readall()),result.properties.etag
    except (ValueError,TypeError):
        raise ImportFailure("InvalidSelection") from None


def write(blob, value, etag, conflict: str) -> None:
    options = dict(overwrite=True,etag=etag,match_condition=MatchConditions.IfNotModified) if etag is not None else dict(overwrite=False)
    try:
        blob.upload_blob(json.dumps(value,separators=(",",":")).encode(),**options)
    except (ResourceModifiedError,ResourceExistsError):
        raise ImportFailure(conflict) from None


def catalog(blobs, state):
    owner = scope.pair(state)
    blob = blobs.get_blob_client("jobs","selection-profiles/"+digest(owner)+"/index.json")
    data,etag = download(blob)
    if etag is None:
        data = dict(format=1,pair=owner,profiles={})
    if (not isinstance(data,dict) or set(data)!={"format","pair","profiles"} or type(data["format"]) is not int
            or data["format"]!=1 or data["pair"]!=owner or not isinstance(data["profiles"],dict)):
        raise ImportFailure("InvalidSelection")
    for key,record in data["profiles"].items():
        if (not uuid(key) or not isinstance(record,dict) or set(record)!={"name","edit","revision","digest"}
                or not named(record["name"]) or not uuid(record["edit"]) or not hashed(record["digest"])
                or type(record["revision"]) is not int or record["revision"]<1):
            raise ImportFailure("InvalidSelection")
    return blob,data,etag


def record_for(data: dict, key: str) -> dict:
    if not uuid(key) or key not in data["profiles"]:
        raise ImportFailure("ProfileUnavailable")
    return data["profiles"][key]


def reference(key: str, record: dict) -> dict:
    return dict(id=key,revision=record["revision"],digest=record["digest"])


def authorize(blobs, state, rules: Rules, request: dict) -> tuple[dict,str]:
    """Bind the submitted rules to the current revision, independent of display name."""
    changes = state.get("sync")=="changes"
    if (not isinstance(request,dict) or set(request)!=({"id","revision","mode"} if changes else {"id","revision"})
            or type(request["revision"]) is not int or changes and request["mode"] not in POLICIES):
        raise ImportFailure("InvalidSelection")
    _,data,_ = catalog(blobs,state)
    key = request["id"]
    record = record_for(data,key)
    if record["revision"]!=request["revision"] or digest(rules.rules)!=record["digest"]:
        raise ImportFailure("ProfileChanged")
    ref = reference(key,record)
    mode = request["mode"] if changes else state["versionmode"]
    if changes and not eligible(blobs,state,ref,mode):
        raise ImportFailure("SelectionBaselineRequired")
    return ref,mode


def handle(action: str, blobs, state: dict, source, data: dict) -> dict:
    """Entry point after delegated ownership and both selected drives have been checked."""
    blob,index,etag = catalog(blobs,state)
    records = index["profiles"]
    if action=="profiles":
        summaries = [dict(id=key,name=r["name"],revision=r["revision"]) for key,r in records.items()]
        return {"profiles":sorted(summaries,key=lambda r:(r["name"].casefold(),r["id"]))}
    drive = state["sourcedrive"]
    reader = Drive(drive,lambda url:source.request("selection",url))
    path = "selection-profiles/"+digest(index["pair"])+"/rules/"
    if action=="profile":
        key = data["id"]
        record = record_for(index,key)
        choices,_ = download(blobs.get_blob_client("jobs",path+record["digest"]+".json"))
        if digest(choices)!=record["digest"]:
            raise ImportFailure("SelectionUnavailable")
        rules = Rules(drive,choices)
        if rules.rules!=choices:
            raise ImportFailure("InvalidSelection")
        rules.verify(reader)
    else:
        rules = scope.parse(data["scope"],drive)
        name = data["name"].strip() if isinstance(data["name"],str) else ""
        if not named(name):
            raise ValueError("Kies een profielnaam van 1 tot 120 tekens.")
        signature = digest(rules.rules)
        if "id" in data:
            key = data["id"]
            original = record_for(index,key)
            if data.get("edit")!=original["edit"]:
                raise ImportFailure("ProfileChanged")
            revision = original["revision"] + int(signature!=original["digest"])
        else:
            key,revision = str(uuid4()),1
        rules.verify(reader,data["scope"]["rules"])
        # A simultaneous save can only add the exact same immutable rules.
        evidence = blobs.get_blob_client("jobs",path+signature+".json")
        try:
            evidence.upload_blob(json.dumps(rules.rules).encode(),overwrite=False)
        except ResourceExistsError:
            if download(evidence)[0]!=rules.rules:
                raise ImportFailure("InvalidSelection") from None
        record = dict(name=name,edit=str(uuid4()),revision=revision,digest=signature)
        records[key] = record
        write(blob,index,etag,"ProfileChanged")
    ref = reference(key,record)
    return dict(id=key,name=record["name"],edit=record["edit"],revision=record["revision"],rules=rules.rules,
                eligible=[mode for mode in POLICIES if eligible(blobs,state,ref,mode)])


def checkpoint_binding(state, profile, mode):
    if mode not in POLICIES or not profile:
        raise ImportFailure("InvalidSelection")
    return dict(pair=scope.pair(state),profile=profile,mode=mode)


def checkpoint_blob(blobs, state, profile, mode):
    key = digest(checkpoint_binding(state,profile,mode))
    return blobs.get_blob_client("jobs","selection-checkpoints/"+key+".json")


def expiry(blobs, record):
    key = digest([record["binding"],record["job"],record["members"]])
    return blobs.get_blob_client("jobs","selection-expired/"+key+".json")


def checkpoint(blobs, state, profile, mode):
    record,etag = download(checkpoint_blob(blobs,state,profile,mode))
    if (not isinstance(record,dict) or set(record)!={"format","binding","job","scopedigest","link","members"}
            or type(record["format"]) is not int or record["format"]!=1
            or record["binding"]!=checkpoint_binding(state,profile,mode) or not uuid(record["job"])
            or any(not hashed(record[k]) for k in ("scopedigest","members"))):
        raise ImportFailure("SelectionBaselineRequired")
    from selection_feed import checked_link
    checked_link(state["sourcedrive"],record["link"])
    if download(expiry(blobs,record))[1] is not None:
        raise ImportFailure("SelectionBaselineRequired")
    path = record["job"]+"/scope/members/"+record["members"]+".json"
    manifest,_ = download(blobs.get_blob_client("jobs",path))
    if not isinstance(manifest,dict) or digest([record["scopedigest"],"members",manifest])!=record["members"]:
        raise ImportFailure("SelectionBaselineRequired")
    return record,etag


def eligible(blobs, state, profile, mode) -> bool:
    try:
        checkpoint(blobs,state,profile,mode)
        return True
    except ImportFailure:
        return False
