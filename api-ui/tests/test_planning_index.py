import gzip
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import library_package
from planning_index import absence_probe, mail_budget
from source_inventory import GRAPH
from document_import import ImportFailure


class PlanningIndexTests(TestCase):
    def setUp(self):
        self.job=Mock(job=str(uuid4()),pipeline_enabled=True,state=dict(sync="current",versionmode="current",destdrive="dst"))
        self.rows=[dict(id=str(i),path=f"folder/{i}.txt",etag="original",versions=[dict(bytes=3)]) for i in range(249)]
        self.folders={"folder":dict(id="parent",nameverified=True)}
        self.item=dict(name="0.TXT",id="item",parentReference=dict(id="parent",driveId="dst"))
        self.url=GRAPH+"/drives/dst/items/parent/children?$skiptoken=next"

    def test_one_listing_for_249_candidates_and_existing_path_kept_individual(self):
        self.job.request.return_value={"value":[self.item]}
        self.job.optional_item.return_value={"id":"existing"}
        progress=dict(folders=self.folders,outcomes={})
        self.assertTrue(library_package.start(self.job,progress,self.rows,limit=249,skip_existing=True))
        self.job.optional_item.assert_called_once_with("folder/0.txt")
        self.job.request.assert_called_once()
        self.assertTrue(self.rows[0]["serial"])
        self.assertEqual(len(progress["package"]["ids"]),248)
        self.assertNotIn("0",progress["package"]["ids"])

    def test_partial_or_wrong_folder_never_proves_absence(self):
        for page in ({"value":[],"@odata.nextLink":"https://other.invalid/token"},
                     {"value":[],"@odata.nextLink":self.url},
                     {"value":[dict(self.item,parentReference={"driveId":"dst","id":"other"})]},
                     {"value":[self.item,self.item]}, {"value":None}):
            self.job.request=Mock(return_value=page)
            probe=absence_probe(self.job,self.rows,self.folders)
            self.assertFalse(probe("folder/2.txt"))
            self.assertFalse(probe("folder/1.txt"))
            self.assertLessEqual(self.job.request.call_count,2)

    def test_bounded_pages_and_backoff(self):
        self.job.request.side_effect=[{"value":[],"@odata.nextLink":self.url},{"value":[self.item]}]
        probe=absence_probe(self.job,self.rows,self.folders)
        self.assertFalse(probe("folder/0.txt"))
        self.assertTrue(probe("folder/1.txt"))
        self.assertEqual(self.job.request.call_count,2)
        self.job.request.side_effect=ImportFailure("HTTP429")
        with self.assertRaises(ImportFailure):
            absence_probe(self.job,self.rows,self.folders)("folder/1.txt")

    def test_dense_folder_can_finish_more_pages_without_assuming_partial_absence(self):
        pages=[{"value":[],"@odata.nextLink":self.url+str(i)} for i in range(8)]
        self.job.request.side_effect=pages[:5]+[{"value":[self.item]}]
        probe=absence_probe(self.job,self.rows,self.folders)
        self.assertTrue(probe("folder/2.txt"))
        self.assertFalse(probe("folder/0.txt"))
        self.assertEqual(self.job.request.call_count,6)
        for rows,limit in ((self.rows,8),(self.rows[:16],2)):
            self.job.request.reset_mock()
            self.job.request.side_effect=pages
            self.assertFalse(absence_probe(self.job,rows,self.folders)("folder/2.txt"))
            self.assertEqual(self.job.request.call_count,limit)

    def mail(self):
        self.job.queue_coordinator=True
        self.job.transfer_limits=dict(trustImport=True)
        self.job.planning_stats={}
        for r in self.rows:
            r.update(path="folder/"+r["id"]+".eml",deltaparent="source",parentcount=22837)

    def sequence(self, count):
        return [{"value":[dict(self.item,id=str(i),name="prior-"+str(i)+".eml")],
                 "@odata.nextLink":self.url+str(i)} for i in range(count)]

    def test_existing_name_on_page_19_is_checked_individually_and_each_new_plan_is_fresh(self):
        from pipeline_parent import select_package
        self.mail()
        self.job.request.side_effect=self.sequence(18)+[{"value":[dict(self.item,name="0.EmL")]}]
        self.job.optional_item.return_value={"id":"existing"}
        progress={"sync":{}}
        scratch=dict(folders=self.folders,outcomes={})
        self.assertTrue(select_package(self.job,progress,scratch,self.rows,249,True))
        self.assertEqual(self.job.request.call_count,19)
        self.job.optional_item.assert_called_once_with("folder/0.eml")
        self.assertTrue(self.rows[0]["serial"])
        self.assertEqual(len(scratch["package"]["ids"]),248)
        self.assertNotIn("0",scratch["package"]["ids"])
        totals=progress["sync"]["planning"]["largeTarget"]
        self.assertEqual([totals[k] for k in ("requests","attempts","complete","absent","individual")],
                         [19,1,1,248,1])
        self.job.request.side_effect=[{"value":[dict(self.item,name="2.eml")]}]
        self.assertFalse(absence_probe(self.job,self.rows,self.folders)("folder/2.eml"))
        self.assertEqual(totals["attempts"],2)
        self.assertNotIn("eml",json.dumps(totals))

    def test_large_folder_uses_only_one_dense_group_and_has_a_finite_page_budget(self):
        self.mail()
        self.assertEqual(mail_budget(self.job,self.rows),("folder",23))
        self.assertEqual(mail_budget(self.job,self.rows[:128]),("folder",16))
        for r in self.rows:
            r["parentcount"]=30969
        self.assertEqual(mail_budget(self.job,self.rows),("folder",31))
        self.job.request.side_effect=self.sequence(31)+[{"value":[]}]
        probe=absence_probe(self.job,self.rows,self.folders)
        self.assertFalse(probe("folder/0.eml"))
        self.assertFalse(probe("folder/1.eml"))
        self.assertEqual(self.job.request.call_count,31)
        self.assertEqual(self.job.planning_stats["largeTarget"]["incomplete"],1)
        smaller=[dict(r,path="other/"+r["id"]+".eml",deltaparent="other") for r in self.rows[:220]]
        self.assertEqual(mail_budget(self.job,smaller+self.rows),("folder",31))

    def test_large_plan_never_uses_unrelated_or_ambiguous_evidence(self):
        self.mail()
        first=self.sequence(9)
        for item in (dict(self.item,id="1"),dict(self.item,name="PRIOR-2.EML"),dict(self.item,deleted={}),
                     dict(self.item,remoteItem={}),dict(self.item,name="other/path"),None,
                     dict(self.item,parentReference={"driveId":"other","id":"parent"})):
            self.job.request.side_effect=first+[{"value":[item]}]
            self.assertFalse(absence_probe(self.job,self.rows,self.folders)("folder/3.eml"))
        for next_page in (self.url+"4",None,"https://other.invalid/private",self.url.replace("dst","other")):
            self.job.request.side_effect=first+[{"value":[],"@odata.nextLink":next_page}]
            self.assertFalse(absence_probe(self.job,self.rows,self.folders)("folder/3.eml"))
        self.job.request.side_effect=first+[ImportFailure("HTTP503")]
        with self.assertRaisesRegex(ImportFailure,"HTTP503"):
            absence_probe(self.job,self.rows,self.folders)("folder/3.eml")

    def test_no_extension_for_history_small_or_untrusted_groups(self):
        self.mail()
        for obj, change in ((self.job.state,dict(sync="history")),(self.job.state,dict(versionmode="history")),
                            (vars(self.job),dict(queue_coordinator=False)),(self.job.state,dict(limited="HTTP429")),
                            (self.job.state,dict(limit="150")),(self.job.transfer_limits,dict(trustImport=False))):
            with patch.dict(obj,change):
                self.assertEqual(mail_budget(self.job,self.rows),(None,0))
        self.assertEqual(mail_budget(self.job,self.rows[:127]),(None,0))
        for change in (dict(omission="bad"),dict(serial=True),dict(parentcount="22837"),dict(parentcount=30970),
                       dict(parentcount=7992),dict(etag=None),dict(deltaparent="")):
            self.assertEqual(mail_budget(self.job,[dict(r,**change) for r in self.rows]),(None,0))
        for change in (dict(nameverified=False),dict(blocked=True),dict(id=None)):
            with patch.dict(self.folders["folder"],change):
                self.assertFalse(absence_probe(self.job,self.rows,self.folders)("folder/2.eml"))
        self.job.request.assert_not_called()

    @patch("graph_metadata.HTTPSConnection")
    def test_destination_gzip_keeps_pressure_identity_and_falls_back_on_invalid_data(self,connect):
        from copy_pressure import CoordinatorPressure
        from graph_metadata import DestinationReads
        from document_import import DocumentImport
        self.mail()
        worker=DocumentImport(dict(self.job.state,job=self.job.job,site="https://target.sharepoint.com/sites/test"),None,Mock())
        worker.guard=Mock()
        pressure=worker.guard.pressure=CoordinatorPressure(worker)
        pressure.destination_reads=DestinationReads()
        worker.credential.get_token.return_value.token="private"
        worker.planning_stats={}
        worker.transfer_limits=self.job.transfer_limits
        worker.queue_coordinator=worker.pipeline_enabled=True
        conn=connect.return_value
        response=conn.getresponse.return_value.__enter__.return_value
        response.headers={"Content-Encoding":"gzip"}
        response.will_close=False
        response.status=200
        response.length=0
        page=gzip.compress(json.dumps({"value":[dict(self.item,name="0.eml")]}).encode())
        response.read.return_value=page
        self.assertTrue(absence_probe(worker,self.rows,self.folders)("folder/1.eml"))
        self.assertEqual(conn.request.call_args.kwargs["headers"]["Accept-Encoding"],"gzip")
        stats=worker.planning_stats["largeTarget"]
        self.assertEqual(stats["gzip"]["items"],1)
        self.assertNotIn("private",json.dumps(stats))
        response.read.return_value=page[:-1]
        self.assertFalse(absence_probe(worker,self.rows,self.folders)("folder/1.eml"))
        self.assertTrue(stats["invalid"])
        conn.close.assert_called_once()
        response.status=429
        response.headers={"Retry-After":"42"}
        with self.assertRaisesRegex(ImportFailure,"HTTP429"):
            absence_probe(worker,self.rows,self.folders)("folder/1.eml")
        self.assertEqual(pressure.delay,42)
        self.assertNotIn("Accept-Encoding",conn.request.call_args.kwargs["headers"])
        pressure.destination_reads.close()
