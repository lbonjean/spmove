from hashlib import sha256
from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from notebook_check import digest_match, sample


class NotebookReads(TestCase):
    def test_exact_hash_length_and_bounded_reads(self):
        reader = Mock()
        expected = dict(bytes=3,sha256=sha256(b"abc").hexdigest())
        for data,status in ((b"abc","match"),(b"ABC","diff"),(b"ab","short"),(b"abcd","long")):
            reader.open.return_value = BytesIO(data)
            self.assertEqual(digest_match(reader,"url",expected),status)
        reader.reset_mock()
        self.assertEqual(digest_match(reader,"url",dict(bytes=8_000_001)),"large")
        reader.open.assert_not_called()

    def test_one_small_sample_per_failure_and_no_path_in_summary(self):
        job = Mock()
        docs = [dict(id=str(n),path="private.one",versions=[dict(bytes=n)]) for n in (5,4,3,2,1)]
        results = {r["id"]:{"outcome":"failed","reason":"UnstableStagingRead","import":{"phase":"failed"}} for r in docs}
        results["1"]["outcome"]="created"
        results["2"]["previous"]={"id":"old"}
        results["4"]["reason"]="HTTP409"
        page = dict(documents=docs,outcomes=results)
        with patch("notebook_check.component_reads",return_value="match-long-diff") as probe:
            self.assertEqual(sample(job,page),"HTTP409=match-long-diff,UnstableStagingRead=match-long-diff")
            self.assertEqual([c.args[2]["id"] for c in probe.call_args_list],["4","3"])
            probe.side_effect=HTTPError("url",429,"wait",{},None)
            with self.assertRaises(HTTPError):
                sample(job,page)
        job.request.assert_not_called()
        job.checkpoint.assert_not_called()

    def test_only_read_the_original_child_and_bound_target(self):
        from uuid import uuid4,uuid5,UUID
        from notebook_check import component_reads
        job = Mock(job=str(uuid4()))
        job.state=dict(sourcedrive="a",destdrive="b",sourcesite="src",destsite="dst",
                       site="https://target.sharepoint.com/sites/test")
        row=dict(workid="0/key",id="key",etag="original",path="folder/section.one")
        uid=str(uuid5(UUID(job.job),row["workid"]))
        state=dict(job.state,job=uid,parent=job.job,sourceitem="key",sourceetag="original",versionmode="current")
        intent=dict(name="section.one",driveId="b",folderId="folder")
        inv=dict(itemId="key",driveId="a",revisions=[dict(bytes=3,sha256=sha256(b"abc").hexdigest())])
        target=Mock()
        target.metadata.return_value=dict(id="file",eTag="fresh",
            sharepointIds=dict(listItemUniqueId=str(uuid5(UUID(uid),intent["name"]))))
        target.collection.return_value=[dict(id="1.0")]
        target.open.side_effect=[BytesIO(b"XYZ"),BytesIO(b"abc")]
        source=job.source.return_value
        source.metadata.return_value=dict(eTag="original")
        source.open.return_value=BytesIO(b"abc")
        with patch("trial_import.Trial.saved",side_effect=[intent,inv]):
            self.assertEqual(component_reads(job,target,row,state),"match-diff-match")
        self.assertEqual(component_reads(job,target,row,dict(state,job=str(uuid4()))),"identity")
        self.assertEqual(target.open.call_count,2)
        self.assertTrue(target.open.call_args.args[0].endswith("/items/file/versions/1.0/content"))
        job.request.assert_not_called()

    def test_sharepoint_read_is_bounded_and_authorization_does_not_follow_redirects(self):
        from notebook_check import rest_match
        from uuid import uuid4
        uid=str(uuid4())
        job=Mock(site="https://target.sharepoint.com/sites/test",origin="https://target.sharepoint.com")
        job.credential.get_token.return_value.token="test"
        body=BytesIO(b"abc")
        body.status=200
        body.headers={}
        job.http.open.return_value=body
        expected=dict(bytes=3,sha256=sha256(b"abc").hexdigest())
        self.assertEqual(rest_match(job,uid,expected),"match")
        req=job.http.open.call_args.args[0]
        self.assertEqual(req.full_url,job.site+"/_api/web/GetFileById('"+uid+"')/$value")
        self.assertEqual(req.get_method(),"GET")
        self.assertNotIn("Authorization",req.headers)
        self.assertIn("Authorization",req.unredirected_hdrs)
        job.credential.get_token.assert_called_once_with(job.origin+"/.default")
        with self.assertRaises(ValueError):
            rest_match(job,"../outside",expected)
        self.assertEqual(rest_match(job,uid,dict(bytes=8_000_001)),"large")
        self.assertEqual(job.http.open.call_count,1)
        job.http.open.side_effect=HTTPError("url",429,"wait",{"Retry-After":"120"},None)
        with self.assertRaises(HTTPError):
            rest_match(job,uid,expected)
        job.guard.pressure.observe.assert_called_with(429,{"Retry-After":"120"})

    def test_section_probe_separates_header_and_body_without_returning_bytes(self):
        from notebook_check import compare_section
        from uuid import UUID
        raw=UUID("7b5c52e4-d88c-4da7-aeb1-5378d02996d3").bytes_le+bytes(1200)
        def evidence(data):
            return dict(bytes=len(data),sha256=sha256(data).hexdigest())
        for positions,flags in [([16],"file"),([140,144],"ancestor,name-crc"),([212,248],"deny-version,version"),
                                ([303,1000,1024],"body,other-header"),([1100],"body")]:
            other=bytearray(raw)
            for pos in positions:
                other[pos]=42
            source,target=Mock(),Mock()
            source.open.return_value=BytesIO(raw)
            target.open.return_value=BytesIO(other)
            self.assertEqual(compare_section(source,"a",target,"b",evidence(raw),evidence(other)),flags)
        source.open.return_value=BytesIO(b"short")
        self.assertEqual(compare_section(source,"a",target,"b",evidence(raw),evidence(other)),"unstable")
        self.assertEqual(compare_section(source,"a",target,"b",dict(bytes=1024**2+1),{}),"outside-budget")

    @patch("notebook_check.component_reads",return_value="body")
    def test_only_a_stopped_unpublished_section_is_probed_once(self,read):
        from notebook_check import inspect_stopped_section
        job=Mock(state=dict(sync="current"))
        row=dict(id="file",path="folder/a.one",versions=[dict(bytes=32000)])
        state=dict(phase="mismatch",sampled=True,fields="sha256")
        outcome={"outcome":"failed","import":state}
        progress=dict(batch=dict(documents=[row]),sync={},outcomes=dict(file=outcome))
        inspect_stopped_section(job,progress)
        progress["sync"]["sampledstopped"]="yes"
        with patch.dict(outcome,publishing=True):
            inspect_stopped_section(job,progress)
        read.assert_not_called()
        inspect_stopped_section(job,progress)
        inspect_stopped_section(job,progress)
        read.assert_called_once()
        job.checkpoint.assert_called_once()
        self.assertEqual(progress["sync"],dict(sampledstopped="yes",sectioncheck="body"))
        self.assertEqual(outcome["outcome"],"failed")
