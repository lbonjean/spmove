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
    def test_jobs_return_issue_categories_only_for_the_submitter_without_reading_logs(self):
        from contextlib import nullcontext
        from unittest.mock import Mock
        from operator_api import operator_route
        blobs=Mock()
        policy=dict(source={},destination={})
        blobs.get_container_client.return_value.get_container_properties.return_value.metadata={"policy":json.dumps(policy)}
        def row(owner,reason):
            return SimpleNamespace(last_modified=datetime.now(timezone.utc),metadata=dict(
                submitter=owner,job=owner,phase="completed",kind="library",sync="current",failed="2",
                diagnostics=json.dumps(dict(issue=reason,detail="private path",packageissue=["download","HTTP404",2]))))
        blobs.list_containers.return_value=[row("mine","RevisionChanged,private path"),row("foreign","HTTP403")]
        req=SimpleNamespace(method="GET",route_params={"action":"jobs"})
        with patch("operator_api.clients",return_value=nullcontext((blobs,Mock()))), \
                patch("operator_api.operator",return_value={"id":"mine"}):
            response=operator_route.build().get_user_function()(req)
        self.assertEqual(response.status_code,200)
        items=json.loads(response.get_body())["jobs"]
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["reportedcauses"],["RevisionChanged"])
        self.assertEqual(items[0]["packageissue"]["reason"],"HTTP404")
        for text in ("HTTP403","private","diagnostics","foreign"):
            self.assertNotIn(text,json.dumps(items))
        blobs.get_blob_client.assert_not_called()
        blobs.get_container_client.assert_called_once_with("spmove-ui")

    def test_only_aggregate_counts_for_current_sample_reach_the_owner(self):
        from operator_api import transfer_snapshot
        data=dict(packagefiles=[12,87,9,10,6,4,2,1],packagebytes=[110,220,16,8,7,6,60,30],
                  selection=dict(folderhold=True,detail="private"),pipelinecheck="private")
        sample=dict(phase="preparing",downloadsample="123",diagnostics=json.dumps(data),
                    pipelinestages="download,download,ready,prepared,import,status,readback,verify")
        result=transfer_snapshot(sample)
        self.assertTrue(result["folderhold"])
        stages=result["stages"]
        self.assertEqual(stages["download"],dict(packages=2,files=99,bytes=330))
        self.assertEqual(stages["package"],dict(packages=1,files=9,bytes=16))
        self.assertEqual(stages["verify"],dict(packages=2,files=3,bytes=90))
        self.assertNotIn("private",json.dumps(result))
        self.assertFalse(transfer_snapshot(dict(sample,pipelinestages="download,"*7+"verify"))["folderhold"])

    def test_missing_stale_or_malformed_stage_totals_are_not_exposed(self):
        from operator_api import transfer_snapshot
        data=dict(packagefiles=[1],packagebytes=[0])
        sample=dict(phase="preparing",downloadsample="123",pipelinestages="import",diagnostics=json.dumps(data))
        for change in (dict(phase="completed"),dict(downloadsample=""),dict(pipelinestages="private"),
                       dict(diagnostics="not-json"),dict(diagnostics="[]"),dict(pipelinestages="import,import")):
            self.assertIsNone(transfer_snapshot(dict(sample,**change)))
        for change in (dict(packagebytes=[]),dict(packagefiles=[True]),dict(packagefiles=[250]),
                       dict(packagefiles=["private"]),dict(packagebytes=[-1]),dict(packagebytes=[2**53]),
                       dict(packagebytes=[True]),dict(packagefiles=[0])):
            self.assertIsNone(transfer_snapshot(dict(sample,diagnostics=json.dumps(dict(data,**change)))))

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


