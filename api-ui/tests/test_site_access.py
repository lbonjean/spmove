import base64
import json
import os
import time
import unittest
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from azure.core import MatchConditions
from azure.core.exceptions import ClientAuthenticationError, ResourceModifiedError, ResourceNotFoundError
from msal import ConfidentialClientApplication

from site_access import (AccessError, DelegatedSite, begin_sign_in, finish_sign_in,
                         tenant_url, verified_sites, establish_grants)


class SiteAccessTests(unittest.TestCase):
    def setUp(self):
        self.tenant, self.client, self.oid = (str(uuid4()) for _ in range(3))
        self.account = {"id": str(uuid4())}
        self.policy = {"source":"https://src.sharepoint.com/sites/original",
                       "destination":"https://dst.sharepoint.com/sites/original", "origin":"https://operator.test"}
        self.env = {"SOURCE_TENANT_ID":self.tenant, "SOURCE_CLIENT_ID":self.client,
                    "SOURCE_CLIENT_SECRET":"fixture", "DESTINATION_TENANT_ID":str(uuid4()),
                    "DESTINATION_DELEGATED_CLIENT_ID":str(uuid4()), "DESTINATION_DELEGATED_CLIENT_SECRET":"fixture",
                    "AZURE_CLIENT_ID":str(uuid4())}
        self.environment = patch.dict(os.environ, self.env)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.selection = {"source":"https://src.sharepoint.com/sites/new",
                          "destination":"https://dst.sharepoint.com/sites/new"}

    def site(self):
        site = DelegatedSite.__new__(DelegatedSite)
        site.side = "source"
        site.request = Mock()
        return site

    def simulated_sign_in(self, side, *, reject=None):
        """Exercise pinned MSAL with in-memory OIDC metadata, token endpoint and storage."""
        tenant = self.env["SOURCE_TENANT_ID" if side == "source" else "DESTINATION_TENANT_ID"]
        client = self.env["SOURCE_CLIENT_ID" if side == "source" else "DESTINATION_DELEGATED_CLIENT_ID"]
        authority = f"https://login.microsoftonline.com/{tenant}"
        token_url = authority + "/oauth2/v2.0/token"
        http = Mock()
        http.get.return_value = Mock(status_code=200, headers={}, text=json.dumps({
            "authorization_endpoint": authority + "/oauth2/v2.0/authorize",
            "token_endpoint": token_url, "issuer": authority + "/v2.0"}))
        requests = []

        def encoded(data):
            return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

        def exchange(url, *, data, **kwargs):
            self.assertEqual(url, token_url)
            self.assertEqual(data["client_id"], client)
            requests.append(data.copy())
            if reject == data["grant_type"]:
                return Mock(status_code=401, headers={}, text=json.dumps({
                    "error": "invalid_client", "error_description": "private-trust-detail"}))
            claims = dict(aud=client, tid=tenant, oid=self.oid, sub="synthetic", nonce=query["nonce"][0],
                          exp=int(time.time()) + 3600, iss=authority + "/v2.0", preferred_username="fixture@example.test")
            return Mock(status_code=200, headers={}, text=json.dumps({
                "access_token": "delegated-" + data["grant_type"], "token_type": "Bearer", "expires_in": 3600,
                "scope": data["scope"], "refresh_token": "synthetic-refresh",
                "client_info": encoded({"uid": self.oid, "utid": tenant}),
                "id_token": "fixture." + encoded(claims) + ".fixture"}))

        http.post.side_effect = exchange

        def offline_app(*args, **kwargs):
            return ConfidentialClientApplication(*args, **kwargs, instance_discovery=False, http_client=http)

        flow_blob, cache_blob, blobs = Mock(), Mock(), Mock()
        owner = dict(self.account, instance="fixture", tenant=self.env["DESTINATION_TENANT_ID"])

        def blob(container, path):
            self.assertEqual(container, "jobs")
            if path.startswith("delegated-flows/"):
                return flow_blob
            self.assertEqual(path, "delegated/" + owner["id"] + "/" + side + ".json")
            return cache_blob

        blobs.get_blob_client.side_effect = blob
        with patch("site_access.msal.ConfidentialClientApplication", side_effect=offline_app):
            url = begin_sign_in(blobs, owner, self.policy, side, self.selection)
            query = parse_qs(urlsplit(url).query)
            self.assertFalse(requests)
            self.assertEqual(query["client_id"], [client])
            self.assertEqual(query["code_challenge_method"], ["S256"])
            self.assertEqual(query["redirect_uri"], [self.policy["origin"] + "/auth/" + side + "/callback"])
            flow = flow_blob.upload_blob.call_args.args[0]
            flow_blob.download_blob.return_value.readall.return_value = flow
            params = {"state": query["state"][0], "code": "synthetic-code"}
            for other in (dict(owner, id=str(uuid4())), dict(owner, instance="other"), dict(owner, tenant=str(uuid4()))):
                with self.assertRaises(AccessError):
                    finish_sign_in(blobs, other, self.policy, side, params)
            with patch("site_access.time.time", return_value=json.loads(flow)["expires"]), self.assertRaises(AccessError):
                finish_sign_in(blobs, owner, self.policy, side, params)
            self.assertFalse(requests)
            flow_blob.delete_blob.assert_not_called()
            if reject == "authorization_code":
                with self.assertRaises(AccessError) as error:
                    finish_sign_in(blobs, owner, self.policy, side, params)
                self.assertNotIn("private-trust-detail", str(error.exception))
                cache_blob.upload_blob.assert_not_called()
                return requests
            self.assertEqual(finish_sign_in(blobs, owner, self.policy, side, params), self.selection)
            flow_blob.delete_blob.assert_called_once()
            saved = cache_blob.upload_blob.call_args.args[0]
            self.assertNotIn(b"synthetic-assertion", saved)
            self.assertNotIn(b"source-secret", saved)
            cache_blob.download_blob.return_value.readall.return_value = saved
            cache_blob.download_blob.return_value.properties.etag = "initial-session"
            if reject == "refresh_token":
                with self.assertRaises(AccessError) as error:
                    DelegatedSite(blobs, owner, self.policy, side)
                self.assertNotIn("private-trust-detail", str(error.exception))
                self.assertEqual(cache_blob.upload_blob.call_count, 1)
            else:
                site = DelegatedSite(blobs, owner, self.policy, side)
                self.assertEqual(site.tokens["https://graph.microsoft.com"], "delegated-refresh_token")
                self.assertEqual(site.tokens[site.config["origin"]], "delegated-authorization_code")
                self.assertEqual(cache_blob.upload_blob.call_count, 2)
                write = cache_blob.upload_blob.call_args
                self.assertEqual(write.kwargs, dict(overwrite=True, etag="initial-session",
                                                   match_condition=MatchConditions.IfNotModified))
                refreshed = write.args[0]
                self.assertNotIn(b"synthetic-assertion", refreshed)
                self.assertNotIn(b"source-secret", refreshed)
                self.assertEqual(dict(json.loads(saved), cache=None), dict(json.loads(refreshed), cache=None))
                self.assertEqual(site.session[-1], json.loads(saved)["sessionId"])
                self.assertNotIn("synthetic-refresh", str(site.session))
                # The next selection page must use the private cache without
                # another token request or a cursor-invalidating session change.
                count = len(requests)
                cache_blob.download_blob.return_value.readall.return_value = refreshed
                cache_blob.download_blob.return_value.properties.etag = "renewed-session"
                following = DelegatedSite(blobs, owner, self.policy, side)
                self.assertEqual(site.session, following.session)
                self.assertTrue(site.tokens == following.tokens)
                self.assertEqual(len(requests), count)
                self.assertEqual(cache_blob.upload_blob.call_count, 2)
            return requests

    def test_destination_assertion_is_fetched_for_code_and_renewal_without_a_secret(self):
        os.environ.pop("DESTINATION_DELEGATED_CLIENT_SECRET", None)
        with patch("site_access.ManagedIdentityCredential") as identity:
            get = identity.return_value.__enter__.return_value.get_token
            get.side_effect = [Mock(token="synthetic-assertion-1"), Mock(token="synthetic-assertion-2")]
            requests = self.simulated_sign_in("destination")
        self.assertEqual(identity.call_args_list, [call(client_id=self.env["AZURE_CLIENT_ID"])] * 2)
        self.assertEqual(get.call_args_list, [call("api://AzureADTokenExchange/.default")] * 2)
        self.assertEqual([r["grant_type"] for r in requests], ["authorization_code", "refresh_token"])
        for n, data in enumerate(requests, 1):
            self.assertEqual(data["client_assertion"], f"synthetic-assertion-{n}")
            self.assertEqual(data["client_assertion_type"], "urn:ietf:params:oauth:client-assertion-type:jwt-bearer")
            self.assertNotIn("client_secret", data)
        self.assertTrue(requests[0]["code_verifier"])

    def test_destination_trust_failure_never_falls_back_to_available_secret_or_app_permissions(self):
        for grant in ("authorization_code", "refresh_token"):
            with self.subTest(grant=grant), patch("site_access.ManagedIdentityCredential") as identity:
                identity.return_value.__enter__.return_value.get_token.return_value.token = "synthetic-assertion"
                requests = self.simulated_sign_in("destination", reject=grant)
                self.assertEqual(requests[-1]["grant_type"], grant)
                self.assertTrue(all("client_secret" not in request for request in requests))
        with patch("site_access.ManagedIdentityCredential") as identity, self.assertRaises(AccessError) as error:
            identity.return_value.__enter__.return_value.get_token.side_effect = ClientAuthenticationError(
                "private-trust-detail")
            self.simulated_sign_in("destination")
        self.assertEqual(error.exception.code, "ClientAssertionUnavailable")
        self.assertNotIn("private-trust-detail", str(error.exception))

    def test_source_code_and_renewal_keep_the_existing_secret_and_never_request_an_assertion(self):
        os.environ["SOURCE_CLIENT_SECRET"] = "source-secret$'\"\\synthetic 123!"
        with patch("site_access.ManagedIdentityCredential") as identity:
            requests = self.simulated_sign_in("source")
        identity.assert_not_called()
        self.assertEqual([r["grant_type"] for r in requests], ["authorization_code", "refresh_token"])
        for data in requests:
            self.assertEqual(data["client_secret"], os.environ["SOURCE_CLIENT_SECRET"])
            self.assertNotIn("client_assertion", data)

    def test_new_sites_allowed_only_within_the_configured_tenant_hostname(self):
        self.assertEqual(tenant_url(self.selection["source"], self.policy["source"]), self.selection["source"])
        for value in ("https://foreign.sharepoint.com/sites/new", "https://src.sharepoint.com.evil.test/sites/new",
                      "https://src.sharepoint.com:443/sites/new", "https://src.sharepoint.com/sites/%2e%2e",
                      "https://src.sharepoint.com/sites/x?redirect=foreign", "https://user@src.sharepoint.com/sites/x"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                tenant_url(value, self.policy["source"])

    def test_missing_expired_and_wrong_client_sessions_fail_before_tenant_requests(self):
        blobs = Mock()
        blobs.get_blob_client.return_value.download_blob.side_effect = ResourceNotFoundError()
        with self.assertRaises(AccessError) as error, patch("site_access.msal_app") as app:
            DelegatedSite(blobs, self.account, self.policy, "source")
        self.assertTrue(error.exception.sign_in)
        app.assert_not_called()
        blobs.get_blob_client.return_value.download_blob.side_effect = None
        for changed in ({"tenant":str(uuid4())}, {"client":str(uuid4())}, {"expires":time.time()-1},
                        {"owner":str(uuid4())}, {"side":"destination"}, {"ownerTenant":str(uuid4())},
                        {"instance":"other"}, {"oid":None}, {"oid":"invalid"}, {"sessionId":None},
                        {"sessionId":"invalid"}, {"expires":None}, {"cache":"invalid-private-data"}):
            saved = dict(tenant=self.tenant, client=self.client, oid=self.oid, expires=time.time()+3600,
                         owner=self.account["id"], side="source", instance=None, ownerTenant=None,
                         sessionId=str(uuid4()), cache="{}")
            saved.update(changed)
            blobs.get_blob_client.return_value.download_blob.return_value.readall.return_value = json.dumps(saved).encode()
            with self.subTest(changed=changed), self.assertRaises(AccessError), patch("site_access.msal_app") as app:
                DelegatedSite(blobs, self.account, self.policy, "source")
            app.assert_not_called()

    def test_partial_session_binding_never_uses_legacy_fallback(self):
        account = dict(self.account, instance="fixture", tenant=self.env["DESTINATION_TENANT_ID"])
        for missing in ("owner", "side", "instance", "ownerTenant"):
            saved = dict(tenant=self.tenant, client=self.client, oid=self.oid, expires=time.time()+3600,
                         owner=account["id"], side="source", instance=account["instance"], ownerTenant=account["tenant"],
                         sessionId=str(uuid4()), cache="{}")
            del saved[missing]
            blobs = Mock()
            blobs.get_blob_client.return_value.download_blob.return_value.readall.return_value = json.dumps(saved).encode()
            with self.subTest(missing=missing), self.assertRaises(AccessError), patch("site_access.msal_app") as app:
                DelegatedSite(blobs, account, self.policy, "source")
            app.assert_not_called()

    def test_renewal_races_never_overwrite_another_login_or_recreate_a_deleted_session(self):
        owner = dict(self.account, instance="fixture", tenant=self.env["DESTINATION_TENANT_ID"])
        saved = dict(tenant=self.tenant, client=self.client, oid=self.oid, expires=time.time()+3600,
                     owner=owner["id"], instance=owner["instance"], ownerTenant=owner["tenant"], side="source",
                     sessionId=str(uuid4()), cache="{}")
        for kind, change in (("other renewal", {}), ("new login", {"sessionId":str(uuid4())}),
                             ("owner replaced", {"owner":str(uuid4())}), ("deleted", None)):
            blobs, app = Mock(), Mock()
            blob = blobs.get_blob_client.return_value
            download = blob.download_blob.return_value
            download.properties.etag = "first"
            download.readall.side_effect = [
                json.dumps(saved).encode(),
                ResourceNotFoundError() if change is None else json.dumps(dict(saved, cache="new", **change)).encode(),
            ]
            blob.upload_blob.side_effect = ResourceModifiedError("private-error-detail")
            app.get_accounts.return_value = [dict(local_account_id=self.oid, realm=self.tenant)]
            app.acquire_token_silent.return_value = {"access_token":"private-token"}
            with self.subTest(case=kind), patch("site_access.msal_app", return_value=app), \
                    patch("site_access.msal.SerializableTokenCache") as cache, self.assertNoLogs():
                cache.return_value.has_state_changed = True
                cache.return_value.serialize.return_value = "private-cache"
                if kind == "other renewal":
                    site = DelegatedSite(blobs, owner, self.policy, "source")
                    self.assertEqual(site.session[-1], saved["sessionId"])
                else:
                    with self.assertRaises(AccessError) as error:
                        DelegatedSite(blobs, owner, self.policy, "source")
                    self.assertNotIn("private-", str(error.exception))
                blob.upload_blob.assert_called_once()
                self.assertEqual(blob.upload_blob.call_args.kwargs["etag"], "first")
                self.assertEqual(blob.upload_blob.call_args.kwargs["match_condition"], MatchConditions.IfNotModified)

    def test_discovery_errors_do_not_surface_provider_details(self):
        for side in ("source", "destination"):
            blobs = Mock()
            with self.subTest(side=side), patch("site_access.msal.ConfidentialClientApplication",
                    side_effect=ValueError("private-provider-response")), self.assertRaises(AccessError) as failure:
                begin_sign_in(blobs, self.account, self.policy, side, self.selection)
            self.assertEqual(failure.exception.code, "AuthorizationUnavailable")
            self.assertNotIn("private-", str(failure.exception))
            blobs.get_blob_client.assert_not_called()

    def test_both_sessions_verified_before_site_resolution(self):
        with patch("site_access.DelegatedSite",side_effect=[Mock(),AccessError("destination","sign-in","Missing",True)]) as site:
            with self.assertRaises(AccessError):
                verified_sites(Mock(), self.account, self.policy, self.selection)
            site.return_value.resolve.assert_not_called()

    def test_new_site_resolves_and_foreign_service_result_is_rejected(self):
        site = self.site()
        site.request.return_value = {"id":"src.sharepoint.com,site,web", "webUrl":self.selection["source"]}
        resolved = site.resolve(self.selection["source"],self.policy["source"])
        self.assertEqual(resolved["webUrl"], self.selection["source"])
        site.request.return_value = {"id":"dst.sharepoint.com,site,web", "webUrl":self.selection["source"]}
        with self.assertRaises(AccessError):
            site.resolve(self.selection["source"],self.policy["source"])

    def test_site_path_casing_keeps_graph_url_and_rejects_another_site(self):
        for side, host in (("source", "src"), ("destination", "dst")):
            site = self.site()
            site.side = side
            origin = f"https://{host}.sharepoint.com"
            request = origin + "/sites/itce/"
            actual = origin + "/sites/ITCE"
            site.request.return_value = {"id": host + ".sharepoint.com,site,web", "webUrl": actual}
            self.assertEqual(site.resolve(request, self.policy[side])["webUrl"], actual)
            site.request.assert_called_once_with("resolve-site",
                "https://graph.microsoft.com/v1.0/sites/" + host + ".sharepoint.com:/sites/itce")
            for other in ("/sites/ITCE2", "/teams/ITCE", "/sites/ITCE/archive", "/sites/IT%20CE"):
                with self.subTest(side=side, other=other), self.assertRaises(AccessError) as error:
                    site.resolve(origin + other, self.policy[side])
                self.assertEqual(error.exception.code, "SiteMismatch")

    def test_library_link_resolves_to_containing_site_only_on_not_found(self):
        site = self.site()
        site.request.side_effect = [AccessError("source","resolve-site","HTTP404"),
                                   {"id":"src.sharepoint.com,site,web", "webUrl":self.selection["source"]}]
        self.assertEqual(site.resolve(self.selection["source"]+"/Docs",self.policy["source"])["webUrl"],
                         self.selection["source"])
        site.request.side_effect = AccessError("source","resolve-site","HTTP403")
        with self.assertRaises(AccessError):
            site.resolve(self.selection["source"]+"/Docs",self.policy["source"])

    def test_readers_and_editors_are_not_owners_even_with_application_grants(self):
        for groups in ([{"Id":2}], [{"Id":3}], []):
            site = self.site()
            site.request.side_effect = [{"Id":10,"IsSiteAdmin":False},{"Id":1},{"value":groups},{"value":[]}]
            with self.subTest(groups=groups), self.assertRaises(AccessError) as error:
                site.require_owner({"webUrl":self.selection["source"]})
            self.assertEqual(error.exception.code, "SiteOwnerRequired")
            self.assertTrue(all(len(c.args)==2 for c in site.request.call_args_list))

    def test_site_admin_and_owner_group_members_are_accepted(self):
        for replies in ([{"Id":10,"IsSiteAdmin":True}],
                        [{"Id":10,"IsSiteAdmin":False},{"Id":1},{"value":[{"Id":1}]},
                         {"High":2147483647,"Low":4294967295}]):
            site = self.site()
            site.request.side_effect = replies
            site.require_owner({"webUrl":self.selection["source"]})

    def test_owner_membership_can_be_on_a_later_page(self):
        site = self.site()
        site.request.side_effect = [{"Id":10,"IsSiteAdmin":False},{"Id":1},
            {"value":[{"Id":2}],"odata.nextLink":self.selection["source"]+"/_api/next"}, {"value":[{"Id":1}]},
            {"High":2147483647,"Low":4294967295}]
        site.require_owner({"webUrl":self.selection["source"]})

    def test_owner_requires_complete_mask_except_custom_pages(self):
        full = 0xFFFFFFFF
        for mask in ({"High":432,"Low":1011030767}, {"High":2147483646,"Low":full},
                     {"High":2147483647,"Low":full ^ 0x02000000},
                     {"High":2147483647,"Low":4294705150},
                     {"High":2147483647,"Low":full + 1}, {"Low":full}, {}, None,
                     AccessError("source","owner-check","HTTP403")):
            site = self.site()
            site.request.side_effect = [{"IsSiteAdmin":False},{"Id":1},{"value":[{"Id":1}]},mask]
            with self.subTest(mask=mask), self.assertRaises(AccessError) as error:
                site.require_owner({"webUrl":self.selection["source"]})
            if isinstance(mask, AccessError):
                self.assertEqual(error.exception.code, "HTTP403")
            else:
                self.assertEqual(error.exception.code, "EffectiveFullControlRequired")
                self.assertTrue(error.exception.sign_in)

    def test_missing_group_identity_cannot_match_missing_membership_id(self):
        site = self.site()
        site.request.side_effect = [{"IsSiteAdmin":False},{},{"value":[{}]}]
        with self.assertRaises(AccessError) as error:
            site.require_owner({"webUrl":self.selection["source"]})
        self.assertEqual(error.exception.code, "OwnerGroupUnavailable")

    def test_nested_directory_membership_and_microsoft_365_ownership_are_supported(self):
        group_id=str(uuid4())
        for claim,endpoint in (("c:0t.c|tenant|"+group_id,"transitiveMemberOf"),
                               ("c:0o.c|federateddirectoryclaimprovider|"+group_id,"transitiveMemberOf"),
                               ("c:0o.c|federateddirectoryclaimprovider|"+group_id+"_o","ownedObjects")):
            site=self.site()
            site.request.side_effect=[{"Id":10,"IsSiteAdmin":False},{"Id":1},{"value":[]},
                {"value":[{"LoginName":claim}]},
                {"value":[],"@odata.nextLink":"https://graph.microsoft.com/v1.0/me/"+endpoint+"?$skiptoken=next"},
                {"value":[{"id":group_id,"@odata.type":"#microsoft.graph.group"}]},
                {"High":"2147483647","Low":"4294705151"}]
            with self.subTest(claim=claim):
                site.require_owner({"webUrl":self.selection["source"]})
                self.assertEqual(site.request.call_args.args, ("owner-check",
                    self.selection["source"] + "/_api/web/effectivebasepermissions"))
                self.assertTrue(any("/me/"+endpoint in c.args[1] for c in site.request.call_args_list))

    def test_unrelated_group_and_directory_read_failure_do_not_establish_ownership(self):
        group_id=str(uuid4())
        for result in ({"value":[{"id":str(uuid4()),"@odata.type":"#microsoft.graph.group"}]},
                       AccessError("source","owner-check","HTTP403")):
            site=self.site()
            site.request.side_effect=[{"Id":10,"IsSiteAdmin":False},{"Id":1},{"value":[]},
                {"value":[{"LoginName":"c:0t.c|tenant|"+group_id}]},result]
            with self.subTest(result=result),self.assertRaises(AccessError):
                site.require_owner({"webUrl":self.selection["source"]})

    def test_either_ownership_failure_stops_before_libraries_or_mutations(self):
        for side in (0,1):
            sites = [Mock(), Mock()]
            sites[side].require_owner.side_effect = AccessError("source" if side==0 else "destination","owner-check","SiteOwnerRequired")
            with self.subTest(side=side), patch("site_access.DelegatedSite",side_effect=sites):
                with self.assertRaises(AccessError):
                    verified_sites(Mock(),self.account,self.policy,self.selection)
            for site in sites:
                site.collection.assert_not_called()
                site.request.assert_not_called()

    def test_sign_in_keeps_selection_private_and_uses_configured_source_client(self):
        blobs, app = Mock(), Mock()
        state = str(uuid4())
        app.initiate_auth_code_flow.return_value = {"state":state,"auth_uri":"https://login.microsoftonline.com/authorize"}
        with patch("site_access.msal_app",return_value=app) as factory:
            url = begin_sign_in(blobs,self.account,self.policy,"source",self.selection)
        self.assertEqual(factory.call_args.args[0]["client"],self.client)
        self.assertEqual(app.initiate_auth_code_flow.call_args.kwargs["redirect_uri"],
                         self.policy["origin"] + "/auth/source/callback")
        self.assertEqual(app.initiate_auth_code_flow.call_args.kwargs["response_mode"], "fragment")
        saved = json.loads(blobs.get_blob_client.return_value.upload_blob.call_args.args[0])
        self.assertEqual(saved["selection"], self.selection)
        self.assertNotIn("sharepoint",url)

    def test_real_msal_generates_code_only_fragment_response_and_keeps_pkce_private(self):
        http = Mock()
        http.get.return_value.status_code = 200
        http.get.return_value.headers = {}
        http.get.return_value.text = json.dumps({
            "authorization_endpoint":"https://login.microsoftonline.com/" + self.tenant + "/oauth2/v2.0/authorize",
            "token_endpoint":"https://login.microsoftonline.com/" + self.tenant + "/oauth2/v2.0/token"})
        app = ConfidentialClientApplication(self.client, client_credential="private-fixture",
            authority="https://login.microsoftonline.com/" + self.tenant,
            instance_discovery=False, http_client=http)
        blobs = Mock()
        with patch("site_access.msal_app", return_value=app):
            url = begin_sign_in(blobs, self.account, self.policy, "source", self.selection)
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["client_id"], [self.client])
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["response_mode"], ["fragment"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        saved = json.loads(blobs.get_blob_client.return_value.upload_blob.call_args.args[0])
        self.assertTrue(saved["flow"]["code_verifier"])
        self.assertNotIn(saved["flow"]["code_verifier"], url)
        self.assertNotIn("private-fixture", url)

    def test_callback_rejects_wrong_owner_client_tenant_or_expired_state_before_redemption(self):
        for changed in ({"owner":str(uuid4())}, {"client":str(uuid4())}, {"tenant":str(uuid4())},
                        {"side":"destination"}, {"expires":0}):
            record = dict(owner=self.account["id"],side="source",client=self.client,tenant=self.tenant,
                          expires=time.time()+600)
            record.update(changed)
            blobs=Mock()
            blobs.get_blob_client.return_value.download_blob.return_value.readall.return_value=json.dumps(record).encode()
            with self.subTest(changed=changed), patch("site_access.msal_app") as app, self.assertRaises(AccessError):
                finish_sign_in(blobs,self.account,self.policy,"source",{"state":str(uuid4()),"code":"fixture"})
            app.assert_not_called()
            blobs.get_blob_client.return_value.delete_blob.assert_not_called()

    def test_callback_rejects_denied_consent_and_wrong_token_identity(self):
        valid = {"tid":self.tenant,"aud":self.client,"oid":self.oid}
        for result in (None, {"error":"access_denied"}, {"access_token":"fixture","id_token_claims":None},
                       {"access_token":"fixture","id_token_claims":dict(valid,tid=str(uuid4()))},
                       {"access_token":"fixture","id_token_claims":dict(valid,aud=str(uuid4()))},
                       {"access_token":"fixture","id_token_claims":dict(valid,oid="invalid")},
                       {"access_token":"fixture","id_token_claims":dict(valid,oid="0"*32)},
                       {"access_token":"fixture","id_token_claims":valid,"error":"invalid_client"},
                       {"access_token":"","id_token_claims":valid}):
            blobs, app = Mock(), Mock()
            record = dict(owner=self.account["id"],side="source",client=self.client,tenant=self.tenant,
                          expires=time.time()+600,flow={"state":"state"},selection=self.selection)
            blobs.get_blob_client.return_value.download_blob.return_value.readall.return_value=json.dumps(record).encode()
            app.acquire_token_by_auth_code_flow.return_value = result
            with self.subTest(result=result), patch("site_access.msal_app",return_value=app), self.assertRaises(AccessError):
                finish_sign_in(blobs,self.account,self.policy,"source",{"state":str(uuid4()),"code":"fixture"})
            blobs.get_blob_client.return_value.upload_blob.assert_not_called()

    def test_successful_callback_saves_only_server_side_tokens_and_returns_urls(self):
        blobs, app = Mock(), Mock()
        record = dict(owner=self.account["id"],side="source",client=self.client,tenant=self.tenant,
                      expires=time.time()+600,flow={"state":"state"},selection=self.selection)
        blobs.get_blob_client.return_value.download_blob.return_value.readall.return_value=json.dumps(record).encode()
        app.acquire_token_by_auth_code_flow.return_value = {
            "access_token":"private-token", "id_token_claims":{"tid":self.tenant,"aud":self.client,"oid":self.oid}}
        with patch("site_access.msal_app",return_value=app):
            result = finish_sign_in(blobs,self.account,self.policy,"source",{"state":str(uuid4()),"code":"fixture"})
        self.assertEqual(result,self.selection)
        saved = json.loads(blobs.get_blob_client.return_value.upload_blob.call_args.args[0])
        self.assertEqual(saved["client"],self.client)
        blobs.get_blob_client.return_value.delete_blob.assert_called_once()

    def test_consumed_flow_cannot_be_redeemed_again(self):
        blobs, app = Mock(), Mock()
        state = str(uuid4())
        record = dict(owner=self.account["id"], side="source", client=self.client, tenant=self.tenant,
                      expires=time.time()+600, flow={"state":state}, selection=self.selection)
        blobs.get_blob_client.return_value.download_blob.return_value.readall.return_value = json.dumps(record).encode()
        blobs.get_blob_client.return_value.delete_blob.side_effect = ResourceModifiedError("already consumed")
        with patch("site_access.msal_app", return_value=app), self.assertRaises(ResourceModifiedError):
            finish_sign_in(blobs, self.account, self.policy, "source", {"state":state,"code":"fixture"})
        app.acquire_token_by_auth_code_flow.assert_not_called()
        blobs.get_blob_client.return_value.upload_blob.assert_not_called()

    def test_session_requires_account_and_tokens_for_both_audiences(self):
        for bad in ("account","consent","refresh-account","empty-token","invalid-claims","denied",None):
            blobs, app = Mock(), Mock()
            saved = dict(tenant=self.tenant,client=self.client,expires=time.time()+3600,oid=self.oid,cache="{}")
            blobs.get_blob_client.return_value.download_blob.return_value.readall.return_value=json.dumps(saved).encode()
            app.get_accounts.return_value = [{"local_account_id":self.oid if bad!="account" else "foreign", "realm":self.tenant}]
            graph = {"access_token":"graph"}
            if bad == "refresh-account":
                graph["id_token_claims"] = {"oid":str(uuid4()), "tid":self.tenant, "aud":self.client}
            if bad == "empty-token":
                graph["access_token"] = ""
            if bad == "invalid-claims":
                graph["id_token_claims"] = None
            if bad == "denied":
                graph["error"] = "invalid_client"
            app.acquire_token_silent.side_effect = [graph, None if bad=="consent" else {"access_token":"sharepoint"}]
            with self.subTest(bad=bad), patch("site_access.msal_app",return_value=app):
                if bad:
                    with self.assertRaises(AccessError):
                        DelegatedSite(blobs,self.account,self.policy,"source")
                else:
                    site = DelegatedSite(blobs,self.account,self.policy,"source")
                    self.assertEqual(set(site.tokens),{"https://graph.microsoft.com","https://src.sharepoint.com"})
                    blobs.get_blob_client.return_value.upload_blob.assert_not_called()

    def test_grant_setup_resumes_after_partial_success_and_reuses_correct_grants(self):
        clients = [Mock(side="source"),Mock(side="destination")]
        sites = [{"id":"source","webUrl":self.selection["source"]},
                 {"id":"destination","webUrl":self.selection["destination"]}]
        state = [{"granted":False},{"granted":False,"deny":True}]
        for index, (client, principal, role) in enumerate(zip(clients,[self.client,self.env["AZURE_CLIENT_ID"]],["read","fullcontrol"])):
            def read(url,i=index,p=principal,r=role):
                return [{"roles":[r],"grantedToIdentitiesV2":[{"application":{"id":p}}]}] if state[i]["granted"] else []
            def write(operation,url,body,i=index):
                if state[i].get("deny"):
                    raise AccessError("destination","site-grant","HTTP403")
                state[i]["granted"]=True
            client.collection.side_effect = read
            client.request.side_effect = write
        with self.assertRaises(AccessError):
            establish_grants(*clients,sites)
        self.assertTrue(state[0]["granted"])
        self.assertFalse(state[1]["granted"])
        state[1]["deny"] = False
        self.assertTrue(all(p["ready"] for p in establish_grants(*clients,sites)))
        self.assertTrue(all(p["ready"] for p in establish_grants(*clients,sites)))
        self.assertEqual(clients[0].request.call_count,1)
        clients[0].request.assert_called_once_with("site-grant",
            "https://graph.microsoft.com/v1.0/sites/source/permissions", {
                "roles":["read"], "grantedToIdentities":[{"application":{
                    "id":self.client, "displayName":"SPMove source reader"}}]})
        self.assertEqual(clients[1].request.call_args.args[2]["grantedToIdentities"][0]["application"],
                         {"id":self.env["AZURE_CLIENT_ID"],"displayName":"SPMove destination worker"})
        self.assertEqual(clients[1].request.call_count,2)

    def test_conflicting_or_unreadable_destination_grant_causes_no_source_grant_write(self):
        for denied in (False,True):
            source,destination = Mock(side="source"),Mock(side="destination")
            source.collection.return_value=[]
            destination.collection.return_value=[{"roles":["write"],"grantedToIdentitiesV2":[
                {"application":{"id":self.env["AZURE_CLIENT_ID"]}}]}]
            if denied:
                destination.collection.side_effect = AccessError("destination","grant-readback","HTTP403")
            with self.subTest(denied=denied),self.assertRaises(AccessError):
                establish_grants(source,destination,[{"id":"s","webUrl":self.selection["source"]},
                                                     {"id":"d","webUrl":self.selection["destination"]}])
            source.request.assert_not_called()
            destination.request.assert_not_called()

    def test_missing_grant_readback_is_an_error(self):
        source,destination=Mock(side="source"),Mock(side="destination")
        source.collection.return_value=[]
        destination.collection.return_value=[]
        with self.assertRaises(AccessError) as error:
            establish_grants(source,destination,[{"id":"s","webUrl":self.selection["source"]},
                                                 {"id":"d","webUrl":self.selection["destination"]}])
        self.assertEqual(error.exception.code,"GrantNotVisible")
        destination.request.assert_not_called()

    def test_setup_client_cannot_mutate_source_contents_or_follow_foreign_pages(self):
        site = DelegatedSite.__new__(DelegatedSite)
        site.side, site.config = "source", {"origin":"https://src.sharepoint.com"}
        with self.assertRaises(AccessError):
            site.request("file-write","https://graph.microsoft.com/v1.0/drives/d/items/i",{"name":"changed"})
        with self.assertRaises(AccessError):
            list(site.collection("https://foreign.test/next"))

    def test_children_are_get_only_and_redirects_never_forward_credentials(self):
        from urllib.error import HTTPError
        site = DelegatedSite.__new__(DelegatedSite)
        site.side, site.config = "source", {"origin":"https://src.sharepoint.com"}
        site.tokens = {"https://graph.microsoft.com":"private-token"}
        url = "https://graph.microsoft.com/v1.0/drives/src/items/parent/children"
        with self.assertRaises(AccessError):
            site.request("children", url, {"body":"forbidden"})
        for status in (302, 429, 503):
            with patch("site_access.urllib.request.build_opener") as opener:
                opener.return_value.open.side_effect = HTTPError(
                    url, status, "private-response", {"Retry-After":"48","Location":"https://other.invalid"}, None)
                with self.assertRaises(AccessError) as error, self.assertNoLogs(level="INFO"):
                    site.request("children", url)
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual(request.get_method(), "GET")
                self.assertIsNone(opener.call_args.args[0].redirect_request(request, None, 302, "", {}, "https://other.invalid"))
                self.assertNotIn("private-", str(error.exception))
                self.assertEqual(error.exception.retry_after, 48 if status!=302 else None)


if __name__ == "__main__":
    unittest.main()
