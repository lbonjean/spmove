from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

import library_package
from planning_index import absence_probe
from source_inventory import GRAPH
from trial_import import TrialError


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
        self.job.request.side_effect=TrialError("HTTP429")
        with self.assertRaises(TrialError):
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
