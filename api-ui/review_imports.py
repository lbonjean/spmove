"""Identify retained reservations whose SharePoint imports have already ended."""
from datetime import datetime
from uuid import UUID
import zlib

from azure.core.exceptions import ResourceNotFoundError

import pipeline_store


def ended_package(blobs, state: dict, key: str) -> dict | None:
    """A matched JobEnd proves that processing ended, without claiming success."""
    try:
        data = pipeline_store.read(pipeline_store.record(blobs, state["job"], key))
        work = data["local"]["package"]
        service = work["import"]
        clock = data["serviceClock"]
        report = data["serviceReport"]
        if (data["step"] != "uncertain" or data["parent"] != state["job"]
                or data["key"] != key or work["child"] != key or service["job"] != key
                or service["parent"] != state["job"] or service["phase"] != "indeterminate"
                or service.get("error") != "ImportConfirmationRequired" or data.get("pollFault")
                or not UUID(service["importid"]).int or clock.get("ambiguous")
                or report.get("event") != "JobEnd" or report["stamp"] != clock["JobEnd"]
                or any(state.get(field) != service.get(field) for field in (
                    "submitter", "site", "desttenant", "destsite", "destdrive", "destfolder", "destpath",
                    "sourcesite", "sourcedrive", "sourcetenant", "scopedigest", "copyflow", "versionmode",
                    "sourceclient", "destclient", "sync"))):
            return None
        datetime.fromisoformat(clock["JobEnd"])
        return data
    except (ResourceNotFoundError, ValueError, TypeError, KeyError, AttributeError, OSError, EOFError, zlib.error):
        return None


def eligible(state: dict, control: dict) -> bool:
    """Only a closed review with known package reservations can supply a receipt."""
    if (control["status"] != "review" or state.get("phase") not in ("indeterminate", "review")
            or state.get("parent") or not state.get("ended") or state.get("parserrestore") == "pending"
            or state.get("packagephase") or state.get("importid") or state.get("importwaiting") not in (None, "", "0")):
        return False
    pending = control["pending"]
    if not pending:
        return False  # A missing reservation cannot prove that a lost submission ended.
    from pipeline_buffer import MAX_PACKAGES
    return (state.get("kind") == "library" and len(pending) <= MAX_PACKAGES
            and all(kind == "pipeline" for kind in pending.values())
            and state.get("importactive") == str(len(pending))
            and (state.get("pipelinestages") or "").split(",") == ["uncertain"] * len(pending))


def closed(blobs, state: dict, control: dict) -> bool:
    """Check all retained packages on projection and again on an archive request."""
    if blobs is None or not eligible(state, control):
        return False
    seen = set()
    for key in control["pending"]:
        data = ended_package(blobs, state, key)
        if data is None:
            return False
        import_id = UUID(data["local"]["package"]["import"]["importid"])
        if import_id in seen:
            return False
        seen.add(import_id)
    return True


def receipt(blobs, credential, policy: dict, state: dict, control: dict) -> dict | None:
    """Read the recorded totals or replay one status page for older reviews. No job writes."""
    from document_import import DocumentImport, ImportFailure
    from import_clock import observe
    from import_receipt import DOCUMENT_COUNT, end_counts
    from site_access import NoRedirect, tenant_url
    from urllib.request import build_opener

    if not eligible(state, control) or len(control["pending"]) != 1:
        return None
    data = ended_package(blobs, state, next(iter(control["pending"])))
    if data is None:
        return None
    try:
        if "endCounts" in data["serviceReport"]:
            counts = end_counts(data["serviceReport"]["endCounts"])
        else:
            service = data["local"]["package"]["import"]
            cursor = service.get("cursor", "0")
            if (not isinstance(cursor, str) or not cursor.isascii() or not cursor.isdigit() or len(cursor) > 20
                    or tenant_url(state["site"], policy["destination"]) != state["site"]
                    or not state.get("destclient") or not state.get("desttenant")):
                return None
            job_id = str(UUID(service["importid"]))
            reader = DocumentImport(state, blobs, credential)
            reader.http = build_opener(NoRedirect())
            _, events = reader.migration_events(job_id, int(cursor))
            ends = [event for event in events if event.get("Event") == "JobEnd"]
            clock = {}
            observe(clock, job_id, ends)
            if len(ends) != 1 or clock.get("JobEnd") != data["serviceClock"]["JobEnd"]:
                return None
            counts = end_counts(ends[0])
        return dict(job=state["job"], documents=counts.get(DOCUMENT_COUNT), creations=counts.get("FilesCreated"),
                    errors=counts.get("TotalErrors"), warnings=counts.get("TotalWarnings"))
    except (ImportFailure, KeyError, TypeError, ValueError, AttributeError, OSError):
        return None
