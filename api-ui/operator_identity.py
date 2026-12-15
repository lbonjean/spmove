"""Translate protected SWA sign-in claims to private, installation-bound operators."""
import base64
import hashlib
import json
import os
import re
from uuid import UUID

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError


OPERATOR = "spmoveoperator"
ADMINISTRATOR = "spmoveadministrator"
TENANT = {"tid", "http://schemas.microsoft.com/identity/claims/tenantid"}
OBJECT = {"oid", "http://schemas.microsoft.com/identity/claims/objectidentifier"}
ROLE = {"roles", "http://schemas.microsoft.com/ws/2008/06/identity/claims/role"}


def _uuid(value):
    if not isinstance(value, str) or not (identifier := UUID(value)).int or str(identifier) != value.lower():
        raise ValueError
    return str(identifier)


def _context(principal):
    if not isinstance(principal, dict) or principal.get("identityProvider") != "aad":
        raise ValueError
    instance = os.environ["SPMOVE_INSTANCE"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", instance):
        raise ValueError
    user, label = principal["userId"], principal["userDetails"]
    for field in (user, label):
        if not isinstance(field, str) or not field.strip() or len(field) > 512 or not field.isprintable():
            raise ValueError
    return dict(version=1, instance=instance, provider="aad", userId=user,
                tenant=_uuid(os.environ["DESTINATION_TENANT_ID"]),
                client=_uuid(os.environ["DESTINATION_DELEGATED_CLIENT_ID"]))


def _claims(payload, context):
    claims = payload["claims"]
    if not isinstance(claims, list) or not all(isinstance(c, dict) and isinstance(c.get("typ"), str)
                                               for c in claims):
        raise ValueError

    def values(types):
        result = set()
        for claim in claims:
            if claim["typ"] not in types:
                continue
            value = claim.get("val")
            # SWA can supply repeated mapped role claims. The Entra roles claim
            # itself is a string array. Never split a label or read userRoles here.
            entries = value if claim["typ"] == "roles" and isinstance(value, list) else [value]
            if not all(isinstance(entry, str) for entry in entries):
                raise ValueError
            result.update(entries)
        return result

    if {_uuid(value) for value in values(TENANT)} != {context["tenant"]}:
        raise ValueError
    # SWA validates the token. Its callback may omit issuer and audience.
    issuer = "https://login.microsoftonline.com/" + context["tenant"] + "/v2.0"
    if values({"iss"}) - {issuer} or {_uuid(value) for value in values({"aud"})} - {context["client"]}:
        raise ValueError
    owner, = {_uuid(value) for value in values(OBJECT)}
    try:
        roles = values(ROLE)
    except ValueError:
        # A recognized account with malformed grants must lose stale privileges.
        return owner, []
    if "Administrator" in roles:
        return owner, [OPERATOR, ADMINISTRATOR]
    return owner, [OPERATOR] if "Operator" in roles else []


def _binding(blobs, context):
    # An SWA ID is an opaque per-site key, even when it resembles an Entra GUID.
    digest = hashlib.sha256(context["userId"].encode()).hexdigest()
    return blobs.get_blob_client("jobs", f"operator-bindings/v1/{context['instance']}/aad/{digest}.json")


def _assignment(blobs, context, owner):
    return blobs.get_blob_client("jobs", f"operator-roles/v1/{context['instance']}/{context['tenant']}/{owner}.json")


def _read(blob):
    try:
        download = blob.download_blob()
    except ResourceNotFoundError:
        return None, None
    record = json.loads(download.readall())
    if not isinstance(record, dict) or not download.properties.etag:
        raise ValueError
    return record, download.properties.etag


def assign_roles(blobs, payload) -> list[str]:
    """Only for SWA's reserved auth.rolesSource POST, never an operator action."""
    try:
        if isinstance(payload, dict):
            payload.pop("accessToken", None)
        context = _context(payload)
        owner, roles = _claims(payload, context)
        identity = dict(context, id=owner)
        binding = _binding(blobs, context)
        previous, _ = _read(binding)
        if previous is not None and previous != identity:
            return []
        # A new website ID can belong to a returning operator. Keep one current
        # assignment per Entra identity so old website sessions lose stale roles.
        assignment = _assignment(blobs, context, owner)
        current, etag = _read(assignment)
        if not roles and current is None:
            return []
        if previous is None and roles:
            binding.upload_blob(json.dumps(identity).encode(), overwrite=False)
        updated = dict(identity, upn=payload["userDetails"], roles=roles)
        if current != updated:
            conditions = (dict(overwrite=True, etag=etag, match_condition=MatchConditions.IfNotModified)
                          if current is not None else dict(overwrite=False))
            assignment.upload_blob(json.dumps(updated).encode(), **conditions)
        return roles
    except (ValueError, KeyError, TypeError, ResourceExistsError, ResourceModifiedError):
        # Never retry a racing sign-in with possibly obsolete privileges.
        return []


def verified_operator(blobs, req, policy) -> dict:
    """The protected linked backend supplies SWA principals without raw claims."""
    try:
        encoded = req.headers["X-MS-CLIENT-PRINCIPAL"]
        principal = json.loads(base64.b64decode(encoded, validate=True))
        context = _context(principal)
        if (policy["instance"] != context["instance"] or policy["tenant"] != context["tenant"]
                or req.method not in ("GET", "POST")
                or req.method == "POST" and (not policy["origin"] or req.headers.get("Origin") != policy["origin"])):
            raise PermissionError
        roles = principal["userRoles"]
        if (not isinstance(roles, list) or not all(isinstance(role, str) for role in roles)
                or "authenticated" not in roles or OPERATOR not in roles):
            raise PermissionError
        identity, _ = _read(_binding(blobs, context))
        if identity is None or identity != dict(context, id=_uuid(identity["id"])):
            raise PermissionError
        saved, _ = _read(_assignment(blobs, context, identity["id"]))
        if (saved is None or saved["roles"] not in ([OPERATOR], [OPERATOR, ADMINISTRATOR])
                or saved != dict(identity, upn=principal["userDetails"], roles=saved["roles"])):
            raise PermissionError
        effective = [role for role in saved["roles"] if role in roles]
        return dict(id=identity["id"], tenant=identity["tenant"], instance=identity["instance"],
                    upn=saved["upn"], roles=effective, administrator=ADMINISTRATOR in effective)
    except (ValueError, KeyError, TypeError):
        raise PermissionError from None
