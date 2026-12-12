"""Resolve a trial document's authors before any import request is dispatched."""
import time
from uuid import UUID


class DirectoryUnavailable(Exception):
    """The site could not give a definitive account lookup result."""


def resolve_revisions(rows, source_tenant, mappings, submitter, lookup, sleep=time.sleep):
    tenant_map = mappings.get(str(UUID(source_tenant)), {})
    users = {}
    resolved = {}
    for row in rows:
        source_id = row["authorId"]
        if source_id not in users:
            unknown = source_id.startswith("unresolved:")
            entry = None if unknown else tenant_map.get(source_id)
            user, reason = submitter, "missing-source-identity" if unknown else "unmapped"
            if entry is not None:
                for attempt in range(3):
                    try:
                        matched = lookup(entry)
                        break
                    except DirectoryUnavailable:
                        if attempt == 2:
                            raise
                        sleep(2 ** attempt)
                if matched is None:
                    reason = "missing-target"
                else:
                    user, reason = matched, None
            users[source_id] = dict(sourceAuthorId=source_id, destinationLogin=user["login"],
                                    destinationAuthorId=str(UUID(user["id"])), systemId=user["systemId"], substitution=reason)
        resolved[row["label"]] = users[source_id].copy()
    return resolved
