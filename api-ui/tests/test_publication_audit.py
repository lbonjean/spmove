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
                   parent=uid,sourceitem="file",sourceetag="tag",contentproof=dict(id="item",ctag="content"))
        self.result=dict(child=key,reason="PublishedVerificationMismatch",outcome="failed",moveobserved=True)
        self.result["import"]=state
        self.progress=dict(batch=dict(documents=[self.row]),outcomes={"file":self.result})
        guid=str(uuid5(UUID(key),"a.wav"))
        self.intent=dict(name=audit.alias(key,"a.wav"),target=dict(fileId=guid))
        self.item=dict(id="item",sharepointIds=dict(listItemUniqueId=guid),size=3,eTag="v1",cTag="content",file={})
        self.job.optional_item.return_value=self.item
        self.rev=dict(label="1.0",authorId="author",sha256="a"*64,bytes=3,utc="2026-01-01T00:00:00Z")

    @patch("publication_audit.Trial.saved")
    @patch("publication_audit.inventory")
    def test_compare_new_revision_without_authorizing_publication(self,inventory,saved):
        saved.side_effect=[self.intent,dict(revisions=[self.rev]),{"1.0":dict(destinationAuthorId="author")}]
        inventory.return_value=dict(revisions=[dict(self.rev,label="2.0",utc="2026-02-01T00:00:00Z"),self.rev])
        audit.audit(self.job,self.progress)
        audit.audit(self.job,self.progress)
        check=self.result["postaudit"]
        self.assertTrue(check["original"] and check["same"])
        self.assertFalse(check["current"])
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
