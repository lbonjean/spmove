"""Worker access to the parent decision, independent of parent and package leases."""
from contextlib import contextmanager
from threading import Lock
from time import monotonic
from urllib.error import HTTPError
from uuid import UUID, uuid5

from azure.core.exceptions import ResourceNotFoundError

import job_control as controls


def parent_state(blobs, state: dict) -> dict:
    if state.get("kind") != "library-document":
        return state
    from job_worker import control_properties
    try:
        key = str(UUID(state["parent"]))
        parent = controls.control_state(control_properties(
            blobs, blobs.get_container_client("spmove-job-" + key)).metadata)
    except (KeyError, ValueError, TypeError, AttributeError, ResourceNotFoundError):
        raise controls.Unavailable from None
    # Selected children are inline records. No separate child timer may schedule one.
    if parent.get("job") != key or parent.get("scopeformat") or not controls.linked_child(parent, state):
        raise controls.Unavailable
    return parent


class Gate:
    """Check long reads at a bounded interval. Admissions always use a fresh conditional write."""

    def __init__(self, blobs, state: dict, *, pipeline=False):
        self.blobs = blobs
        self.state = parent_state(blobs, state)
        self.value = controls.load(blobs, self.state)
        if self.value["status"] in controls.PAUSES and not controls.active_copy(self.state):
            raise controls.Unavailable
        self.kind = ("pipeline" if pipeline else "child" if state.get("parent")
                     else "inline" if state.get("kind") == "library" else "single")
        self.lock = Lock()
        self.next_check = monotonic() + 2
        self.settling = False

    def refresh(self) -> dict:
        self.value = controls.load(self.blobs, self.state)
        self.next_check = monotonic() + 2
        return self.value

    def check(self, force=False) -> None:
        if self.settling:
            raise controls.Stopping
        if force or monotonic() >= self.next_check:
            with self.lock:
                if force or monotonic() >= self.next_check:
                    self.refresh()
        if self.value["status"] != "open":
            raise controls.Stopping

    def reserve(self, key: str, kind: str) -> None:
        def claim(value):
            if value["status"] != "open" or value["stop"]:
                raise controls.Stopping
            if key in value["pending"]:
                # Never turn an earlier lease's unanswered call into another POST.
                raise controls.Unavailable
            value["pending"][key] = kind
            return True
        with self.lock:
            self.value = controls._change(self.blobs, self.state, claim)

    def release(self, *keys: str) -> None:
        """Only after a durable terminal observation or proof that no send took place."""
        keys = set(keys).intersection(self.value["pending"])
        if not keys:
            return

        def remove(value):
            overlap = keys.intersection(value["pending"])
            for key in overlap:
                del value["pending"][key]
            return bool(overlap)
        with self.lock:
            self.value = controls._change(self.blobs, self.state, remove)

    def dispatch(self, key: str, persist, guard) -> None:
        self.reserve(key, self.kind)
        # The existing journal belongs to this exact operation and survives
        # loss of the response, the queue lease or the parent process.
        persist("dispatching")
        guard()
        if self.refresh()["status"] != "open":
            persist("preparing", unsent="yes")
            self.release(key)
            raise controls.Stopping

    def abandon_unsent(self, state: dict) -> None:
        """Only under the original operation's lease and before any dispatch journal."""
        if (state.get("phase") in ("requested", "preparing") and not state.get("importid")
                and self.value["pending"].get(state["job"]) == self.kind):
            self.release(state["job"])

    @contextmanager
    def write(self, job: str, operation: str, url: str, data: bytes):
        """A separate destination mutation can race a stop even before import preparation."""
        import hashlib
        key = str(uuid5(UUID(job), operation + "/" + url + "/" + hashlib.sha256(data or b"").hexdigest()))
        self.reserve(key, "write")
        try:
            yield
        except HTTPError as error:
            # A definitive refusal is safe to forget. A transport failure may
            # have applied a mutation and retains its private reservation.
            if 400 <= error.code < 500 and error.code != 408:
                self.release(key)
            raise
        else:
            self.release(key)

    def pause_ready(self, state: dict) -> None:
        """Publish the quiet state after the leased parent has saved its latest observations."""
        def finish(value):
            if value["status"] == "stopping":
                return False
            if value["status"] != "pausing" or value["pending"] or controls.unresolved(state):
                raise controls.Unavailable
            # A queued job may acquire its first claim while the pause is being accepted.
            value["pause"]["queued"] = not controls.pause_claim(self.blobs, state, value)
            value.update(status="paused", revision=value["revision"] + 1)
            return True
        self.value = controls._change(self.blobs, self.state, finish)

    def completing(self, phase: str, *, changes=None, promote=False) -> None:
        """Win against pause and stop before publishing a final result or advancing delta."""
        def begin(value):
            if value["status"] == "completing":
                if value["result"]["phase"] != phase:
                    raise controls.Unavailable
                return False
            if value["status"] == "stopping":
                if phase not in (*controls.STOPPED, "review"):
                    raise controls.Stopping
            elif value["status"] == "pausing":
                if phase != "review":
                    raise controls.Stopping
                del value["pause"]
            elif (value["status"] == "review" and not value["stop"] and not value["pending"]
                  and phase in controls.FINAL and (changes or {}).get("parserrestore") == "done"):
                # The last obligation of an otherwise terminal result was
                # restoring this job's temporary parser setting.
                pass
            elif value["status"] != "open":
                raise controls.Unavailable
            if value["pending"] and phase not in ("failed", "review", "indeterminate"):
                raise controls.Unavailable
            value.update(status="completing", revision=value["revision"] + 1,
                         result=dict(phase=phase, changes=changes or {}, promote=promote))
            return True
        self.value = controls._change(self.blobs, self.state, begin)

    def completed(self, state: dict) -> None:
        """Drop the temporary recovery fields only after metadata and claim are consistent."""
        def finish(value):
            if value["status"] != "completing" or state["phase"] != value["result"]["phase"]:
                raise controls.Unavailable
            if state["phase"] in controls.STOPPED:
                status = ("review" if controls.unresolved(state) or controls._claimed(self.blobs, state)
                          else state["phase"])
            elif value["pending"] or value["stop"]:
                status = "review"
            else:
                status = controls._initial_status(self.blobs, state)
            del value["result"]
            value.update(status=status, revision=value["revision"] + 1)
            return True
        self.value = controls._change(self.blobs, self.state, finish)

    def rejected_checkpoint(self) -> None:
        """A conditional checkpoint refusal is final. No new enumeration is allowed."""
        def reject(value):
            if value["status"] != "completing" or not value["result"]["promote"]:
                raise controls.Unavailable
            value["result"] = dict(phase="failed", promote=False, changes=dict(
                checkpoint="retained", operation="finish-sync", error="DeltaCheckpointChanged"))
            return True
        self.value = controls._change(self.blobs, self.state, reject)


def of(job) -> Gate | None:
    guard = vars(job).get("guard")
    return getattr(guard, "__dict__", {}).get("job_gate")


def check(job, *, force=False) -> None:
    gate = of(job)
    if gate is not None:
        gate.check(force)


def release(job, *keys: str) -> None:
    gate = of(job)
    if gate is not None:
        gate.release(*keys)


def guarded_chunks(job, chunks):
    """Keep long private snapshot uploads interruptible at existing chunk boundaries."""
    gate = of(job)
    for chunk in chunks:
        if gate is not None:
            gate.check()
        yield chunk
