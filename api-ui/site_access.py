"""Tenant-bound delegated setup, separate from unattended source and target access."""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import UUID, uuid4

import msal
from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceModifiedError, ResourceNotFoundError
from azure.identity import ManagedIdentityCredential

from source_inventory import GRAPH, segment


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Keep delegated requests and review reads on their verified endpoint."""

    def redirect_request(self, *args, **kwargs):
        return None


class AccessError(Exception):
    def __init__(self, side, operation, code, sign_in=False):
        self.side, self.operation, self.code, self.sign_in = side, operation, code, sign_in
        self.retry_after = None
        self.site = self.principal = None
        super().__init__(f"{side}: {operation} ({code})")


def site_url(value):
    parsed = urllib.parse.urlsplit(value)
    parts = urllib.parse.unquote(parsed.path).strip("/").split("/")
    if (parsed.scheme != "https" or not parsed.hostname or parsed.netloc.casefold() != parsed.hostname
            or not parsed.hostname.endswith(".sharepoint.com") or parsed.query or parsed.fragment
            or any(p in (".", "..") or "\\" in p or any(ord(c) < 32 for c in p) for p in parts)):
        raise ValueError("Geef een directe HTTPS SharePoint-site- of bibliotheeklink op.")
    return parsed.hostname, "/" + "/".join(parts) if parts != [""] else ""


def sharepoint_url_key(value: str) -> tuple[str, str]:
    """Compare decoded site and library paths only. Keep the Graph URL and IDs intact."""
    host, path = site_url(value)
    return host, path.lower()


def tenant_url(value, configured):
    host, path = site_url(value)
    if host != site_url(configured)[0]:
        raise ValueError("De site hoort niet bij de ingestelde tenant.")
    return "https://" + host + "/".join(urllib.parse.quote(p, safe="") for p in path.split("/"))


def settings(side, policy):
    if side not in ("source", "destination"):
        raise ValueError("Onbekende aanmeldzijde.")
    prefix = "SOURCE" if side == "source" else "DESTINATION_DELEGATED"
    tenant = str(UUID(os.environ["SOURCE_TENANT_ID" if side == "source" else "DESTINATION_TENANT_ID"]))
    config = {"side": side, "tenant": tenant, "client": str(UUID(os.environ[prefix + "_CLIENT_ID"])),
              "origin": "https://" + site_url(policy[side])[0]}
    if side == "source":
        config["secret"] = os.environ["SOURCE_CLIENT_SECRET"]
    else:
        config["identity"] = str(UUID(os.environ["AZURE_CLIENT_ID"]))
    return config


def _client_assertion(identity):
    # This proves the Function's identity to the destination registration only.
    # SharePoint and Graph still receive tokens for the selected delegated user.
    try:
        with ManagedIdentityCredential(client_id=identity) as credential:
            assertion = credential.get_token("api://AzureADTokenExchange/.default").token
            if not assertion:
                raise ValueError
            return assertion
    except (AzureError, ValueError, OSError):
        raise AccessError("destination", "sign-in", "ClientAssertionUnavailable", True) from None


def msal_app(config, cache):
    # MSAL invokes the callable only for an actual token exchange or refresh.
    proof = (config["secret"] if config["side"] == "source"
             else {"client_assertion": lambda: _client_assertion(config["identity"])})
    try:
        return msal.ConfidentialClientApplication(config["client"], client_credential=proof,
            authority="https://login.microsoftonline.com/" + config["tenant"], token_cache=cache)
    except (OSError, RuntimeError, ValueError):
        # Discovery failures can include the provider response and request details.
        raise AccessError(config["side"], "sign-in", "AuthorizationUnavailable", True) from None


def _usable_token(result):
    return (isinstance(result, dict) and "error" not in result
            and isinstance(result.get("access_token"), str) and bool(result["access_token"].strip()))


def _valid_object_id(value):
    try:
        return isinstance(value, str) and (identifier := UUID(value)).int != 0 and str(identifier) == value.lower()
    except ValueError:
        return False


def session_blob(blobs, account, side):
    return blobs.get_blob_client("jobs", "delegated/" + str(UUID(account["id"])) + "/" + side + ".json")


def begin_sign_in(blobs, account, policy, side, selection):
    config = settings(side, policy)
    cache = msal.SerializableTokenCache()
    flow = msal_app(config, cache).initiate_auth_code_flow(
        [config["origin"] + "/AllSites.FullControl"],
        redirect_uri=policy["origin"] + "/auth/" + side + "/callback",
        state=str(uuid4()), prompt="select_account", response_mode="fragment")
    if "auth_uri" not in flow:
        raise AccessError(side, "sign-in", "AuthorizationUnavailable", True)
    record = {"owner": account["id"], "side": side, "tenant": config["tenant"], "client": config["client"],
              "instance": account.get("instance"), "ownerTenant": account.get("tenant"),
              "expires": time.time() + 600, "flow": flow, "selection": selection}
    blobs.get_blob_client("jobs", "delegated-flows/" + flow["state"] + ".json").upload_blob(
        json.dumps(record).encode(), overwrite=False)
    return flow["auth_uri"]


def finish_sign_in(blobs, account, policy, side, params):
    # State is an opaque UUID; never use arbitrary callback input as a blob path.
    state = str(UUID(params.get("state", "")))
    blob = blobs.get_blob_client("jobs", "delegated-flows/" + state + ".json")
    try:
        download = blob.download_blob()
        record = json.loads(download.readall())
    except ResourceNotFoundError:
        raise AccessError(side, "sign-in", "ExpiredFlow", True) from None
    config = settings(side, policy)
    if (record["owner"] != account["id"] or record["side"] != side
            or record["tenant"] != config["tenant"] or record["client"] != config["client"]
            or record.get("instance") != account.get("instance") or record.get("ownerTenant") != account.get("tenant")
            or record["expires"] <= time.time()):
        raise AccessError(side, "sign-in", "SessionMismatch", True)
    # Claim the one-time flow before redemption. Concurrent or replayed callbacks fail closed.
    blob.delete_blob(etag=download.properties.etag, match_condition=MatchConditions.IfNotModified)
    cache = msal.SerializableTokenCache()
    try:
        result = msal_app(config, cache).acquire_token_by_auth_code_flow(record["flow"], dict(params))
    except (OSError, RuntimeError, ValueError):
        # MSAL may include provider details or nonce values in an exception.
        raise AccessError(side, "sign-in", "AuthorizationUnavailable", True) from None
    claims = result.get("id_token_claims") if _usable_token(result) else None
    if (not isinstance(claims, dict) or claims.get("tid") != config["tenant"]
            or claims.get("aud") != config["client"] or not _valid_object_id(claims.get("oid"))):
        raise AccessError(side, "sign-in", "ConsentOrIdentityRejected", True)
    session = {"tenant": config["tenant"], "client": config["client"], "oid": claims["oid"],
               "owner": account["id"], "instance": account.get("instance"),
               "ownerTenant": account.get("tenant"), "side": side,
               "sessionId": str(uuid4()), "expires": time.time() + 3600, "cache": cache.serialize()}
    session_blob(blobs, account, side).upload_blob(json.dumps(session).encode(), overwrite=True)
    return record["selection"]


def _session_record(blob, side):
    try:
        session = blob.download_blob()
        saved = json.loads(session.readall())
        if not isinstance(saved, dict) or not session.properties.etag or not isinstance(saved.get("cache"), str):
            raise ValueError
        return saved, session.properties.etag
    except ResourceNotFoundError:
        raise AccessError(side, "sign-in", "MissingSession", True) from None
    except (TypeError, ValueError):
        raise AccessError(side, "sign-in", "SessionMismatch", True) from None


def _persist_renewal(blob, saved, etag, cache):
    # Older sessions bind browsing cursors to their ETag. Leave those records
    # untouched until the next sign-in provides a stable session ID.
    if "sessionId" not in saved or not cache.has_state_changed:
        return
    updated = dict(saved, cache=cache.serialize())
    try:
        blob.upload_blob(json.dumps(updated).encode(), overwrite=True, etag=etag,
                         match_condition=MatchConditions.IfNotModified)
    except ResourceModifiedError:
        # A concurrent renewal for the same login can win. Never overwrite a
        # new sign-in, even when it selected the same delegated account.
        current, _ = _session_record(blob, saved["side"])
        if dict(current, cache=None) != dict(saved, cache=None):
            raise AccessError(saved["side"], "sign-in", "SessionMismatch", True) from None
    except ResourceNotFoundError:
        raise AccessError(saved["side"], "sign-in", "MissingSession", True) from None


def _destination_create(operation: str, url: str, body: dict) -> bool:
    """Only exact Graph creation shapes. No arbitrary delegated write endpoint."""
    if not isinstance(body, dict) or not url.startswith(GRAPH + "/"):
        return False
    path = url[len(GRAPH):]
    if operation == "create-destination-library":
        return bool(re.fullmatch(r"/sites/[a-zA-Z0-9._-]+(?:%2C[0-9a-fA-F-]{36}){2}/lists", path)
                    and isinstance(body.get("displayName"), str)
                    and body == {"displayName": body["displayName"], "list": {"template": "documentLibrary"}})
    if operation == "create-destination-folder":
        return bool(re.fullmatch(r"/drives/(?:[A-Za-z0-9_.-]|%21)+/items/[a-zA-Z0-9_.-]+/children"
                                 r"\?@microsoft\.graph\.conflictBehavior=fail", path)
                    and isinstance(body.get("name"), str)
                    and body == {"name": body["name"], "folder": {}})
    return False


class DelegatedSite:
    """Delegated setup with read-only source content and limited destination creation."""
    def __init__(self, blobs, account, policy, side):
        self.side = side
        self.config = settings(side, policy)
        blob = session_blob(blobs, account, side)
        saved, etag = _session_record(blob, side)
        # Only the original record format relied solely on the owner/side path.
        binding = dict(owner=account["id"], side=side, instance=account.get("instance"), ownerTenant=account.get("tenant"))
        bound = "sessionId" in saved or any(key in saved for key in binding)
        if (saved.get("tenant") != self.config["tenant"] or saved.get("client") != self.config["client"]
                or not _valid_object_id(saved.get("oid"))
                or bound and any(key not in saved or saved[key] != value for key, value in binding.items())
                or "sessionId" in saved and not _valid_object_id(saved["sessionId"])
                or type(saved.get("expires")) not in (int, float) or not saved["expires"] > time.time()):
            raise AccessError(side, "sign-in", "SessionMismatch", True)
        cache = msal.SerializableTokenCache()
        try:
            cache.deserialize(saved["cache"])
        except (TypeError, ValueError):
            raise AccessError(side, "sign-in", "SessionMismatch", True) from None
        app = msal_app(self.config, cache)
        accounts = [a for a in app.get_accounts() if a.get("local_account_id") == saved["oid"]
                    and a.get("realm") == self.config["tenant"]]
        if len(accounts) != 1:
            raise AccessError(side, "sign-in", "AccountMismatch", True)
        # A new delegated sign-in invalidates outstanding browsing handles.
        self.session = (saved["tenant"], saved["client"], saved["oid"], saved["expires"], saved.get("sessionId", str(etag)))
        self.tokens = {}
        for resource, scopes in (("https://graph.microsoft.com", ["https://graph.microsoft.com/Sites.FullControl.All",
                                                                 "https://graph.microsoft.com/User.Read"]),
                                 (self.config["origin"], [self.config["origin"] + "/AllSites.FullControl"])):
            try:
                result = app.acquire_token_silent(scopes, account=accounts[0])
            except (OSError, RuntimeError, ValueError):
                raise AccessError(side, "sign-in", "AuthorizationUnavailable", True) from None
            if not _usable_token(result):
                raise AccessError(side, "sign-in", "DelegatedConsentRequired", True)
            # A cache hit can omit the ID token. Verify any claims supplied by renewal.
            claims = result.get("id_token_claims")
            if "id_token_claims" in result and (
                    not isinstance(claims, dict) or claims.get("oid") != saved["oid"]
                    or claims.get("tid") != saved["tenant"] or claims.get("aud") != saved["client"]):
                raise AccessError(side, "sign-in", "AccountMismatch", True)
            self.tokens[resource] = result["access_token"]
        _persist_renewal(blob, saved, etag, cache)

    def request(self, operation, url, body=None):
        if url.startswith(GRAPH + "/"):
            resource = "https://graph.microsoft.com"
        elif url.startswith(self.config["origin"] + "/") and "/_api/" in url:
            resource = self.config["origin"]
        else:
            raise AccessError(self.side, operation, "UnexpectedResource")
        if body is not None:
            # Do not expose a generic delegated source write capability.
            grant = operation == "site-grant" and url.startswith(GRAPH + "/sites/") and url.endswith("/permissions")
            if not grant and not (self.side == "destination" and _destination_create(operation, url, body)):
                raise AccessError(self.side, operation, "MutationForbidden")
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, headers={
            "Authorization": "Bearer " + self.tokens[resource], "Accept": "application/json" if resource ==
            "https://graph.microsoft.com" else "application/json;odata=nometadata",
            "Content-Type": "application/json"})
        # Graph and REST setup requests must never forward delegated tokens across redirects.
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=60) as result:
                return json.load(result)
        except urllib.error.HTTPError as error:
            code = "HTTP" + str(error.code)
            failure = AccessError(self.side, operation, code)
            if error.code in (429, 503):
                delay = (error.headers or {}).get("Retry-After", "")
                failure.retry_after = int(delay) if delay.isascii() and delay.isdigit() and len(delay) <= 6 else 30
            error.close()
            raise failure from None

    def collection(self, url):
        while url:
            page = self.request("site-read", url)
            yield from page["value"]
            url = page.get("@odata.nextLink") or page.get("odata.nextLink")

    def resolve(self, value, configured):
        url = tenant_url(value, configured)
        host, path = site_url(url)
        while True:
            try:
                site = self.request("resolve-site", GRAPH + "/sites/" + host + ":" +
                    ("/".join(segment(p) for p in path.split("/")) or "/"))
                break
            except AccessError as error:
                if error.code != "HTTP404" or not path:
                    raise
                path = path.rsplit("/", 1)[0]
        actual = tenant_url(site["webUrl"], configured).rstrip("/")
        if sharepoint_url_key(actual) != (host, path.lower()):
            raise AccessError(self.side, "resolve-site", "SiteMismatch")
        if site["id"].split(",")[0].lower() != host:
            raise AccessError(self.side, "resolve-site", "TenantMismatch")
        return {"id": site["id"], "webUrl": actual}

    def require_owner(self, site):
        api = site["webUrl"] + "/_api/web"
        user = self.request("owner-check", api + "/currentuser?$select=Id,IsSiteAdmin")
        if user.get("IsSiteAdmin") is True:
            return
        owners = self.request("owner-check", api + "/AssociatedOwnerGroup?$select=Id")

        if type(owners.get("Id")) is not int or owners["Id"] <= 0:
            raise AccessError(self.side, "owner-check", "OwnerGroupUnavailable")

        def verify_effective_permissions():
            # Only AddAndCustomizePages may be absent on sites blocking custom scripts.
            mask = self.request("owner-check", api + "/effectivebasepermissions")
            full_low = 0xFFFFFFFF
            add_and_customize_pages = 0x40000
            allowed_low = (str(full_low), str(full_low ^ add_and_customize_pages))
            if (not isinstance(mask, dict) or str(mask.get("High")) != str(0x7FFFFFFF)
                    or str(mask.get("Low")) not in allowed_low):
                raise AccessError(self.side, "owner-check", "EffectiveFullControlRequired", True)

        # Use the caller's effective SharePoint group membership, never an app-only permission mask.
        url = api + "/currentuser/groups?$select=Id"
        while url:
            groups = self.request("owner-check", url)
            if owners.get("Id") in [g["Id"] for g in groups["value"]]:
                verify_effective_permissions()
                return
            url = groups.get("odata.nextLink") or groups.get("@odata.nextLink")
        # SharePoint's Groups property omits membership inherited through Entra groups.
        # Resolve only the signed-in user's own memberships/ownerships using User.Read.
        memberships = owned = None
        for principal in self.collection(api + "/sitegroups/getbyid(" + str(int(owners["Id"])) + ")/users?$select=LoginName"):
            claim = principal.get("LoginName", "").casefold().split("|")
            if len(claim) != 3 or (claim[0],claim[1]) not in (
                    ("c:0t.c","tenant"), ("c:0o.c","federateddirectoryclaimprovider")):
                continue
            owner_claim = claim[2].endswith("_o") and claim[0] == "c:0o.c"
            group_id = str(UUID(claim[2][:-2] if owner_claim else claim[2]))
            if owner_claim:
                if owned is None:
                    owned = {o["id"].casefold() for o in self.collection(GRAPH + "/me/ownedObjects")
                             if o.get("@odata.type") == "#microsoft.graph.group"}
                if group_id in owned:
                    verify_effective_permissions()
                    return
            else:
                if memberships is None:
                    memberships = {g["id"].casefold() for g in self.collection(GRAPH + "/me/transitiveMemberOf")
                                   if g.get("@odata.type") == "#microsoft.graph.group"}
                if group_id in memberships:
                    verify_effective_permissions()
                    return
        raise AccessError(self.side, "owner-check", "SiteOwnerRequired")


def verified_sites(blobs, account, policy, data):
    # Validate both URLs and both sessions before any tenant calls or grant writes.
    for side in ("source", "destination"):
        tenant_url(data[side], policy[side])
    source = DelegatedSite(blobs, account, policy, "source")
    destination = DelegatedSite(blobs, account, policy, "destination")
    sites = [source.resolve(data["source"], policy["source"]),
             destination.resolve(data["destination"], policy["destination"])]
    source.require_owner(sites[0])
    destination.require_owner(sites[1])
    return source, destination, sites


def grant_plans(source, destination, sites):
    plans = []
    for client, site, principal, role in (
            (source, sites[0], os.environ["SOURCE_CLIENT_ID"], "read"),
            (destination, sites[1], os.environ["AZURE_CLIENT_ID"], "fullcontrol")):
        principal = str(UUID(principal))
        matches = []
        try:
            for permission in client.collection(GRAPH + "/sites/" + segment(site["id"]) + "/permissions"):
                identities = permission.get("grantedToIdentitiesV2", []) + permission.get("grantedToIdentities", [])
                if any(i.get("application", {}).get("id", "").casefold() == principal for i in identities):
                    matches.append(permission)
            if any(set(p.get("roles", [])) != {role} for p in matches):
                raise AccessError(client.side, "grant-readback", "ExistingGrantRoleMismatch")
        except AccessError as error:
            error.site, error.principal = site["webUrl"], principal
            raise
        plans.append({"side":client.side, "site":site["webUrl"], "siteId":site["id"],
                      "principal":principal, "role":role, "ready":bool(matches)})
    return plans


def establish_grants(source, destination, sites):
    # Inspect both grants first: an unreadable or conflicting grant must not cause a write on the other side.
    plans = grant_plans(source, destination, sites)
    for client, plan in zip((source, destination), plans):
        if plan["ready"]:
            continue
        try:
            # Graph uses the application client ID for identity. Supply a descriptive
            # display name as in the Entra setup scripts, without directory lookup.
            application = {"id":plan["principal"], "displayName":(
                "SPMove source reader" if plan["side"] == "source" else "SPMove destination worker")}
            client.request("site-grant", GRAPH + "/sites/" + segment(plan["siteId"]) + "/permissions", {
                "roles":[plan["role"]], "grantedToIdentities":[{"application":application}]})
            # A partial success is durable at SharePoint. Retry reads and reuses it before doing any further writes.
            verified = grant_plans(source, destination, sites)
            if not verified[0 if client.side == "source" else 1]["ready"]:
                raise AccessError(client.side, "grant-readback", "GrantNotVisible")
        except AccessError as error:
            if error.site is None:
                error.site, error.principal = plan["site"], plan["principal"]
            raise
    return grant_plans(source, destination, sites)
