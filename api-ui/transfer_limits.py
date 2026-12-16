"""Owner-scoped transfer ceilings, independent of the worker lease and cursor."""
import json
from uuid import UUID, uuid4

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
import job_control

DEFAULT = {"download": 2, "upload": 10}
MAXIMUM = {"download": 8, "upload": 10}


def validate(values):
    if (not isinstance(values, dict) or set(values)-{"sampling","trustImport"} != set(MAXIMUM)
            or type(values.get("trustImport",False)) is not bool
            or (values.get("trustImport") and values.get("sampling"))
            or type(values.get("sampling",False)) is not bool
            or any(type(values[k]) is not int or not 1 <= values[k] <= cap for k, cap in MAXIMUM.items())):
        raise ValueError("Kies 1 tot 8 downloadpakketten en 1 tot 10 uploadpakketten.")
    return dict(values)


def record(blobs, job):
    return blobs.get_blob_client("jobs", str(UUID(job)) + "/transfer-limits.json")


def load(blobs, job):
    try:
        download = record(blobs, job).download_blob()
    except ResourceNotFoundError:
        return dict(DEFAULT, revision="initial"), None
    data = json.loads(download.readall())
    return dict(validate(data["limits"]), revision=str(UUID(data["revision"]))), download.properties.etag


def save(blobs, job, limits, etag=None):
    values = validate(limits)
    revision = str(uuid4())
    options = dict(overwrite=False) if etag is None else dict(
        overwrite=True, etag=etag, match_condition=MatchConditions.IfNotModified)
    record(blobs, job).upload_blob(json.dumps(dict(limits=values, revision=revision)).encode(), **options)
    return dict(values, revision=revision)


def update(blobs, account, data):
    from job_worker import control_properties
    if (not isinstance(data, dict) or set(data) != {"job","limits","revision"}
            or not isinstance(data["job"],str) or not isinstance(data["revision"],str)):
        raise ValueError("Ongeldige opdrachtinstellingen.")
    key = str(UUID(data["job"]))
    state = job_control.control_state(control_properties(blobs, blobs.get_container_client("spmove-job-" + key)).metadata)
    if (state.get("job") != key or state.get("submitter") != account["id"]
            or state.get("kind") != "library" or state.get("sync") not in ("current","changes","history")):
        raise PermissionError
    decision = job_control.load(blobs, state)
    if (state.get("phase") not in ("requested","preparing") or decision["status"] != "open"
            or not job_control.can_stop(state, decision)):
        raise ValueError("Deze opdracht is niet meer actief.")
    if validate(data["limits"]).get("sampling") and state["sync"]!="current":
        raise ValueError("Steekproeven zijn alleen beschikbaar bij de eerste kopie van huidige versies.")
    if state.get("copyflow"):
        if data["limits"].get("sampling"):
            raise ValueError("Steekproeven zijn niet beschikbaar bij deze kopie.")
        data["limits"]["trustImport"] = True
    previous, etag = load(blobs, key)
    if previous["revision"] != data["revision"]:
        raise ResourceModifiedError("Stale settings")
    try:
        return save(blobs, key, data["limits"], etag)
    except ResourceExistsError:
        raise ResourceModifiedError("Stale settings") from None
