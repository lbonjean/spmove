from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from checkpoint import stage_revision
from library_job import LibraryJob
from library_package import initialize
from publication_rate import rates, record
from source_inventory import read_revisions
from transfer_limits import validate
from trial_import import Trial, TrialError


class TrustTests(TestCase):
    def setUp(self):
        self.state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",destdrive="dst",
                        sync="current",versionmode="current",trustImport=True)
        self.child=Trial(self.state,Mock(),Mock())
        self.version=dict(id="1.0",size=5,lastModifiedBy={"user":{"id":"dest"}},lastModifiedDateTime="2026-01-01T00:00:00Z")
        self.item=dict(id="id",eTag="etag",size=5,file={},sharepointIds=dict(listItemUniqueId=str(uuid4())))
        self.rows=[dict(label="3.0",bytes=5,utc="2026-01-01T00:00:00+00:00",trustImport=True)]
        self.child.saved=Mock(side_effect={"inventory.json":dict(revisions=self.rows),
            "resolutions.json":{"3.0":dict(destinationAuthorId="dest")},
            "intent.json":dict(target=dict(fileId=self.item["sharepointIds"]["listItemUniqueId"]),
                               folderId="folder",name="doc",driveId="dst")}.__getitem__)

    def test_owner_choice_pinned_at_admission(self):
        for bad in (dict(trustImport=1),dict(sampling=True,trustImport=True)):
            with self.assertRaises(ValueError):
                validate(dict(download=1,upload=3,**bad))
        job=LibraryJob(dict(self.state,trustImport=False),Mock(),Mock())
        job.transfer_limits=validate(dict(download=1,upload=3,trustImport=True))
        progress=dict(outcomes={})
        initialize(job,progress,[dict(id="one",etag="tag",path="file")])
        job.transfer_limits.clear()
        self.assertIs(progress["outcomes"]["one"]["import"]["trustImport"],True)

    def test_expanded_final_path_probe_is_bounded_and_only_records_counts(self):
        from threading import Lock
        from concurrent.futures import ThreadPoolExecutor
        from import_metadata import compare_expansion
        job=LibraryJob(self.state,Mock(),Mock())
        self.child.request=Mock(return_value=dict(value=[self.version]))
        self.assertTrue(job.revalidate(self.child,self.item))
        expanded=dict(self.item,versions=[self.version],**{"@microsoft.graph.downloadUrl":"private"})
        def response(_,url):
            return expanded if "$expand=versions" in url else self.item
        job.request=Mock(side_effect=response)
        wanted=self.item["sharepointIds"]["listItemUniqueId"]
        stats=(Lock(),{})
        def check(_):
            return compare_expansion(job,"path",self.child,self.item,wanted,stats)
        with ThreadPoolExecutor(4) as pool:
            results=list(pool.map(check,range(40)))
        self.assertTrue(all(item==self.item for item in results))
        self.assertEqual(stats[1],dict(requests=3,match=3))
        self.assertEqual(job.request.call_count,40)
        self.assertEqual(sum("$expand=versions" in call.args[1] for call in job.request.call_args_list),3)

    def test_expansion_cannot_replace_the_final_identity_check_or_ignore_a_limit(self):
        from threading import Lock
        from import_metadata import compare_expansion, expanded_revision
        job=LibraryJob(self.state,Mock(),Mock())
        wanted=self.item["sharepointIds"]["listItemUniqueId"]
        for data in ({},{"versions":[]},{"versions":[self.version,self.version]},
                     {"versions":[self.version],"versions@odata.nextLink":"private"},
                     {"versions":[dict(self.version,lastModifiedBy={})]},
                     {"versions":[dict(self.version,id="2.0")]},{"versions":[dict(self.version,size=4)]}):
            self.assertIsNone(expanded_revision(dict(self.item,**data))[1])
        for value in (None,dict(self.item,eTag="different"),dict(self.item,id="other"),TrialError("HTTP400")):
            job.optional_item=Mock(side_effect=[value,self.item])
            self.assertIs(compare_expansion(job,"p",self.child,self.item,wanted,(Lock(),{})),self.item)
            self.assertEqual(job.optional_item.call_count,2)
        job.optional_item=Mock(side_effect=TrialError("HTTP429"))
        with self.assertRaisesRegex(TrialError,"HTTP429"):
            compare_expansion(job,"p",self.child,self.item,wanted,(Lock(),{}))
        self.assertEqual(job.optional_item.call_count,1)

    def test_source_transfer_has_no_content_hash(self):
        graph=Mock()
        graph.collection.return_value=[self.version]
        graph.open.return_value=BytesIO(b"hello")
        buffer=dict(payloads={},remaining=10)
        with patch("source_inventory.hashlib.sha256",side_effect=AssertionError):
            row=read_revisions(graph,"item",self.item,"current",buffer=buffer,trust_import=True)[0]
            self.assertNotIn("sha256",row)
            blob=Mock()
            stage_revision(blob,graph,"item/content",row,{},buffer["payloads"]["item/content"])
            self.assertEqual(blob.upload_blob.call_args.kwargs["metadata"],dict(verification="metadata"))

    def test_acknowledged_stage_and_final_metadata_never_download(self):
        job=LibraryJob(self.state,Mock(),Mock())
        self.child.request=Mock(return_value=self.item)
        save=Mock()
        with patch("trial_import.inventory",side_effect=AssertionError), patch("library_job.inventory",side_effect=AssertionError):
            self.child.read_back(save)
            self.assertEqual(save.call_args.kwargs["assurance"],"metadata")
            with self.assertRaises(TrialError):
                self.child.read_back(save,recovering=True)
            self.child.request.return_value=dict(value=[self.version])
            self.assertTrue(job.revalidate(self.child,self.item))
            for bad in (dict(size=4),dict(lastModifiedBy={}),dict(lastModifiedDateTime="2026-01-02T00:00:00Z")):
                self.child.request.return_value=dict(value=[dict(self.version,**bad)])
                self.assertFalse(job.revalidate(self.child,self.item))
            self.assertFalse(any("/content" in call.args[1] for call in self.child.request.call_args_list))

    def test_author_fallback_is_bound_to_the_same_revision_and_time(self):
        job=LibraryJob(self.state,Mock(),Mock())
        missing=dict(self.version,lastModifiedBy={})
        for change in ({},dict(id="other"),dict(lastModifiedDateTime="2026-02-01T00:00:00Z"),
                       dict(lastModifiedBy={"user":{"id":"foreign"}})):
            self.child.request=Mock(side_effect=[{"value":[missing]},dict(self.version,**change)])
            self.assertEqual(job.revalidate(self.child,self.item),not change)
            self.assertTrue(self.child.request.call_args.args[1].endswith("/listItem/versions/1.0"))
        for key,reason in (("id","version-label"),("size","version-size"),("lastModifiedDateTime","version-time")):
            version=dict(self.version)
            del version[key]
            self.child.request=Mock(return_value={"value":[version]})
            self.assertFalse(job.revalidate(self.child,self.item))
            self.assertEqual(self.child.metadata_fields,reason)

    def test_read_only_diagnosis_keeps_failed_outcome(self):
        from publication_audit import inspect_metadata
        from uuid import uuid5,UUID
        job=LibraryJob(self.state,Mock(),Mock())
        job.guard=Mock()
        job.checkpoint=Mock()
        job.optional_item=Mock(return_value=self.item)
        key=str(uuid5(UUID(job.job),"work"))
        state=dict(self.state,parent=job.job,job=key,stagedid="id",sourceitem="src",phase="verified")
        result=dict(outcome="failed",reason="PublishedVerificationMismatch",moveobserved=True,
                    child=key,**{"import":state})
        progress=dict(batch=dict(documents=[dict(id="src",path="file",workid="work")]),outcomes={"src":result})
        changed=dict(self.version,lastModifiedDateTime="2026-02-01T00:00:00Z")
        with patch("publication_audit.Trial",return_value=self.child):
            self.child.request=Mock(return_value={"value":[changed]})
            inspect_metadata(job,progress)
            inspect_metadata(job,progress)
        self.child.request.assert_called_once()
        job.checkpoint.assert_called_once()
        self.assertEqual(result["metadataAudit"],"utc")
        self.assertEqual(result["outcome"],"failed")

    def test_history_requires_all_labels_and_rejects_foreign_next_link(self):
        job=LibraryJob(self.state,Mock(),Mock())
        self.child.state.update(versionmode="history")
        self.child.request=Mock(return_value=dict(value=[self.version]))
        self.assertFalse(job.revalidate(self.child,self.item))
        self.child.request.return_value=dict(value=[dict(self.version,id="3.0")])
        self.assertTrue(job.revalidate(self.child,self.item))
        self.child.request.return_value["@odata.nextLink"]="https://example.com/content"
        self.assertFalse(job.revalidate(self.child,self.item))


class PublicationRateTests(TestCase):
    def test_durable_hour_and_lifetime_include_idle_periods(self):
        state=dict(kind="library",sync="current",phase="preparing",ratestart="60",failed="500")
        for minute in range(1,181):
            state.update(created=str(minute),updated=str(minute),writtenbytes=str(minute*10**9))
            record(state,minute*60)
            record(state,minute*60+10)
            if minute<=60:
                self.assertNotIn("hourrate",rates(state,minute*60))
        self.assertLessEqual(len(state["ratewindow"]),1344)
        self.assertEqual(rates(dict(state),10800)["hourrate"],dict(documents=2,gb=60))
        self.assertGreater(rates(state,10800)["jobrate"]["gb"],60)
        record(state,14400)
        self.assertEqual(rates(state,14400)["hourrate"]["gb"],0)
        state.update(created="0")
        record(state,14401)
        self.assertNotIn("hourrate",rates(state,14401))
