from unittest import TestCase
from uuid import uuid4

from azure.core.exceptions import ResourceModifiedError
from test_library_copy import Blobs
from control_fixture import enroll
import transfer_limits as limits


class LimitTests(TestCase):
    def setUp(self):
        self.blobs=Blobs()
        self.key=str(uuid4())
        self.control=self.blobs.get_container_client("spmove-job-"+self.key)
        self.control.metadata=dict(job=self.key,kind="library",phase="preparing",sync="current",submitter="owner")
        enroll(self,self.blobs,self.control.metadata)
        self.request=dict(job=self.key,revision="initial",limits=dict(download=4,upload=6))

    def test_owner_can_tune_active_job_without_touching_leased_state(self):
        before=self.control.metadata.copy()
        self.assertEqual(limits.load(self.blobs,self.key)[0],dict(download=2,upload=10,revision="initial"))
        saved=limits.update(self.blobs,dict(id="owner"),self.request)
        self.assertEqual(saved,limits.load(self.blobs,self.key)[0])
        with self.assertRaises(ResourceModifiedError):
            limits.update(self.blobs,dict(id="owner"),self.request)
        value=limits.update(self.blobs,dict(id="owner"),dict(self.request,revision=saved["revision"],
                            limits=dict(download=1,upload=1)))
        self.assertEqual(value["upload"],1)
        self.assertEqual(self.control.metadata,before)

    def test_reject_foreign_owner_invalid_values_and_closed_jobs(self):
        with self.assertRaises(PermissionError):
            limits.update(self.blobs,dict(id="other"),self.request)
        for download,upload in [(0,2),(9,2),(1,11),(2,0),(False,1),(2,1.2),(2,"3")]:
            with self.assertRaises(ValueError):
                limits.update(self.blobs,dict(id="owner"),dict(self.request,limits=dict(download=download,upload=upload)))
        with self.assertRaises(ValueError):
            limits.update(self.blobs,dict(id="owner"),dict(self.request,source="other"))
        self.control.metadata["phase"]="completed"
        with self.assertRaises(ValueError):
            limits.update(self.blobs,dict(id="owner"),self.request)
        self.assertIsNone(limits.load(self.blobs,self.key)[1])
