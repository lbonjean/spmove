import base64
import json
import os
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from operator_api import operator, selected
from job_worker import cleanup_due
from datetime import datetime, timezone, timedelta


class BoundaryTests(unittest.TestCase):
    def test_operator_bound_to_enrolled_identity_and_origin(self):
        acl = {"operators":{"app-user":{"tenant":"tenant","upn":"luc@example.com","id":"oid"}},"origin":"https://operator.test"}
        claims={"userId":"app-user","identityProvider":"aad","userDetails":"luc@example.com","userRoles":["authenticated","migrationoperator"]}
        with patch.dict(os.environ,DESTINATION_TENANT_ID="tenant"):
            def request(p,origin):
                headers={"X-MS-CLIENT-PRINCIPAL":base64.b64encode(json.dumps(p).encode()).decode(),"Origin":origin}
                return SimpleNamespace(method="POST",headers=headers)
            self.assertEqual(operator(request(claims,acl["origin"]),acl)["id"],"oid")
            for p,origin in [(dict(claims,userId="other"),acl["origin"]),(claims,"https://other.example")]:
                with self.assertRaises(PermissionError):
                    operator(request(p,origin),acl)

    def test_foreign_sites_and_libraries_rejected(self):
        site="https://test.sharepoint.com/sites/trial"
        libs=[{"id":"a","webUrl":site+"/Docs"}]
        for url,drive in [("https://other.example/sites/trial","a"),(site,"foreign"),(site+"/Docs/","b")]:
            with self.assertRaises(ValueError):
                selected(libs,site,url,drive)
        self.assertEqual(selected(libs,site,site+"/Docs","a"),libs)

    def test_retention_uses_terminal_timestamp(self):
        now=datetime.now(timezone.utc)
        self.assertTrue(cleanup_due({"phase":"verified"},now))
        self.assertFalse(cleanup_due({"phase":"dispatching"},now))
        self.assertFalse(cleanup_due({"phase":"failed","ended":now.isoformat()},now))
        self.assertTrue(cleanup_due({"phase":"failed","ended":(now-timedelta(days=7)).isoformat()},now))

class SubmissionTests(unittest.TestCase):
    def run_request(self, payload, permission=True, login="i:0#.f|membership|luc@example.com"):
        from contextlib import contextmanager
        from unittest.mock import Mock, patch
        from operator_api import operator_route
        import azure.functions as func
        import uuid
        web="https://target.sharepoint.com/sites/trial"
        source="https://src.sharepoint.com/sites/trial"
        upn="luc@example.com"
        principal={"userId":"sub","identityProvider":"aad","userDetails":upn,"userRoles":["authenticated"]}
        policy={"source":source,"destination":web,"origin":"https://operator.test",
                "operators":{"sub":{"upn":upn,"id":str(uuid.uuid4()),"tenant":"tenant"}}}
        blobs=Mock()
        blobs.get_container_client.return_value.get_container_properties.return_value.metadata={"policy":json.dumps(policy)}
        @contextmanager
        def clients():
            yield blobs, Mock()
        req=func.HttpRequest("POST","https://operator.test/api/operator/submit",headers={
            "X-MS-CLIENT-PRINCIPAL":base64.b64encode(json.dumps(principal).encode()).decode(),
            "Origin":policy["origin"]},route_params={"action":"submit"},body=json.dumps(dict(
                source=source,destination=web,sourcedrive="src",destdrive="dst",file="test.md",**payload)).encode())
        def api(op,url,body=None):
            return {"destination-site":{"id":"dest"},"destination-list":{"id":str(uuid.uuid4())},
                    "destination-versioning":{"EffectiveBasePermissions":{"Low":(1<<30) if permission else 0},
                                             "EnableVersioning":True,"EnableMinorVersions":True,"MajorVersionLimit":100},
                    "resolve-submitter":{"LoginName":login}}[op]
        with patch.dict(os.environ,DESTINATION_TENANT_ID="tenant",SOURCE_SITE_ID="src",SOURCE_TENANT_ID="src",
                        SOURCE_CLIENT_ID="id",SOURCE_CLIENT_SECRET="fixture"), patch("operator_api.clients",clients),patch(
                    "operator_api.Trial") as trial,patch("operator_api.SourceGraph") as graph,patch(
                    "operator_api.libraries",side_effect=[[{"id":"src","webUrl":source+"/Docs"}],[{"id":"dst","webUrl":web+"/Docs"}]]):
            trial.return_value.request.side_effect=api
            trial.return_value.origin="https://target.sharepoint.com"
            trial.return_value.web_path="/sites/trial"
            trial.return_value.site=web
            graph.return_value.metadata.return_value={"id":"file","name":"test.md","file":{}}
            graph.return_value.collection.return_value=[{"id":"1.0"}]
            result=operator_route.build().get_user_function()(req)
        return result.status_code,blobs.create_container.call_count

    def test_submitter_cannot_be_forged(self):
        self.assertEqual(self.run_request({"submitter":"other"}),(400,0))

    def test_missing_grant_or_unresolved_submitter_starts_no_job(self):
        self.assertEqual(self.run_request({},False),(403,0))
        self.assertEqual(self.run_request({},login="wrong"),(403,0))

    def test_accepted_submission_creates_durable_job(self):
        self.assertEqual(self.run_request({}),(202,1))
