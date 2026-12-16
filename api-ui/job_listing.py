"""Filter authorized parent summaries before computing counts and paging."""
from datetime import datetime
import hashlib
import hmac
import json
from time import time

import job_control
import job_index
import job_summary
import selection_scope


FILTERS = {"submitter": "submitter", "status": "phase", "source": "sourcename", "destination": "destname"}
PAGE_SIZE = 25


def _order(item):
    phase = item["phase"]
    rank = (0 if phase in (*job_control.ACTIVE, "stopping", "cancelling", *job_control.PAUSES) else
            1 if phase in ("preview", "review", "indeterminate") else 2)
    return rank, -datetime.fromisoformat(item["lastchange"]).timestamp(), item["job"]


def _signature(key, context, position, expiry):
    data = json.dumps([context, position, expiry], separators=(",", ":"), sort_keys=True).encode()
    return hmac.digest(key, data, "sha256").hex()


def _page(key, context, token, items):
    offset = 0
    now = int(time())
    if token is not None:
        try:
            offset_text, end, signature = token.split(".")
            offset, expiry = int(offset_text), int(end)
            if (not 0 < offset < len(items) or offset % PAGE_SIZE or expiry <= now
                    or not hmac.compare_digest(_signature(key, context, offset, expiry), signature)):
                raise job_control.Conflict
        except (ValueError, TypeError):
            raise job_control.Conflict from None
    next_page = None
    if offset + PAGE_SIZE < len(items):
        position, expiry = offset + PAGE_SIZE, now + 900
        next_page = f"{position}.{expiry}." + _signature(key, context, position, expiry)
    return items[offset:offset + PAGE_SIZE], next_page


def _options(rows):
    options = {}
    for key, field in FILTERS.items():
        labels = {row[field]: row["submitterLabel"] if key == "submitter" else row[field]
                  for row in rows}
        options[key] = sorted((dict(value=value, label=label) for value, label in labels.items()),
                              key=lambda o: (o["label"].casefold(), o["value"]))
    return options


def list_jobs(blobs, account, policy, action, query):
    all_jobs = action == "all-jobs"
    scope = job_index.installation()
    viewer = job_index.identifier(account["id"])
    if (action not in ("all-jobs", "jobs") or all_jobs and not account["administrator"] or not viewer
            or any(account[k] != v or policy[k] != v for k, v in scope.items())):
        raise PermissionError
    allowed = {"archived", "continuation"} | (set(FILTERS) if all_jobs else set())
    if set(query) - allowed:
        raise PermissionError
    if (query.get("archived", "false") not in ("true", "false")
            or any(not isinstance(value, str) or not 1 <= len(value) <= 320 for value in query.values())):
        raise ValueError("Ongeldig filter.")
    archived = query.get("archived") == "true"
    filters = {k: query[k] for k in FILTERS if k in query}
    checked, key = job_index.ready(blobs, scope)
    folder = job_index.prefix(scope) + ("" if all_jobs else viewer + "/")
    rows = []
    for row in job_index.pages(blobs, folder):
        item = job_index.decode(row, scope)
        if not all_jobs and item["submitter"] != viewer:
            continue
        if not archived and item["archived"]:
            continue
        rows.append(job_summary.overview(item) if all_jobs else item)
    options = _options(rows) if all_jobs else {}
    selected = sorted((r for r in rows if all(r[FILTERS[k]] == v for k, v in filters.items())), key=_order)
    # Bind a page to the exact authorized order. A progress-only refresh is cheap.
    order = hashlib.sha256("".join(item["job"] for item in selected).encode()).hexdigest()
    context = [scope, viewer, account["administrator"], action, filters, archived, order]
    items, next_page = _page(key, context, query.get("continuation"), selected)
    for item in items:
        if not job_control.enabled():
            item.update(canArchive=False, canStop=False, canPause=False, canResume=False)
            item.pop("canRelease", None)
    identity = dict(scope, id=viewer, label=account["upn"], administrator=account["administrator"])
    result = dict(jobs=items, total=len(selected), filters=options, continuation=next_page,
                  viewer=identity, view=action, checked=checked)
    if not all_jobs:
        result.update(source=policy["source"], destination=policy["destination"],
                      selection=selection_scope.capability(policy))
    return result
