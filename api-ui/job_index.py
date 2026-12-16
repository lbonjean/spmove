"""One private metadata entry per parent, paged independently of document volume."""
from base64 import b64decode, b64encode
from datetime import datetime
import json
import os
import re
import secrets
from time import time
from uuid import UUID
import zlib

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError

import job_control
import job_summary


ARCHIVE_POLICY = "3"


class Unavailable(Exception):
    """The last complete index scan is missing, invalid or too old."""


def identifier(value):
    if not isinstance(value, str):
        return None
    try:
        uid = UUID(value)
    except ValueError:
        return None
    return str(uid) if uid.int and str(uid) == value.lower() else None


def installation():
    tenant = identifier(os.environ.get("DESTINATION_TENANT_ID"))
    instance = os.environ.get("SPMOVE_INSTANCE", "")
    if not tenant or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", instance):
        raise Unavailable
    return dict(instance=instance, tenant=tenant)


def policy_for(blobs):
    container = blobs.get_container_client("spmove-ui")
    policy = json.loads(container.get_container_properties().metadata["policy"])
    if any(policy.get(k) != v for k, v in installation().items()):
        raise Unavailable
    return policy


def belongs(state, policy):
    """Verify provenance before enrollment. An address or a display name proves nothing."""
    if (state.get("parent") or state.get("kind") not in (None, "", "document", "library")
            or not identifier(state.get("job")) or not identifier(state.get("submitter"))
            or state.get("phase") not in job_summary.PHASES):
        return False
    instance, tenant = policy["instance"], policy["tenant"]
    if state.get("instance", instance) != instance or identifier(state.get("desttenant", tenant)) != tenant:
        return False
    if "instance" in state and "desttenant" in state:
        return True
    # Prior releases kept the deployment identity on each job. Require it to
    # match the locally configured identity before considering older records.
    worker = identifier(os.environ.get("AZURE_CLIENT_ID"))
    if not worker or identifier(state.get("destclient")) != worker:
        return False
    if "desttenant" in state:
        return True
    # The installer retained this tenant-bound mapping after verifying the
    # old policy against this installation and its storage account.
    return {"tenant": tenant, "id": identifier(state["submitter"])} in policy.get("legacyOwners", [])


def prefix(scope):
    return f'job-overview/v1/{scope["instance"]}/{scope["tenant"]}/'


def path(scope, owner, job):
    return prefix(scope) + owner + "/" + job


def markers(blobs, scope):
    return blobs.get_blob_client("jobs", "overview-checkpoints/" + prefix(scope) + "ready")


def mark_ready(blobs, scope, started):
    """Only a successful dispatcher scan may advance index freshness."""
    target = markers(blobs, scope)
    data = {"checked": str(started)}
    current = _properties(target)
    if current is None:
        try:
            target.upload_blob(secrets.token_bytes(32), metadata=data, overwrite=False)
            return
        except ResourceExistsError:
            current = target.get_blob_properties()
    if int(current.metadata["checked"]) < started:
        target.set_blob_metadata(data, etag=current.etag, match_condition=MatchConditions.IfNotModified)


def ready(blobs, scope):
    try:
        marker = markers(blobs, scope).download_blob()
        checked = int(marker.properties.metadata["checked"])
        key = marker.readall()
    except (ResourceNotFoundError, ValueError, TypeError, KeyError):
        raise Unavailable from None
    if not -60 <= time() - checked <= 240 or len(key) != 32:
        raise Unavailable
    return checked, key


def pages(blobs, folder):
    return blobs.get_container_client("jobs").list_blobs(name_starts_with=folder,
                                                          include=["metadata"], results_per_page=100)


def _encode(item):
    raw = json.dumps(item, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    encoded = b64encode(zlib.compress(raw, 1)).decode()
    if len(raw) > 32768 or len(encoded) > 7168:
        raise Unavailable
    return encoded


def decode(row, scope):
    """Bind the allowlisted summary to the installation and owner in its storage key."""
    try:
        packed = row.metadata["payload"]
        if len(packed) > 7168:
            raise Unavailable
        stream = zlib.decompressobj()
        raw = stream.decompress(b64decode(packed, validate=True), 32769)
        if not stream.eof or stream.unused_data or len(raw) > 32768:
            raise Unavailable
        item = json.loads(raw)
        owner, job = identifier(item["submitter"]), identifier(item["job"])
        if (not owner or not job or row.name != path(scope, owner, job)
                or item["destinationTenant"] != scope["tenant"]
                or item["phase"] not in job_summary.PHASES
                or type(item["archived"]) is not bool
                or type(item["revision"]) is not int
                or item["revision"] != int(row.metadata["revision"])):
            raise Unavailable
        datetime.fromisoformat(item["lastchange"])
        return item
    except (KeyError, ValueError, TypeError, zlib.error, RecursionError):
        raise Unavailable from None


def _properties(blob):
    try:
        return blob.get_blob_properties()
    except ResourceNotFoundError:
        return None


def persist(blobs, props, state, control, *, progress=False):
    """Refresh the parent summary. Only terminal reviews inspect retained package receipts."""
    blob = blobs.get_blob_client("jobs", path(control, control["submitter"], control["job"]))
    changed = props.last_modified
    for _ in range(3):
        old = _properties(blob)
        if old is not None:
            saved = old.metadata
            if (int(saved.get("revision", -1)) > control["revision"]
                    or int(saved.get("changed", -1)) > int(changed.timestamp())):
                return False
            if (progress and saved.get("phase") == state["phase"]
                    and saved.get("status") == control["status"]
                    and int(saved.get("revision", -1)) == control["revision"]
                    and time() - int(saved.get("published", 0)) < 15):
                return False
        item = job_summary.snapshot(blobs, state, changed, control)
        metadata = dict(archivepolicy=ARCHIVE_POLICY, payload=_encode(item), changed=str(int(changed.timestamp())), published=str(int(time())),
                        revision=str(control["revision"]), status=control["status"], phase=state["phase"],
                        parentetag=str(props.etag).strip('"'), outstanding=str(len(control["pending"])))
        # Share the existing conditional write. The log timer can skip unchanged
        # parents without inflating summaries or touching the document index.
        if item.get("fileLog") and (stamp := job_summary.file_log_stamp(item)):
            metadata["filelogstamp"] = stamp
        try:
            if old is None:
                blob.upload_blob(b"", metadata=metadata, overwrite=False)
            else:
                blob.set_blob_metadata(metadata, etag=old.etag, match_condition=MatchConditions.IfNotModified)
            return True
        except (ResourceExistsError, ResourceModifiedError):
            # A stop or archive can win while projecting the Worker sample.
            continue
    raise Unavailable
