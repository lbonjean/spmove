import threading
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from azure.core.exceptions import HttpResponseError
from control_fixture import enroll
from test_library_copy import Blobs
from job_worker import run_job


class DeliveryTests(unittest.TestCase):
    def test_only_import_changes_private_read_sizes(self):
        from job_worker import clients
        environment = dict(AZURE_CLIENT_ID="identity", AzureWebJobsStorage__accountName="example")
        with patch.dict("os.environ", environment), patch("job_worker.ManagedIdentityCredential"), \
                patch("job_worker.BlobServiceClient") as service:
            for stage in (None, "download", "package", "import", "status", "verify"):
                with clients(stage=stage) as (_, credential):
                    options = dict(credential=credential)
                    if stage == "import":
                        options.update(connection_data_block_size=64*1024, max_chunk_get_size=8*1024**2)
                    service.assert_called_once_with("https://example.blob.core.windows.net", **options)
                service.reset_mock()

    def test_two_workers_and_a_later_duplicate_dispatch_only_once(self):
        started, finish = threading.Event(), threading.Event()
        locked = threading.Lock()
        job = str(uuid4())
        class Control:
            state = {"phase":"requested","job":job,"site":"https://example.sharepoint.com/sites/test"}
            def acquire_lease(self, lease_duration):
                if not locked.acquire(blocking=False):
                    error = HttpResponseError("Already leased")
                    error.error_code = "LeaseAlreadyPresent"
                    raise error
                return SimpleNamespace(renew=lambda: None, release=locked.release)
            def get_container_properties(self):
                return SimpleNamespace(metadata=self.state.copy(),etag="etag")
            def set_container_metadata(self, values, **kwargs):
                self.state = values.copy()
        control = Control()
        blobs = Blobs()
        enroll(self,blobs,control.state)
        blobs.controls["spmove-job-"+job] = control
        @contextmanager
        def clients():
            yield blobs, object()
        calls = []
        def submit(importer, save):
            calls.append(importer.job)
            started.set()
            if not finish.wait(5):
                raise RuntimeError("test timed out")
            save("submitted",importid=str(uuid4()))
        with patch("job_worker.clients",clients), patch("job_worker.DocumentImport.submit",submit), patch("job_worker.DocumentImport.verify") as verify:
            first = threading.Thread(target=run_job,args=(job,))
            first.start()
            self.assertTrue(started.wait(5))
            try:
                run_job(job)
            finally:
                finish.set()
                first.join(5)
            self.assertFalse(first.is_alive())
            run_job(job)
            self.assertEqual(calls,[job])
            verify.assert_called_once()
