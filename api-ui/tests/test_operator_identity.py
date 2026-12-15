import base64
from contextlib import nullcontext
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import azure.functions as func
from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError

from function_app import operator_roles
from operator_identity import ADMINISTRATOR, OPERATOR, assign_roles, verified_operator


class PrivateBlob:
    data = None
    revision = 0

    def download_blob(self):
        if self.data is None:
            raise ResourceNotFoundError()
        return SimpleNamespace(readall=lambda: self.data, properties=SimpleNamespace(etag=str(self.revision)))

    def upload_blob(self, data, *, overwrite, etag=None, match_condition=None):
        if not overwrite and self.data is not None:
            raise ResourceExistsError()
        if overwrite and (etag != str(self.revision) or match_condition != MatchConditions.IfNotModified):
            raise ResourceModifiedError()
        self.data = data
        self.revision += 1


class OperatorIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tenant, self.owner, self.client = (str(uuid4()) for _ in range(3))
        self.policy = dict(instance="fixture", tenant=self.tenant, origin="https://app.example.test")
        environment = patch.dict(os.environ, SPMOVE_INSTANCE="fixture", DESTINATION_TENANT_ID=self.tenant,
                                 DESTINATION_DELEGATED_CLIENT_ID=self.client)
        environment.start()
        self.addCleanup(environment.stop)
        self.records = {}
        self.login = dict(identityProvider="aad", userId="site-1", userDetails="first@example.test")

    def get_blob_client(self, container, path):
        self.assertEqual(container, "jobs")
        return self.records.setdefault(path, PrivateBlob())

    def payload(self, *roles, **fields):
        claims = [dict(typ="tid", val=self.tenant), dict(typ="oid", val=self.owner)]
        claims += [dict(typ="roles", val=value) for value in roles]
        return dict(self.login, claims=claims) | fields

    def request(self, *roles, origin=None, **fields):
        principal = dict(self.login, userRoles=["anonymous", "authenticated", *roles]) | fields
        headers = {"X-MS-CLIENT-PRINCIPAL": base64.b64encode(json.dumps(principal).encode()).decode()}
        if origin is not None:
            headers["Origin"] = origin
        return SimpleNamespace(method="POST" if origin is not None else "GET", headers=headers)

    def test_exact_roles_and_effective_session_intersection(self):
        for raw, expected in ((["Operator"], [OPERATOR]), (["Administrator"], [OPERATOR, ADMINISTRATOR]),
                              (["Administrator", "Operator", "Other"], [OPERATOR, ADMINISTRATOR]),
                              (["Operator", "administrAtor"], [OPERATOR])):
            with self.subTest(raw=raw):
                self.assertEqual(assign_roles(self, self.payload(*raw)), expected)
                account = verified_operator(self, self.request(OPERATOR, ADMINISTRATOR), self.policy)
                self.assertEqual(account["roles"], expected)
                self.assertEqual(account["administrator"], ADMINISTRATOR in expected)
                self.assertFalse(verified_operator(self, self.request(OPERATOR), self.policy)["administrator"])
        self.assertEqual(len(self.records), 2)

    def test_mapped_claim_names_and_duplicate_same_identity(self):
        payload = self.payload()
        payload["claims"] += [
            dict(typ="http://schemas.microsoft.com/identity/claims/tenantid", val=self.tenant.upper()),
            dict(typ="http://schemas.microsoft.com/identity/claims/objectidentifier", val=self.owner),
            dict(typ="http://schemas.microsoft.com/ws/2008/06/identity/claims/role", val="Operator"),
            dict(typ="iss", val=f"https://login.microsoftonline.com/{self.tenant}/v2.0"),
            dict(typ="aud", val=self.client),
        ]
        self.assertEqual(assign_roles(self, payload), [OPERATOR])

    def test_swa_callback_and_api_use_the_exact_site_key_but_ownership_uses_only_tid_and_oid(self):
        mapped = "http://schemas.microsoft.com/ws/2008/06/identity/claims/role"
        for site_key in ("b3ad043007944b08831ea5684e930a1e", "99991aff-e740-4998-a4e0-84bb07694de0"):
            with self.subTest(site_key=site_key):
                login = dict(identityProvider="aad", userId=site_key, userDetails="operator@example.test")
                claims = [
                    dict(typ="http://schemas.microsoft.com/identity/claims/tenantid", val=self.tenant),
                    dict(typ="http://schemas.microsoft.com/identity/claims/objectidentifier", val=self.owner),
                    dict(typ="http://schemas.xmlsoap.org/ws/2005/05/identity/claims/nameidentifier", val=site_key),
                    dict(typ="aud", val=self.client.upper()),
                    dict(typ=mapped, val="Operator"), dict(typ=mapped, val="Administrator"),
                ]
                payload = dict(login, claims=claims, accessToken="private-fixture")
                with patch("job_worker.clients", return_value=nullcontext((self, None))):
                    response = operator_roles(func.HttpRequest("POST", "/api/roles", body=json.dumps(payload).encode()))
                app_roles = json.loads(response.get_body())["roles"]
                self.assertEqual(app_roles, [OPERATOR, ADMINISTRATOR])

                def request(key):
                    # The normal SWA API principal does not include raw claims.
                    principal = dict(login, userId=key, userRoles=["anonymous", "authenticated", *app_roles])
                    encoded = base64.b64encode(json.dumps(principal).encode()).decode()
                    return func.HttpRequest("POST", "/api/operator/children", body=b"{}", headers={
                        "x-ms-client-principal": encoded, "origin": self.policy["origin"]})

                account = verified_operator(self, request(site_key), self.policy)
                self.assertEqual((account["tenant"], account["id"]), (self.tenant, self.owner))
                self.assertTrue(account["administrator"])
                for wrong_key in (self.owner, site_key.upper(), str(uuid4())):
                    with self.assertRaises(PermissionError):
                        verified_operator(self, request(wrong_key), self.policy)

    def test_raw_role_array_and_repeated_values_grant_only_recognized_app_roles(self):
        self.assertEqual(assign_roles(self, self.payload(["Operator", "Elsewhere"])), [OPERATOR])
        self.assertEqual(assign_roles(self, self.payload(["Operator", "Administrator"])), [OPERATOR, ADMINISTRATOR])
        for invalid in ([], ["Operator", None], ["Administrator", {}], "Operator,Administrator",
                        '["Administrator"]', "migrationoperator"):
            with self.subTest(roles=invalid):
                assign_roles(self, self.payload("Administrator"))
                payload = self.payload(invalid, userRoles=["Operator", "Administrator"])
                payload["claims"].append(dict(typ="wids", val=["Administrator"]))
                self.assertEqual(assign_roles(self, payload), [])
                with self.assertRaises(PermissionError):
                    verified_operator(self, self.request(OPERATOR, ADMINISTRATOR), self.policy)

    def test_opaque_website_id_and_email_never_replace_a_missing_or_malformed_object_id(self):
        for oid in (None, self.owner.replace("-", ""), "{" + self.owner + "}", "0" * 36, [self.owner]):
            with self.subTest(oid=oid):
                payload = self.payload("Administrator", userId=self.owner)
                payload["claims"][1]["val"] = oid
                self.assertEqual(assign_roles(self, payload), [])
        self.assertFalse(self.records)

    def test_assignment_removal_invalidates_an_issued_session(self):
        session = self.request(OPERATOR, ADMINISTRATOR)
        for raw in ([], ["migrationoperator"], ["Global Administrator"], [ADMINISTRATOR], ["operator"]):
            with self.subTest(raw=raw):
                assign_roles(self, self.payload("Administrator"))
                self.assertEqual(assign_roles(self, self.payload(*raw)), [])
                with self.assertRaises(PermissionError):
                    verified_operator(self, session, self.policy)

    def test_foreign_ambiguous_or_malformed_claims_never_bind(self):
        for payload in (None, {}, self.payload("Operator", identityProvider="github"),
                        self.payload("Operator", userId=""), self.payload("Operator", userDetails=""),
                        self.payload(claims=None), self.payload(claims=[{}]),
                        self.payload(claims=[dict(typ="roles", val="Administrator")]),
                        self.payload(claims=[dict(typ="tid", val=str(uuid4())), dict(typ="oid", val=self.owner),
                                              dict(typ="roles", val="Administrator")])):
            self.assertEqual(assign_roles(self, payload), [])
        for key in ("oid", "tid", "iss", "aud"):
            payload = self.payload("Administrator")
            payload["claims"].append(dict(typ=key, val=str(uuid4())))
            self.assertEqual(assign_roles(self, payload), [])
        self.assertFalse(self.records)

    def test_website_identifier_cannot_be_rebound(self):
        assign_roles(self, self.payload("Operator"))
        original = self.owner
        self.owner = str(uuid4())
        self.assertEqual(assign_roles(self, self.payload("Administrator")), [])
        account = verified_operator(self, self.request(OPERATOR, ADMINISTRATOR), self.policy)
        self.assertEqual(account["id"], original)
        self.assertFalse(account["administrator"])

    def test_ownership_survives_new_username_and_website_id_but_never_follows_reused_email(self):
        assign_roles(self, self.payload("Administrator"))
        before = self.request(OPERATOR, ADMINISTRATOR)
        jobs = {(self.tenant, self.owner): ["historical"]}
        self.login.update(userId="site-2", userDetails="new@example.test")
        self.assertEqual(assign_roles(self, self.payload("Operator")), [OPERATOR])
        with self.assertRaises(PermissionError):
            verified_operator(self, before, self.policy)
        returning = verified_operator(self, self.request(OPERATOR), self.policy)
        self.assertEqual(jobs[(returning["tenant"], returning["id"])], ["historical"])
        self.login.update(userId="site-3", userDetails="first@example.test")
        self.owner = str(uuid4())
        assign_roles(self, self.payload("Operator"))
        different = verified_operator(self, self.request(OPERATOR), self.policy)
        self.assertNotIn((different["tenant"], different["id"]), jobs)

    def test_rejects_malformed_principals_forged_ids_and_wrong_installations(self):
        assign_roles(self, self.payload("Operator"))
        for req in (self.request("migrationoperator"), self.request(ADMINISTRATOR),
                    self.request(OPERATOR, identityProvider="custom"), self.request(OPERATOR, userId="other"),
                    self.request(OPERATOR, userDetails="other@example.test"), self.request(userRoles="authenticated"),
                    self.request(userRoles=[OPERATOR]), self.request(OPERATOR, origin="https://elsewhere.test"),
                    SimpleNamespace(headers={}), SimpleNamespace(headers={"X-MS-CLIENT-PRINCIPAL": "!bad!"})):
            with self.assertRaises(PermissionError):
                verified_operator(self, req, self.policy)
        for changed in (dict(instance="different"), dict(tenant=str(uuid4()))):
            with self.assertRaises(PermissionError):
                verified_operator(self, self.request(OPERATOR), self.policy | changed)
        req = self.request(OPERATOR, origin=self.policy["origin"])
        self.assertEqual(verified_operator(self, req, self.policy)["id"], self.owner)
        req.headers.pop("Origin")
        with self.assertRaises(PermissionError):
            verified_operator(self, req, self.policy)

    def test_concurrent_assignment_change_fails_closed(self):
        assign_roles(self, self.payload("Operator"))
        with patch.object(PrivateBlob, "upload_blob", side_effect=ResourceModifiedError()):
            self.assertEqual(assign_roles(self, self.payload("Administrator")), [])
        self.assertFalse(verified_operator(self, self.request(OPERATOR, ADMINISTRATOR), self.policy)["administrator"])

    def test_platform_callback_returns_only_roles_and_discards_extra_claims_and_tokens(self):
        payload = self.payload("Operator", accessToken="private-fixture")
        payload["claims"].append(dict(typ="unrelated", val="private-fixture"))
        body = json.dumps(payload).encode()
        with patch("job_worker.clients", return_value=nullcontext((self, None))), self.assertNoLogs():
            response = operator_roles(func.HttpRequest("POST", "/api/roles", body=body))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(response.get_body()), {"roles": [OPERATOR]})
        for record in self.records.values():
            self.assertNotIn(b"private-fixture", record.data)

    def test_browser_or_invalid_callback_does_not_bind_or_log_data(self):
        for headers in ({"Origin": self.policy["origin"]}, {"X-MS-CLIENT-PRINCIPAL": "private-fixture"}):
            response = operator_roles(func.HttpRequest("POST", "/api/roles", headers=headers,
                                                       body=json.dumps(self.payload("Administrator")).encode()))
            self.assertEqual(json.loads(response.get_body()), {"roles": []})
        with self.assertLogs() as captured:
            response = operator_roles(func.HttpRequest("POST", "/api/roles", body=b"private-fixture"))
        self.assertEqual(json.loads(response.get_body()), {"roles": []})
        self.assertNotIn("private-fixture", str(captured.output))
        self.assertFalse(self.records)
