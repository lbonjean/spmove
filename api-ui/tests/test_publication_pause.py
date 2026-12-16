from http.client import IncompleteRead
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import Mock,patch
from urllib.error import HTTPError
from uuid import uuid4

from copy_pressure import LocalBackoff
from graph_refusal import BUSY_CODES,category
from pipeline_worker import SharedPressure,retry
import pipeline_store as store
from source_inventory import GRAPH
from document_import import DocumentImport,ImportFailure


class PublicationPauseTests(TestCase):
    def setUp(self):
        self.importer=DocumentImport(dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test"),Mock(),Mock())
        self.importer.http=Mock()
        self.importer.credential.get_token.return_value.token="local-placeholder"
        self.data=dict(step="verify",local=dict(package={"import":{"phase":"verified"}},
                      outcomes={"one":{"outcome":"created"},"two":{},"three":{"outcome":"conflicted"}}))

    def refuse(self,status=503,delay="125",operation="publish-new-file",etag="tag",method="PATCH",
               publishing=True,body=None,url=GRAPH+"/drives/d/items/i"):
        pressure=SharedPressure(self.importer)
        pressure.publishing=publishing
        self.importer.guard=Mock(pressure=pressure)
        raw=body if body is not None else json.dumps(
            {"error":{"code":"generalException","message":"private","innerError":{
                "code":"ServiceNotAvailable","innererror":{"code":"sensitive","requestId":"private"}}}}).encode()
        self.importer.http.open.side_effect=HTTPError(url,status,"private",{"Retry-After":delay},BytesIO(raw))
        with self.assertRaises(ImportFailure) as raised:
            self.importer.request(operation,url,method=method,etag=etag)
        self.assertEqual(raised.exception.code,"HTTP"+str(status))
        return raised.exception,pressure

    def test_move_reports_only_fixed_codes_counts_and_delays(self):
        error,pressure=self.refuse()
        with patch.object(store,"throttle",return_value=412) as throttle:
            retry(self.importer,self.data,error,pressure)
            throttle.assert_called_once_with(self.importer,125)
        self.assertEqual(self.data["publicationPause"],dict(
            status=503,reason="serviceNotAvailable",retryAfter=125,finished=1,progress=None,wait=125))
        self.assertEqual((self.data["step"],self.data["due"],self.data["attempts"]),("verify",412,1))
        self.assertNotIn("private",json.dumps(self.data))
        self.assertNotIn("sensitive",json.dumps(self.data))
        self.importer.http.open.assert_called_once()

    def test_verify_categories_do_not_expose_details_or_change_retry_policy(self):
        for error,category in ((ImportFailure("HTTP502"),"HTTP502"),(BrokenPipeError("private"),"BrokenPipeError"),
                               (ImportFailure("private"),"Other")):
            data=dict(self.data)
            with patch("pipeline_worker.time",return_value=100):
                retry(self.importer,data,error,SharedPressure(self.importer))
            self.assertEqual((data["step"],data["error"],data["verifyFault"],data["due"]),
                             ("verify","StageError",category,115))
            self.assertNotIn("private",json.dumps(data))

    def test_sibling_local_backoff_preserves_the_sample_and_progress(self):
        self.data.update(publicationPause={"finished":0},attempts=2)
        _,pressure=self.refuse(429,"12",body=b'{"error":{"code":"activityLimitReached"}}')
        with self.assertRaises(LocalBackoff) as sibling:
            pressure.check()
        with patch.object(store,"throttle",return_value=540) as throttle:
            retry(self.importer,self.data,sibling.exception,pressure)
            throttle.assert_called_once_with(self.importer,240)
        self.assertEqual(self.data["publicationPause"],dict(
            status=429,reason="activityLimitReached",retryAfter=12,finished=1,progress=1,wait=240))
        self.assertEqual(self.data["attempts"],3)

    def test_never_store_an_unrecognized_body_or_unbounded_delay(self):
        for delay,total in (("100000",100000),("private",60)):
            self.data.update(attempts=0,publicationPause={"finished":"private"})
            error,pressure=self.refuse(delay=delay,body=b'{"error":{"code":"private"}}')
            with patch.object(store,"throttle",return_value=900) as throttle:
                retry(self.importer,self.data,error,pressure)
                throttle.assert_called_once_with(self.importer,total)
            self.assertEqual(self.data["publicationPause"],dict(
                status=503,reason="unknown",retryAfter=None,finished=1,progress=None,
                wait=total if total<=86400 else None))
        broken=Mock()
        broken.read.side_effect=IncompleteRead(b"private")
        self.assertEqual(category(broken,BUSY_CODES),"unknown")
        broken.read.assert_called_once_with(8192)
        self.assertEqual(category(BytesIO(b"x"*9000),BUSY_CODES),"unknown")

    def test_only_capture_current_conditional_graph_publication(self):
        for change in (dict(operation="read-staged-file"),dict(method="GET"),dict(etag=None),
                       dict(status=403),dict(status=423),dict(publishing=False),
                       dict(url=self.importer.site+"/_api/web")):
            with self.subTest(change=change):
                _,pressure=self.refuse(**change)
                self.assertNotIn("move_refusal",vars(pressure))
