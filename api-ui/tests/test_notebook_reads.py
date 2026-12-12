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
