"""Parent and child journals with in-memory storage and simulated queue deliveries."""
from contextlib import contextmanager
import json
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID, uuid4, uuid5

import job_control as controls
import job_worker
import library_sync as sync
from library_job import LibraryJob, claim_destination, claim_key
from overview_fixture import Store, configure, login, request
import pipeline_parent
import pipeline_store as store
import pipeline_worker
from trial_import import Trial


DELTA = "https://graph.microsoft.com/v1.0/drives/source/root/delta"


class WorkerStopFixture(TestCase):
    def setUp(self):
        self.policy = configure(self)
        self.blobs = Store(self.policy)
        self.owner = login(self.blobs)
        self.admin_id = str(uuid4())
        self.admin = login(self.blobs, self.admin_id, "Administrator", label="admin@example.test")
        self.credential = Mock()
        self.credential.get_token.return_value.token = "offline-placeholder"
        self.source = str(uuid4())
        self.enterContext(patch.dict("os.environ", SOURCE_TENANT_ID=self.source))

        @contextmanager
        def clients(*, stage=None):
            yield self.blobs, self.credential

        @contextmanager
        def locked(blob):
            yield Mock(), lambda data: blob.upload_blob(store.encoded(data), overwrite=True)

        self.enterContext(patch.object(job_worker, "clients", clients))
        self.enterContext(patch.object(store, "locked", locked))
        self.send = self.enterContext(patch.object(store, "send"))
        self.enterContext(patch("job_worker.cleanup"))

    def create(self, *, legacy=False, claim=True, **options):
        values = dict(phase="preparing", site=self.policy["destination"], sourcetenant=self.source,
                      versionmode="current", sourcedrive="source", destdrive=str(uuid4()),
                      sourcesite="source-site", destsite="destination-site")
        values.update(options)
        self.container = self.blobs.add(**values)
        self.uid = self.container.metadata["job"]
        if not legacy:
            controls.initialize(self.blobs, self.state)
            self.container.set_container_metadata(controls.control_record(self.state))
        self.job = LibraryJob(self.state, self.blobs, self.credential)
        self.job.guard = Mock()
        self.job.transfer_limits = dict(trustImport=True)
        self.claim = self.blobs.get_blob_client("jobs", claim_key(self.state))
        if claim:
            claim_destination(self.blobs, self.state)
        self.cursor = sync.cursor_blob(self.job)

    @property
    def state(self):
        return controls.control_state(self.container.metadata)

    def decision(self):
        return controls.load(self.blobs, self.state)

    def stop(self):
        return controls.decide(self.blobs, self.state, action="stop", actor=self.admin_id,
                               key=str(uuid4()), revision=self.decision()["revision"])

    def action(self, viewer, action, **values):
        data = dict(job=self.uid, key=str(uuid4()), revision=self.decision()["revision"], **values)
        return request(self.blobs, viewer, action, data)

    def run_parent(self):
        job_worker.run_job(self.uid)

    def assign(self, *stages, known=True):
        rows = [dict(id=str(n), workid="0/" + str(n), path=f"file-{n}.txt", etag="source-tag",
                     versions=[dict(bytes=3)]) for n in range(len(stages))]
        self.progress = dict(sync=sync.start(self.job), inline=True, warnings={}, outcomes={},
                             folders={"": {"id": "root"}}, pipeline=[],
                             batch=dict(documents=rows, folders=[], removed=[]))
        self.progress["batch"]["end" if known else "next"] = DELTA + "?next=2"
        self.packages = []
        for row, step in zip(rows, stages):
            key = str(uuid5(UUID(self.uid), "package/" + row["workid"]))
            group = dict(child=key, ids=[row["id"]])
            self.progress["pipeline"].append(group)
            data = pipeline_parent.initial(self.job, self.progress, group)
            data["step"] = step
            service = dict(data["local"]["outcomes"][row["id"]]["import"], job=key)
            data["local"]["package"]["import"] = service
            if step in ("status", "verify", "readback"):
                service.update(phase="submitted" if step == "status" else "imported", importid=str(uuid4()))
                data["submittedAt"] = 1
            if step == "uncertain":
                service["phase"] = "dispatching"
            blob = store.record(self.blobs, self.uid, key)
            blob.upload_blob(store.encoded(data))
            self.packages.append(blob)
        self.job.checkpoint(self.progress)

    def deliver(self, stage, n=0):
        key = self.progress["pipeline"][n]["child"]
        pipeline_worker.consume(stage, (self.uid + "/" + key).encode())

    def transport(self, *, before=None, send=None):
        """Use the production journal and admission path at the last POST boundary."""
        self.import_id = str(uuid4())
        response = MagicMock()
        response.__enter__.return_value.status = 204
        self.http = MagicMock()
        self.http.open.return_value = response
        if send:
            self.http.open.side_effect = lambda *args, **kwargs: send() or response

        def submit(trial, save):
            trial.http = self.http

            def persist(phase, **changes):
                save(phase, **changes)
                if phase == "dispatching" and before:
                    before()

            trial.request("create-migration-job", trial.site + "/_api/site/CreateMigrationJobEncrypted",
                          {"gWebId": "fixture"}, dispatch=persist)
            save("submitted", importid=self.import_id)

        return patch.object(Trial, "submit", submit)

    def update_stage(self, n=0, **changes):
        blob = self.packages[n]
        data = store.read(blob)
        data.update(changes)
        blob.upload_blob(store.encoded(data), overwrite=True)
        return data

    def assert_reserved(self):
        self.assertEqual(json.loads(self.claim.data), {"job": self.uid})
        self.assertFalse(controls.can_archive(self.state, self.decision()))
        with self.assertRaises(ValueError):
            claim_destination(self.blobs, dict(self.state, job=str(uuid4())))
