from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock,patch
from uuid import UUID,uuid4,uuid5

import publication_audit as audit
from trial_import import TrialError


class PublicationAuditTests(TestCase):
    def setUp(self):
        uid=str(uuid4())
        self.job=Mock(job=uid,state=dict(sync="current",sourcesite="src",sourcedrive="a",destsite="dst",destdrive="b"))
        self.row=dict(id="file",path="folder/a.wav",workid="work",etag="tag",versions=[dict(bytes=3)])
        key=str(uuid5(UUID(uid),"work"))
        state=dict(self.job.state,job=key,site="https://target.sharepoint.com/sites/test",phase="verified",
                   parent=uid,sourceitem="file",sourceetag="tag",package=str(uuid4()),contentproof=dict(id="item",ctag="content",revision=dict(label="1.0",sha256="a"*64)))
        properties=self.job.blobs.get_blob_client.return_value.get_blob_properties.return_value
        properties.creation_time=datetime(2026,1,1,tzinfo=timezone.utc)
        properties.last_modified=datetime(2026,2,2,tzinfo=timezone.utc)
        self.result=dict(child=key,reason="PublishedVerificationMismatch",outcome="failed",moveobserved=True)
        self.result["import"]=state
        self.progress=dict(batch=dict(documents=[self.row]),outcomes={"file":self.result})
        guid=str(uuid5(UUID(key),"a.wav"))
        self.intent=dict(driveId="b",siteId="dst",name=audit.alias(key,"a.wav"),target=dict(fileId=guid))
        self.item=dict(id="item",sharepointIds=dict(listItemUniqueId=guid),size=3,eTag="v1",cTag="content",file={})
        self.job.optional_item.return_value=self.item
        self.rev=dict(label="1.0",authorId="author",sha256="a"*64,bytes=3,utc="2026-01-01T00:00:00Z")

    @patch("publication_audit.Trial.saved")
    @patch("publication_audit.inventory")
    def test_compare_new_revision_without_authorizing_publication(self,inventory,saved):
        saved.side_effect=[self.intent,dict(itemId="file",siteId="src",driveId="a",revisions=[self.rev]),{"1.0":dict(destinationAuthorId="author")}]
        inventory.return_value=dict(revisions=[dict(self.rev,label="2.0",utc="2026-02-01T00:00:00Z"),self.rev])
        audit.audit(self.job,self.progress)
        audit.audit(self.job,self.progress)
        check=self.result["postaudit"]
        self.assertTrue(check["original"] and check["same"])
        self.assertFalse(check["current"])
        self.assertTrue(check["during"])
        self.assertFalse(check["label"])
        self.assertEqual(self.result["outcome"],"failed")
        self.job.checkpoint.assert_called_once()
        self.job.request.assert_not_called()

    @patch("publication_audit.Trial.saved")
    @patch("publication_audit.inventory")
    def test_edited_or_unrelated_target_is_left_alone(self,inventory,saved):
        saved.return_value=self.intent
        self.job.optional_item.return_value=dict(self.item,id="other")
        audit.audit(self.job,self.progress)
        self.assertEqual(self.result["postaudit"],"identity")
        inventory.assert_not_called()
        del self.result["postaudit"]
        self.job.optional_item.side_effect=TrialError("HTTP429")
        with self.assertRaises(TrialError):
            audit.audit(self.job,self.progress)
        self.assertNotIn("postaudit",self.result)

    def repair_fixture(self):
        self.job.state["versionmode"]="current"
        self.progress["inline"]=True
        self.result["publishing"]=True
        state=self.result["import"]
        state["destinationetag"]='"marker,1"'
        state["contentproof"]["etag"]=state["destinationetag"]
        state["contentproof"]["revision"]["sha256"]="a"*64
        self.result["postaudit"]=dict(count=1,fields=["utc"],label=True,during=True,same=True,
                                      unchangedtag=True,etag='"marker,2"')
        return self.result["postaudit"]

    @patch("publication_audit.observe")
    def test_retry_uses_fresh_child_and_existing_conditional_swap_only_once(self,observe):
        observe.return_value=self.repair_fixture()
        prior=self.result["child"]
        self.assertTrue(audit.retry_rename(self.job,self.progress,self.row))
        result=self.progress["outcomes"]["file"]
        self.assertEqual(result["previous"],dict(id="item",etag='"marker,2"'))
        self.assertNotEqual(prior,result["child"])
        self.assertEqual(self.row["renameRetry"],prior)
        self.assertEqual(self.row["path"],"folder/a.wav")
        self.job.checkpoint.assert_called_once()
        self.assertFalse(audit.retry_rename(self.job,self.progress,self.row))
        self.job.request.assert_not_called()

    @patch("publication_audit.observe")
    def test_no_retry_after_edit_mismatch_or_previous_unsuccessful_swap(self,observe):
        proof=self.repair_fixture()
        for change in (dict(count=2),dict(etag='"marker,3"'),dict(etag='"other,2"'),dict(fields=["sha256"]),
                       dict(during=False),dict(label=False),dict(unchangedtag=False),dict(same=False)):
            self.result["postaudit"]=dict(proof,**change)
            self.assertFalse(audit.retry_rename(self.job,self.progress,self.row))
        observe.assert_not_called()
        self.result["postaudit"]=proof
        observe.return_value=dict(proof,etag="edited")
        self.assertFalse(audit.retry_rename(self.job,self.progress,self.row))
        self.progress["batch"]["documents"].append(dict(id="other",renameRetry="old"))
        observe.return_value=proof
        self.assertFalse(audit.retry_rename(self.job,self.progress,self.row))
        self.job.checkpoint.assert_not_called()
