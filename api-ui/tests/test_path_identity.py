from unittest import TestCase
from unittest.mock import Mock,call
from uuid import uuid4

from library_job import LibraryJob
from source_inventory import GRAPH
from document_import import ImportFailure
import replacement
from test_library_copy import Blobs


class ExistingTildeTests(TestCase):
    def setUp(self):
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",destdrive="d!",
                   sourcedrive="src",sourcetenant="source",desttenant="dst",sync="history",versionmode="history")
        self.job=LibraryJob(state,Blobs(),Mock())
        self.path="dir/setup~1.cab"
        self.folder=dict(id="p",folder={})
        self.item=dict(name="setup~1.cab",id="item",eTag="etag",cTag="ctag",file={},size=3,
                       sharepointIds=dict(listItemUniqueId=str(uuid4())),parentReference=dict(id="p",driveId="d!"))
        self.page=GRAPH+"/drives/d!/items/p/children?$skiptoken=next"

    def test_follow_up_pass_resolves_by_parent_and_id_but_rejects_an_unowned_file(self):
        for mode in ("history","changes"):
            self.job.state["sync"]=mode
            self.job.request=Mock(side_effect=[ImportFailure("HTTP404"),self.folder,
                {"value":[],"@odata.nextLink":self.page},{"value":[self.item]},self.folder,self.item])
            item=self.job.optional_item(self.path)
            self.assertEqual(item,self.item)
            self.assertEqual(self.job.request.call_args_list[3],call("destination-children",self.page))
            self.assertIn("/drives/d%21/items/item?",self.job.request.call_args.args[1])
            self.assertTrue(all(not c.kwargs.get("method") for c in self.job.request.call_args_list))
            outcome={}
            replacement.classify(self.job,dict(id="src",path=self.path,etag="t"),item,outcome)
            self.assertEqual(outcome,dict(outcome="conflicted",reason="ExistingDestinationUnverified"))

    def test_no_vacancy_on_partial_listing_racing_rename_or_untrusted_continuation(self):
        for responses in ([{"value":[self.item],"@odata.nextLink":"https://elsewhere.invalid/"}],
                          [{"value":[self.item],"@odata.nextLink":self.page},{"value":[self.item]}],
                          [{"value":[dict(self.item,name="SETUP~1.CAB")]}],
                          [{"value":[dict(self.item,parentReference=dict(id="other",driveId="d!"))]}],
                          [{"value":[self.item]},dict(id="new",folder={})],
                          [{"value":[self.item]},self.folder,dict(self.item,id="other")],
                          [{"value":[self.item]},self.folder,ImportFailure("HTTP404")]):
            self.job.request=Mock(side_effect=[ImportFailure("HTTP404"),self.folder,*responses])
            with self.assertRaisesRegex(ImportFailure,"DestinationParentMismatch"):
                self.job.optional_item(self.path)
            self.assertTrue(all("elsewhere" not in c.args[1] for c in self.job.request.call_args_list))

    def test_complete_absence_and_provider_backoff_remain_distinct(self):
        self.job.request=Mock(side_effect=[ImportFailure("HTTP404"),self.folder,{"value":[]}])
        self.assertIsNone(self.job.optional_item(self.path))
        self.job.request=Mock(side_effect=[ImportFailure("HTTP404"),self.folder,ImportFailure("HTTP429")])
        with self.assertRaisesRegex(ImportFailure,"HTTP429"):
            self.job.optional_item(self.path)
        self.job.request=Mock(side_effect=ImportFailure("HTTP404"))
        self.assertIsNone(self.job.optional_item("dir/setup.cab"))
        self.job.request.assert_called_once()
