import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from azure.core import MatchConditions
from azure.core.exceptions import AzureError
from buffered_content import BufferedReader
from copy_pressure import Pressure
from graph_metadata import Reader
from library_package import Package
from pipeline_steps import download
import test_mail_observations
from document_import import verify_before_dispatch


class AdvisoryMailTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,SOURCE_TENANT_ID="tenant"))
        f = self.fixture = test_mail_observations.MailObservationTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.warm()
        self.owner = f.owner
        self.package = f.package(228, 249)
        self.package.buffer_lanes = 1
        self.work = self.package.progress["package"]
        for row in self.package.progress["batch"]["documents"]:
            row["parentcount"] = 28592
        self.body = f.blobs.get_blob_client("content", self.package.job+"/paused-mail.dat")
        self.body.upload_blob = Mock(side_effect=self.store)
        self.requests = 0
        self.enterContext(patch.object(Reader, "metadata", side_effect=self.page))
        self.enterContext(patch("source_ranges.open_small",
                                side_effect=lambda _,url,n:f.receive("graph.microsoft.com",url,n)))

    def page(self, url, **kwargs):
        if "/children?" not in url:
            return self.fixture.metadata(url, **kwargs)
        self.requests += 1
        root,query = url.split("?")
        n = int(query[5:]) if query.startswith("page=") else 0
        data = dict(value=self.fixture.items[n::29])
        if n < 28:
            data["@odata.nextLink"] = root+"?page="+str(n+1)
        return data

    def store(self, body, metadata, overwrite):
        self.assertFalse(overwrite)
        self.assertEqual(body,b"ABC"*self.received)
        props = SimpleNamespace(etag="original", metadata=metadata, size=len(body))
        self.body.download_blob = Mock(return_value=SimpleNamespace(
            properties=props, size=len(body), readall=lambda:body))
        return {"etag":"original"}

    def pause(self, received=76, *, success=True, staged=None, initial=0):
        f = self.fixture
        self.received = received-int(bool(staged))
        pressure = self.owner.guard.pressure = Pressure()
        pressure.advisory_until = 0
        pressure.downloading = True
        def partial(host,path,size):
            stream = f.receive(host,path,size)
            if len(f.bodies)==received:
                pressure.advisory_until = 1037
            return stream
        with (patch.object(BufferedReader,"receive",side_effect=partial),
              patch("pipeline_steps.time",return_value=1000),patch("mail_pause.time",return_value=1000)):
            self.assertEqual(download(self.package),37)
        self.owner.guard.pressure = Pressure()
        if not success:
            self.assertNotIn("pausedMail",self.work)
            return
        self.assertEqual(self.work["softMailPause"],self.received)
        self.assertEqual(len(f.bodies),received)
        self.assertEqual(self.work.get("downloaded"),{staged:"staged"} if staged else {})
        self.assertEqual(self.requests,initial)
        self.assertEqual(len(f.versions),3+int(bool(staged)))
        self.assertEqual(f.singles,[int(staged)] if staged else [])
        self.assertNotIn("downloadcheck",self.work)
        self.assertNotIn("firstNumber",self.work)
        for child in self.package.members:
            if staged and child.state["sourceitem"]==staged:
                continue
            self.assertIsNone(f.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)
            self.assertIsNone(f.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat").data)
        for word in ("signed-location","synthetic-bearer","/content","ABCABC"):
            self.assertNotIn(word,json.dumps(self.package.progress))

    def restart(self):
        return Package(self.work["import"],self.owner,json.loads(json.dumps(self.package.progress)))

    def test_partial_group_keeps_complete_bodies_and_repeats_all_three_checks(self):
        self.pause()
        f = self.fixture
        f.clock += 180
        resumed = self.restart()
        self.assertEqual(download(resumed),0)
        work = resumed.progress["package"]
        self.assertNotIn("pausedMail",work)
        self.body.download_blob.assert_called_once_with(etag="original",offset=0,length=228,
                                                        match_condition=MatchConditions.IfNotModified)
        self.assertEqual(work["transfers"]["carried"],76)
        self.assertEqual(work["mailcheck"]["requests"],29)
        self.assertEqual(work["downloadcheck"],dict(requests=29,matched=249))
        self.assertEqual(self.requests,58)
        self.assertEqual(sorted(f.bodies),list(range(228,477)))
        self.assertEqual(sorted(f.versions),sorted([228,352,476]*2))
        self.assertFalse(f.singles)
        self.assertEqual(f.blob.upload_blob.call_count,1)
        verify_before_dispatch(self.owner._source,resumed.members,resumed.progress)
        self.assertEqual(work["sourcecheck"],dict(requests=29,matched=249))
        self.assertEqual(self.requests,87)

    def test_a_second_advisory_before_the_first_payload_preserves_the_original_receipt(self):
        self.pause()
        self.fixture.blob.download_blob.reset_mock()
        resumed = self.restart()
        self.owner.guard.pressure.advisory_until=1037
        with patch("pipeline_steps.time",return_value=1000):
            self.assertEqual(download(resumed),37)
        self.assertEqual(resumed.progress["package"]["pausedMail"],self.work["pausedMail"])
        self.assertEqual(len(self.fixture.bodies),76)
        self.owner.guard.pressure=Pressure()
        self.assertEqual(download(resumed),0)
        self.assertEqual((self.requests,len(self.fixture.bodies)),(87,249))
        self.body.upload_blob.assert_called_once()
        self.fixture.blob.download_blob.assert_not_called()
        self.assertNotIn("pausedMail",resumed.progress["package"])

    def test_changed_held_message_is_withheld(self):
        self.pause()
        self.fixture.items[231]["eTag"]="changed"
        resumed = self.restart()
        self.assertEqual(download(resumed),0)
        self.assertEqual(resumed.progress["package"]["deferred"],{"231":"RevisionChanged"})
        child = resumed.members[3]
        self.assertIsNone(self.fixture.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)

    def test_damaged_buffer_receipt_discards_all_retained_bytes(self):
        self.pause()
        self.body.download_blob.return_value.properties.etag="other"
        resumed = self.restart()
        self.assertEqual(download(resumed),0)
        self.assertEqual((self.requests,len(self.fixture.bodies)),(58,249+76))
        self.assertNotIn("carried",resumed.progress["package"]["transfers"])

    def test_private_write_failure_preserves_the_advisory_and_normal_progress(self):
        self.body.upload_blob.side_effect=AzureError("unavailable")
        self.pause(success=False)
        self.assertEqual(self.work["pausedMailWrite"],"unavailable")
        self.assertEqual(len(self.work["downloaded"]),76)
        self.assertNotIn("softMailPause",self.work)
        resumed = self.restart()
        self.assertEqual(download(resumed),0)
        f = self.fixture
        self.assertEqual(len(f.bodies),249)
        self.assertEqual((len(f.versions),len(f.singles),self.requests),(249,249,0))

    def test_one_independently_staged_sibling_never_enters_the_private_buffer(self):
        row = self.package.progress["batch"]["documents"][0]
        row.update(deltaparent="other",parentcount=1,path="other/regular.pdf")
        self.pause(76,staged="228")
        resumed = self.restart()
        self.assertEqual(download(resumed),0)
        work = resumed.progress["package"]
        self.assertEqual(work["transfers"]["carried"],75)
        self.assertEqual(work["mailcheck"]["requests"],29)
        self.assertEqual(work["downloadcheck"]["matched"],248)
        self.assertEqual(sorted(self.fixture.bodies),list(range(228,477)))

    def test_sufficient_tail_stays_on_the_ordinary_grouped_path(self):
        self.pause(17,success=False)
        self.body.upload_blob.assert_not_called()
        self.assertEqual(len(self.work["downloaded"]),17)

    def test_fewer_than_eight_messages_cannot_create_a_buffer(self):
        self.pause(7,success=False)
        self.body.upload_blob.assert_not_called()
        self.assertEqual(len(self.work["downloaded"]),7)

    def test_incomplete_content_never_qualifies_for_a_soft_pause_buffer(self):
        self.fixture.bad_body=231
        self.pause(success=False)
        self.body.upload_blob.assert_not_called()
        self.assertEqual(self.work["downloaded"]["231"],"IncompleteRevision")

    def test_an_expired_initial_listing_does_not_change_the_fresh_checks_on_resume(self):
        self.fixture.clock+=300
        self.pause(136,initial=29)
        resumed=self.restart()
        self.assertEqual(download(resumed),0)
        self.assertEqual(self.requests,87)
        self.assertEqual(len(self.fixture.bodies),249)
        self.assertEqual(resumed.progress["package"]["downloadcheck"]["matched"],249)

    def test_short_tail_keeps_normal_staging(self):
        self.pause(186,success=False)
        self.body.upload_blob.assert_not_called()
        self.assertEqual(len(self.work["downloaded"]),186)
        self.assertEqual(self.work["downloadcheck"]["matched"],186)

    def test_second_pause_cannot_repeat_the_private_write(self):
        self.pause()
        self.package=self.restart()
        self.package.buffer_lanes=1
        self.work=self.package.progress["package"]
        self.pause(96,success=False)
        self.body.upload_blob.assert_called_once()
        self.assertEqual(len(self.work["downloaded"]),96)
        self.assertEqual(self.work["transfers"]["carried"],76)
