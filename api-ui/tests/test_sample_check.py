from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import sample_check
import transfer_limits
from test_library_copy import Blobs
from document_import import ImportFailure


class SamplingTests(TestCase):
    def setUp(self):
        self.job=Mock(job=str(uuid4()),blobs=Blobs(),state={"sync":"current"})
        self.state=dict(phase="imported",versionmode="current",importid=str(uuid4()))
        self.work={"import":self.state,"ids":list(range(209))}
        self.outcomes={i:{"import":dict(phase="preparing")} for i in self.work["ids"]}
        self.rows=[dict(id=i,path=f"folder/{i}.txt") for i in self.work["ids"]]
        self.data={"local":dict(package=self.work,outcomes=self.outcomes,batch=dict(documents=self.rows))}
        self.package=Mock(members=[Mock(metadata_only=False) for _ in self.work["ids"]])
        self.save=Mock()

    def enable(self):
        transfer_limits.save(self.job.blobs,self.job.job,dict(download=2,upload=3,sampling=True))

    def prepare(self):
        return sample_check.prepare(self.job,self.package,self.data,self.save)

    @patch("library_package.verify_member",return_value=dict(phase="verified"))
    def test_select_once_and_persist_random_sample_before_readback(self,verify):
        self.prepare()
        verify.assert_not_called()
        self.enable()
        with patch("sample_check.randbelow",side_effect=[19,82,8]):
            self.prepare()
            self.prepare()
        self.assertEqual(self.work["sample"],[19,182,208])
        self.assertEqual(verify.call_count,3)
        self.assertEqual(sum(m.metadata_only for m in self.package.members),206)
        self.assertEqual(self.save.call_count,4)

    @patch("library_package.verify_member",return_value=dict(phase="mismatch"))
    def test_failed_sample_stops_entire_package_and_next_packages(self,verify):
        self.enable()
        self.prepare()
        self.assertTrue(sample_check.disabled(self.job))
        self.assertFalse(any(m.metadata_only for m in self.package.members))
        del self.work["sample"]
        for result in self.outcomes.values():
            result["import"]["phase"]="preparing"
        self.prepare()
        verify.assert_called_once()

    @patch("library_package.verify_member")
    def test_partial_history_uncertain_previous_and_started_packages_are_excluded(self,verify):
        self.enable()
        for change in (dict(partial=True),dict(phase="dispatching"),dict(importid=None),dict(versionmode="history")):
            with patch.dict(self.state,change):
                self.prepare()
        self.outcomes[0]["previous"]={"id":"existing"}
        self.prepare()
        del self.outcomes[0]["previous"]
        self.outcomes[1]["import"]["phase"]="verified"
        self.prepare()
        verify.assert_not_called()

    def test_metadata_keeps_author_date_size_and_versions_without_claiming_hash(self):
        child=Mock(state=dict(versionmode="current"))
        intent=dict(driveId="dst")
        item=dict(id="id",cTag="tag",eTag="etag",size=5)
        source=dict(revisions=[dict(label="3.0",bytes=5,utc="2026-01-01T00:00:00+00:00")])
        resolved={"3.0":dict(destinationAuthorId="dest")}
        version=dict(id="1.0",size=5,lastModifiedBy={"user":{"id":"dest"}},lastModifiedDateTime="2026-01-01T00:00:00Z")
        args=(child,intent,item,source,resolved)
        child.request.return_value=dict(value=[version])
        self.assertNotIn("sha256",sample_check.metadata(*args))
        for change in (dict(size=9),dict(lastModifiedBy={"user":{"id":"x"}}),dict(lastModifiedDateTime="other")):
            child.request.return_value=dict(value=[dict(version,**change)])
            self.assertIsNone(sample_check.metadata(*args))
        child.request.return_value={"value":[version],"@odata.nextLink":"more"}
        self.assertIsNone(sample_check.metadata(*args))
        child.request.side_effect=ImportFailure("HTTP429")
        with self.assertRaises(ImportFailure):
            sample_check.metadata(*args)

    @patch("library_package.verify_member")
    def test_incomplete_sample_requeues_same_member_once_without_downgrade(self,verify):
        self.enable()
        verify.return_value=dict(phase="failed",error="UnstableStagingRead")
        self.assertEqual(self.prepare(),"retry")
        self.assertFalse(any(m.metadata_only for m in self.package.members))
        self.assertFalse(sample_check.disabled(self.job))
        self.prepare()
        self.assertEqual(verify.call_args_list[0],verify.call_args_list[1])
        self.assertTrue(sample_check.disabled(self.job))
        self.assertFalse(any(m.metadata_only for m in self.package.members))

    @patch("library_package.verify_member",return_value=dict(phase="verified"))
    def test_pending_sample_respects_another_packages_stop(self,verify):
        self.enable()
        self.work["sample"]=[5]
        sample_check.stop(self.job)
        self.prepare()
        self.assertFalse(any(m.metadata_only for m in self.package.members))

    def test_review_only_for_fully_recovered_draw_and_invalidated_on_next_stop(self):
        import pipeline_store as store
        group=str(uuid4())
        state=dict(job=str(uuid4()),parent=self.job.job,package=group,phase="verified",sampled=True)
        result={"import":state,"sampled":True,"outcome":"created","priorreason":"UnstableStagingRead"}
        progress=dict(sync=dict(sampledstopped="yes"),outcomes=dict(file=result))
        prior=dict(state,phase="failed",error="UnstableStagingRead")
        work=dict(package=dict(ids=["file"],sample=[0],sampleFailure=True),outcomes={"file":{"import":prior}})
        store.record(self.job.blobs,self.job.job,group).upload_blob(store.encoded(dict(local=work)))
        sample_check.stop(self.job)
        with self.assertRaises(ImportFailure):
            sample_check.review_recovery(self.job,progress)
        result.update(stagecheck="verified")
        sample_check.review_recovery(self.job,progress)
        self.assertFalse(sample_check.disabled(self.job))
        sample_check.stop(self.job)
        self.assertTrue(sample_check.disabled(self.job))

    @patch("library_package.verify_member",return_value=dict(phase="verified"))
    def test_notebook_components_always_get_full_checks_and_do_not_displace_draws(self,verify):
        self.enable()
        for index,suffix in enumerate((".ONE",".onetoc2",".onetemp")):
            self.rows[index]["path"]+=suffix
        with patch("sample_check.randbelow",return_value=0):
            self.prepare()
        self.assertEqual(self.work["sample"],[3,103,203])
        self.assertEqual(verify.call_count,3)
        self.assertTrue(all(not m.metadata_only for m in self.package.members[:4]))
        self.assertEqual(sum(m.metadata_only for m in self.package.members),203)

    @patch("library_package.verify_member")
    def test_notebook_only_has_no_metadata_mode_or_redraw(self,verify):
        self.enable()
        for row in self.rows:
            row["path"]+=".one"
        self.prepare()
        self.assertNotIn("sample",self.work)
        self.work["sample"]=[0]
        verify.return_value=dict(phase="mismatch")
        self.prepare()
        verify.assert_called_once_with(self.package.members[0])
        self.assertTrue(sample_check.disabled(self.job))
        self.assertFalse(any(m.metadata_only for m in self.package.members))