class CallbackBoundaryTests(unittest.TestCase):
    def callback(self, payload=None, origin="https://operator.test", principal=True, raw=None, failure=None):
        from contextlib import contextmanager
        from unittest.mock import Mock
        from operator_api import session_callback
        import azure.functions as func
        policy = {"origin":"https://operator.test", "operators":{
            "sub":{"id":"operator-id", "upn":"user@example.test", "tenant":"tenant"}}}
        blobs = Mock()
        blobs.get_container_client.return_value.get_container_properties.return_value.metadata = {"policy":json.dumps(policy)}
        @contextmanager
        def clients():
            yield blobs, Mock()
        headers = {"Content-Type":"application/json", "Origin":origin}
        if principal:
            headers["X-MS-CLIENT-PRINCIPAL"] = base64.b64encode(json.dumps({
                "identityProvider":"aad", "userId":"sub", "userDetails":"user@example.test",
                "userRoles":["authenticated", "migrationoperator"]}).encode()).decode()
        request = func.HttpRequest("POST", "https://operator.test/api/operator/session/source/callback",
            headers=headers, route_params={"side":"source"}, params={"code":"ignored-query-code"},
            body=raw if raw is not None else json.dumps(payload).encode())
        with patch.dict(os.environ, DESTINATION_TENANT_ID="tenant"), patch("operator_api.clients",clients), patch(
                "operator_api.finish_sign_in", side_effect=failure, return_value={
                    "source":"https://src.sharepoint.com/sites/new", "destination":"https://dst.sharepoint.com/sites/new"}) as finish:
            response = session_callback.build().get_user_function()(request)
        return response, finish

    def test_callback_returns_only_restored_urls_and_uses_body_not_query(self):
        payload = {"state":"00000000-0000-4000-8000-000000000001", "code":"private-code-fixture"}
        response, finish = self.callback(payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(finish.call_args.args[-1], payload)
        self.assertEqual(set(json.loads(response.get_body())), {"redirect"})
        self.assertNotIn(b"private-code-fixture", response.get_body())

    def test_callback_requires_enrolled_swa_identity_and_same_origin_before_redemption(self):
        payload = {"state":"00000000-0000-4000-8000-000000000001", "code":"private-code-fixture"}
        for options in ({"principal":False}, {"origin":"https://foreign.test"}, {"origin":""}):
            with self.subTest(options=options):
                response, finish = self.callback(payload, **options)
                self.assertEqual(response.status_code, 403)
                finish.assert_not_called()

    def test_callback_rejects_tokens_identity_overrides_malformed_or_oversized_input(self):
        valid = {"state":"00000000-0000-4000-8000-000000000001", "code":"private-code-fixture"}
        for payload in (None, [], {}, dict(valid,access_token="token-fixture"),
                        dict(valid,owner="someone-else"), dict(valid,error="access_denied"),
                        dict(valid,code=7), dict(valid,state="invalid")):
            with self.subTest(payload=payload):
                response, finish = self.callback(payload)
                self.assertEqual(response.status_code, 403)
                finish.assert_not_called()
        for raw in (b"malformed", b"x" * 20001):
            response, finish = self.callback(raw=raw)
            self.assertEqual(response.status_code, 403)
            finish.assert_not_called()

    def test_callback_never_echoes_provider_error_or_replay_details(self):
        from site_access import AccessError
        from azure.core.exceptions import ResourceModifiedError
        for failure in (AccessError("source","sign-in","private-provider-fixture"),
                        ResourceModifiedError("private-provider-fixture")):
            response, _ = self.callback({"state":"00000000-0000-4000-8000-000000000001",
                                        "error":"private-provider-fixture"}, failure=failure)
            self.assertEqual(response.status_code, 403)
            self.assertNotIn(b"private-provider-fixture", response.get_body())

class SubmissionTests(unittest.TestCase):
    def run_request(self, payload, permission=True, login="i:0#.f|membership|luc@example.com", access_failure=None,
                    runtime_source_error=None, capture=None):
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
                        SOURCE_CLIENT_ID="id",SOURCE_CLIENT_SECRET="fixture",AZURE_CLIENT_ID="worker"), patch("operator_api.clients",clients),patch(
                    "operator_api.Trial") as trial,patch("operator_api.SourceGraph",side_effect=runtime_source_error) as graph,patch(
                    "operator_api.verified_sites",side_effect=access_failure,return_value=(Mock(),Mock(),[
                        {"id":"new-source-site","webUrl":source},{"id":"dest","webUrl":web}])),patch(
                    "operator_api.grant_plans",return_value=[{"ready":True},{"ready":True}]),patch(
                    "operator_api.libraries",side_effect=[
                        [{"id":"src","webUrl":source+"/Docs"}],[{"id":"dst","webUrl":web+"/Docs"}],
                        [{"id":"src","webUrl":source+"/Docs"}],[{"id":"dst","webUrl":web+"/Docs"}]]):
            trial.return_value.request.side_effect=api
            trial.return_value.origin="https://target.sharepoint.com"
            trial.return_value.web_path="/sites/trial"
            trial.return_value.site=web
            graph.return_value.metadata.return_value={"id":"file","name":"test.md","file":{}}
            graph.return_value.collection.return_value=[{"id":"1.0"}]
            result=operator_route.build().get_user_function()(req)
            if capture is not None and blobs.create_container.called:
                capture.append(blobs.create_container.call_args.kwargs["metadata"])
        return result.status_code,blobs.create_container.call_count

    def test_submitter_cannot_be_forged(self):
        self.assertEqual(self.run_request({"submitter":"other"}),(400,0))

    def test_missing_grant_or_unresolved_submitter_starts_no_job(self):
        self.assertEqual(self.run_request({},False),(403,0))
        self.assertEqual(self.run_request({},login="wrong"),(403,0))

    def test_accepted_submission_creates_durable_job(self):
        created=[]
        self.assertEqual(self.run_request({},capture=created),(202,1))
        self.assertEqual(created[0]["sourcesite"],"new-source-site")
        self.assertEqual(created[0]["destsite"],"dest")
        self.assertEqual(created[0]["sourcetenant"],"src")
        self.assertEqual(created[0]["destclient"],"worker")

    def test_existing_grants_do_not_bypass_runtime_source_access_check(self):
        from urllib.error import HTTPError
        self.assertEqual(self.run_request({},runtime_source_error=HTTPError(
            "https://graph.microsoft.com",403,"accessDenied",{},None)),(403,0))

    def test_owner_failure_blocks_submission_before_any_job_or_user_write(self):
        from site_access import AccessError
        for side in ("source","destination"):
            self.assertEqual(self.run_request({},access_failure=AccessError(side,"owner-check","SiteOwnerRequired")),(403,0))


