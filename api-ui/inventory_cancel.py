"""Private, idempotent stop requests independent of the worker's renewable lease."""
import time
from uuid import UUID, uuid5

from azure.core.exceptions import ResourceNotFoundError
import job_control
from job_control import INVENTORY, control_state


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
    decision = job_control.load(blobs, state)
    job_control.decide(blobs, state, action="cancel", actor=account["id"],
                       key=str(uuid5(UUID(job), "cancel-inventory")), revision=decision["revision"])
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
