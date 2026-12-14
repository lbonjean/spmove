"""Private, idempotent stop requests independent of the worker's renewable lease."""
import time
from uuid import UUID

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from selection_scope import control_state

INVENTORY = ("inventory-requested", "inventorying")


class InventoryCancelled(Exception):
    pass


def marker(blobs, job):
    return blobs.get_blob_client("jobs", str(UUID(job)) + "/cancel-inventory")


def requested(blobs, job):
    try:
        marker(blobs, job).download_blob().readall()
        return True
    except ResourceNotFoundError:
        return False


def request_stop(blobs, account, data):
    if not isinstance(data, dict) or set(data) != {"job"} or not isinstance(data["job"], str):
        raise ValueError("Ongeldig stopverzoek.")
    job = str(UUID(data["job"]))
    control = blobs.get_container_client("spmove-job-" + job)
    try:
        state = control_state(control.get_container_properties().metadata)
    except ResourceNotFoundError:
        raise PermissionError from None
    if state.get("kind") != "library" or state.get("submitter") != account["id"]:
        raise PermissionError
    if state["phase"] == "cancelled":
        return {"job":job}
    if state["phase"] not in INVENTORY:
        raise ValueError("Deze inventarisatie is niet meer actief.")
    try:
        marker(blobs, job).upload_blob(b"stop", overwrite=False)
    except ResourceExistsError:
        pass
    if control_state(control.get_container_properties().metadata)["phase"] not in (*INVENTORY, "cancelled", "preview"):
        raise ValueError("Deze inventarisatie is niet meer actief.")
    return {"job":job}


def cancellation_check(blobs, job):
    next_check = 0

    def check(force=False):
        nonlocal next_check
        now = time.monotonic()
        if force or now >= next_check:
            if requested(blobs, job):
                raise InventoryCancelled
            next_check = now + 5

    return check