class LookupAccessTests(unittest.TestCase):
    def test_library_and_grant_routes_check_both_owners_before_any_library_or_grant_call(self):
        from contextlib import contextmanager
        from unittest.mock import Mock
        from operator_api import operator_route
        from site_access import AccessError
        import azure.functions as func
        import uuid
        source,destination = "https://src.sharepoint.com/sites/new", "https://dst.sharepoint.com/sites/new"
        policy = {"source":source,"destination":destination,"origin":"https://operator.test",
                  "operators":{"sub":{"upn":"user@example.test","id":str(uuid.uuid4()),"tenant":"tenant"}}}
        principal={"userId":"sub","identityProvider":"aad","userDetails":"user@example.test","userRoles":["authenticated"]}
        for action in ("libraries","grants"):
            for failed_side in (0,1):
                blobs=Mock()
                blobs.get_container_client.return_value.get_container_properties.return_value.metadata={"policy":json.dumps(policy)}
                @contextmanager
                def clients():
                    yield blobs,Mock()
                delegated=[Mock(),Mock()]
                delegated[0].resolve.return_value={"id":"src","webUrl":source}
                delegated[1].resolve.return_value={"id":"dst","webUrl":destination}
                delegated[failed_side].require_owner.side_effect=AccessError(
                    "source" if failed_side==0 else "destination","owner-check","SiteOwnerRequired")
                req=func.HttpRequest("POST","https://operator.test/api/operator/"+action,
                    headers={"X-MS-CLIENT-PRINCIPAL":base64.b64encode(json.dumps(principal).encode()).decode(),
                             "Origin":policy["origin"]},route_params={"action":action},
                    body=json.dumps({"source":source,"destination":destination}).encode())
                with self.subTest(action=action,side=failed_side),patch.dict(os.environ,DESTINATION_TENANT_ID="tenant"),patch(
                        "operator_api.clients",clients),patch("site_access.DelegatedSite",side_effect=delegated),patch(
                        "operator_api.libraries") as libs,patch("operator_api.establish_grants") as grants:
                    result=operator_route.build().get_user_function()(req)
                self.assertEqual(result.status_code,403)
                self.assertEqual(json.loads(result.get_body())["operation"],"owner-check")
                self.assertEqual(json.loads(result.get_body())["signInSide"], ("source", "destination")[failed_side])
                libs.assert_not_called()
                grants.assert_not_called()
                blobs.create_container.assert_not_called()
