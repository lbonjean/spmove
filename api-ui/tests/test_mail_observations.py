import io
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from uuid import uuid4

from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceNotFoundError
import mail_observations as observations
from buffered_content import BufferedReader
from graph_metadata import Reader
from import_clock import mail_group
from library_job import LibraryJob
from library_package import Package, initialize
from pipeline_steps import download
from source_inventory import SourceGraph
from test_library_copy import Blobs
from document_import import ImportFailure, verify_before_dispatch


@patch.dict(os.environ, SOURCE_TENANT_ID="tenant")
class MailObservationTests(TestCase):
    def setUp(self):
        state = dict(job=str(uuid4()), kind="library", site="https://target.sharepoint.com/sites/test",
                     sync="current", versionmode="current", sourcesite="source.sharepoint.com,group,site",
                     sourcedrive="src", destdrive="dst", destsite="dest", sourcetenant="tenant",
                     desttenant="tenant2", submitter="operator", sourceclient="reader", destclient="writer")
        self.blobs = Blobs()
        self.owner = LibraryJob(state, self.blobs, Mock())
        self.owner.guard = Mock(pressure=None)
        self.owner.transfer_limits = dict(trustImport=True)
        source = self.owner._source = SourceGraph.__new__(SourceGraph)
        source.side, source.token = "source", "synthetic-bearer"
        source._validated_drive = state["sourcesite"], "src"
        self.blob = self.blobs.get_blob_client("content", state["job"] + "/mail-listing.bin")
        self.blob.upload_blob = Mock(wraps=self.blob.upload_blob)

        def retrieve(**options):
            if self.blob.data is None:
                raise ResourceNotFoundError()
            return SimpleNamespace(readall=lambda: self.blob.data, properties=SimpleNamespace(etag=self.blob.etag))

        self.blob.download_blob = Mock(side_effect=retrieve)
        self.facet = dict(level="published", versionId="1.0")
        self.revision = dict(lastModifiedBy=dict(user=dict(id="example-author", displayName="sensitive")),
                             lastModifiedDateTime="2026-01-02T03:04:05Z", size=3)
        self.items = [dict(self.revision, id=str(n), eTag="tag-"+str(n), name=f"private-{n}.eml",
                           parentReference=dict(id="folder", driveId="src"), file={}, publication=self.facet,
                           **{"@microsoft.graph.downloadUrl": "signed-location"}) for n in range(500)]
        self.reads, self.versions, self.singles, self.bodies = [], [], [], []
        self.direct = {}
        self.bad_body = None
        self.clock = 1000
        for context in (patch("mail_observations.time", side_effect=lambda: self.clock),
                        patch.object(Reader, "metadata", side_effect=self.metadata),
                        patch.object(BufferedReader, "receive", side_effect=self.receive)):
            context.start()
            self.addCleanup(context.stop)

    def metadata(self, url, *, page_totals=None):
        if "/children?" in url:
            self.reads.append(url)
            self.assertIsNotNone(page_totals)
            if "page=2" in url:
                return {"value": self.items[250:]}
            return {"value": self.items[:250], "@odata.nextLink": url.split("?")[0]+"?page=2"}
        index = int(url.split("/items/")[1].split("/")[0].split("?")[0])
        self.assertIsNone(page_totals)
        if url.endswith("/versions"):
            self.versions.append(index)
            return dict(value=[dict(self.direct.get(index, self.revision), id="1.0")])
        self.singles.append(index)
        return self.items[index]

    def receive(self, host, path, size):
        self.assertEqual(host, "graph.microsoft.com")
        key = int(path.split("/items/")[1].split("/")[0])
        self.bodies.append(key)
        return io.BytesIO(b"X" if key == self.bad_body else b"ABC")

    def package(self, start=0, size=228):
        rows = [dict(id=str(i), etag=f"tag-{i}", path=f"dir/private-{i}.eml", versions=[dict(bytes=3)],
                     workid=f"0/{i}", deltaparent="folder", parentcount=12500) for i in range(start, start+size)]
        progress = dict(batch=dict(documents=rows), outcomes={}, sync=dict(mode="current"))
        initialize(self.owner, progress, rows)
        work = progress["package"]
        work["import"] = dict(progress["outcomes"][str(start)]["import"], job=work["child"])
        package = Package(work["import"], self.owner, progress)
        package.buffer_lanes = 3
        return package

    def warm(self):
        package = self.package()
        self.assertEqual(download(package), 0)
        self.assertEqual(len(self.reads), 4)
        self.assertEqual(package.progress["package"]["mailcheck"]["observed"], 500)
        self.assertEqual(len(self.blob.data), 104+500*64)
        self.assertFalse(self.blob.upload_blob.call_args.kwargs["overwrite"])
        for word in (b"signed-location", b"private-", b"example-author", b"tag-", b"synthetic-bearer",
                     b"2026-01", b"sensitive", b"operator", b"folder"):
            self.assertNotIn(word, self.blob.data)
        self.reads.clear()
        self.versions.clear()
        self.bodies.clear()
        return self.package(228)

    def check_smaller_peer(self, size):
        first = self.package(size=180)
        self.assertFalse(mail_group(first.progress))
        self.assertEqual(download(first), 0)
        self.assertEqual(first.progress["package"]["mailcheck"]["observed"], 500)
        self.versions.clear()
        self.reads.clear()
        peer = self.package(180, size)
        self.assertFalse(mail_group(peer.progress))
        self.assertEqual(download(peer), 0)
        self.assertEqual(sorted(self.versions), [180, 180+size//2, 179+size])
        self.assertEqual(len(self.reads), 2)
        work = peer.progress["package"]
        self.assertEqual(work["mailcheck"], dict(shared=size, eligible=size, requests=0, matched=size-3))
        verify_before_dispatch(self.owner._source, peer.members, peer.progress)
        self.assertEqual(len(self.reads), 4)
        self.assertEqual(work["sourcecheck"]["matched"], size)
        self.assertEqual(self.blob.upload_blob.call_count, 1)

    def test_previous_minimum_mail_group_shares_only_the_first_observation(self):
        self.check_smaller_peer(180)

    def test_minimum_mail_group_keeps_pilots_and_live_checks(self):
        self.check_smaller_peer(128)

    def test_mail_group_just_below_clock_threshold_keeps_both_live_rechecks(self):
        self.check_smaller_peer(227)

    def test_under_128_buffered_mail_messages_never_read_the_optional_blob(self):
        package = self.package(size=127)
        self.assertEqual(download(package), 0)
        work = package.progress["package"]
        self.assertEqual(work["mailcheck"]["requests"], 2)
        self.assertNotIn("shared", work["mailcheck"])
        self.blob.download_blob.assert_not_called()
        self.blob.upload_blob.assert_not_called()

    def test_minimum_group_cannot_expand_the_source_page_budget(self):
        from download_check import published_versions
        package = self.package(size=128)
        rows = {r["id"]:r for r in package.progress["batch"]["documents"]}
        for row in rows.values():
            row["parentcount"] = 16*999+1
        self.assertFalse(published_versions(package,Reader(self.owner.source()),rows,set(rows),Mock()))
        self.assertFalse(self.reads)
        self.blob.download_blob.assert_not_called()
        self.blob.upload_blob.assert_not_called()

    def test_completed_observation_can_save_private_evidence_during_an_advisory(self):
        from copy_pressure import Pressure
        package = self.warm()
        self.clock += 210
        pressure = self.owner.guard.pressure = Pressure()
        pressure.low = True
        self.assertEqual(download(package),0)
        self.assertEqual(len(self.reads),2)
        self.assertEqual(self.blob.upload_blob.call_count,2)
        self.assertEqual(package.progress["package"]["mailcheck"]["refreshed"],500)
        self.assertTrue(pressure.low)

    def test_separate_already_staged_peer_cannot_extend_the_reused_scope(self):
        package = self.warm()
        self.clock += 172
        row=package.progress["batch"]["documents"][0]
        row.update(deltaparent="other",parentcount=1)
        side=package.members[0]
        inventory=dict(siteId=self.owner.state["sourcesite"],driveId="src",itemId=row["id"],
                       revisions=[dict(label="1.0",bytes=3,trustImport=True)])
        with patch("pipeline_steps.inventory",return_value=inventory) as ordinary, \
                patch.object(side,"stage_private") as stage:
            self.assertEqual(download(package),0)
        stage.assert_called_once()
        ordinary.assert_called_once()
        self.assertEqual(len(self.reads),2)
        self.assertEqual(sorted(self.versions),[229,342,455])
        self.assertEqual(len(self.bodies),227)
        self.assertEqual(self.blob.upload_blob.call_count,2)
        self.assertEqual(package.progress["package"]["mailcheck"]["refreshed"],500)
        self.assertEqual(package.progress["package"]["mailcheck"]["matched"],224)
        self.assertFalse(observations.Listing(package,"other").load({row["id"]:row}))

    def test_hard_backoff_after_staging_prevents_the_optional_write(self):
        from copy_pressure import Pressure
        package=self.warm()
        self.clock+=172
        pressure=self.owner.guard.pressure=Pressure()
        child=package.members[-1]
        stage=child.stage_private
        def pressure_after_write(*args,**kwargs):
            stage(*args,**kwargs)
            pressure.observe(429,{"Retry-After":"120"},"source-info")
        with patch.object(child,"stage_private",side_effect=pressure_after_write):
            self.assertEqual(download(package),0)
        self.assertEqual((pressure.status,pressure.delay),(429,120))
        self.assertEqual(self.blob.upload_blob.call_count,1)
        self.assertNotIn("refreshed",package.progress["package"]["mailcheck"])

    def test_later_group_rebuilds_from_the_live_second_observation_only(self):
        package = self.warm()
        etag = self.blob.etag
        self.clock += 150
        # A change outside this assignment must appear in the new listing.
        self.items[5]["eTag"] = "changed"
        def delayed(*args, **kwargs):
            self.clock = 1175
            return self.receive(*args, **kwargs)
        with patch.object(BufferedReader,"receive",side_effect=delayed):
            self.assertEqual(download(package),0)
        self.assertEqual(len(self.reads),2)
        self.assertIn(",folder,package", self.reads[0])
        self.assertEqual(sorted(self.versions),[228,342,455])
        self.assertEqual(len(self.bodies),228)
        self.assertEqual(package.progress["package"]["mailcheck"]["refreshed"],500)
        self.assertEqual(self.blob.upload_blob.call_count,2)
        options = self.blob.upload_blob.call_args.kwargs
        self.assertEqual((options["etag"],options["match_condition"]),(etag,MatchConditions.IfNotModified))
        self.assertEqual(int.from_bytes(self.blob.data[64:72],"big"),1175)
        for word in (b"signed-location", b"private-", b"example-author", b"tag-", b"changed", b"operator"):
            self.assertNotIn(word,self.blob.data)
        rows = {r["id"]:r for r in self.package().progress["batch"]["documents"]}
        self.clock = 1474
        self.assertFalse(observations.Listing(package,"folder").load(rows))
        rows["5"]["etag"] = "changed"
        self.assertEqual(len(observations.Listing(package,"folder").load(rows)),228)
        self.clock += 1
        self.assertFalse(observations.Listing(package,"folder").load(rows))
        verify_before_dispatch(self.owner._source, package.members, package.progress)
        self.assertEqual(len(self.reads),4)
        self.assertNotIn(",folder,package", self.reads[2])

    def test_disagreeing_pilot_on_second_observation_cannot_refresh(self):
        package = self.warm()
        self.clock += 155
        self.items[342]["lastModifiedDateTime"]="2026-01-03T03:04:05Z"
        self.assertEqual(download(package),0)
        self.assertEqual(self.blob.upload_blob.call_count,1)
        self.assertEqual(len(self.versions),3)
        self.assertEqual(len(self.reads),2)
        self.assertNotIn("refreshed",package.progress["package"]["mailcheck"])

    def test_duplicate_unrequested_post_observation_disables_refresh(self):
        package = self.warm()
        self.clock += 175
        self.items.append(self.items[16])
        self.assertEqual(download(package),0)
        self.assertEqual(self.blob.upload_blob.call_count,1)
        self.assertEqual(len(self.reads),2)

    def test_conditional_refresh_loss_keeps_the_complete_ordinary_result(self):
        package = self.warm()
        self.clock += 250
        before = self.blob.data
        self.blob.upload_blob.side_effect=AzureError("lost conditional write")
        self.assertEqual(download(package),0)
        self.assertEqual(len(self.reads),2)
        self.assertEqual(self.blob.upload_blob.call_count,2)
        self.assertEqual(self.blob.data,before)
        self.assertNotIn("refreshed",package.progress["package"]["mailcheck"])
        self.assertEqual(package.progress["package"]["mailcheck"]["matched"],225)

    def test_share_only_first_observation_and_keep_three_controls_and_both_later_checks(self):
        package = self.warm()
        self.clock += 299
        self.assertEqual(download(package), 0)
        self.assertEqual(len(self.reads), 2)
        self.assertEqual(sorted(self.versions), [228, 342, 455])
        self.assertEqual(sorted(self.bodies), list(range(228, 456)))
        self.assertEqual(self.singles, [])
        work = package.progress["package"]
        self.assertEqual(work["mailcheck"], dict(shared=228, eligible=228, requests=0, matched=225))
        verify_before_dispatch(self.owner._source, package.members, package.progress)
        self.assertEqual(len(self.reads), 4)
        self.assertEqual(work["sourcecheck"]["matched"], 228)
        self.assertEqual(self.blob.upload_blob.call_count, 1)
        self.assertNotIn("signed-location", json.dumps(work))
        for member in package.members:
            self.assertEqual(member.saved("inventory.json")["revisions"],
                             [dict(label="1.0", utc="2026-01-02T03:04:05+00:00", bytes=3,
                                   authorId="example-author", trustImport=True)])
        self.items[347]["eTag"] = "other"
        with self.assertRaisesRegex(ImportFailure, "SourceChangedSincePreview"):
            verify_before_dispatch(self.owner._source, package.members, package.progress)

    def test_missing_or_changed_live_projection_does_not_authorize_a_stale_revision(self):
        package = self.warm()
        self.clock += 190
        self.items[317]["eTag"] = "changed"
        self.items[319]["publication"] = dict(level="checkout", versionId="1.0")
        self.items[321]["lastModifiedDateTime"] = "2026-01-04T03:04:05Z"
        self.direct[321] = dict(self.revision, lastModifiedDateTime=self.items[321]["lastModifiedDateTime"])
        self.assertEqual(download(package), 0)
        self.assertEqual(sorted(self.versions), [228, 317, 319, 321, 342, 455])
        self.assertEqual(sorted(self.singles), [317, 319, 321])
        self.assertEqual(self.blob.upload_blob.call_count,1)
        self.assertEqual(package.progress["package"]["deferred"], {"317": "RevisionChanged"})
        child = package.members[317-228]
        self.assertIsNone(self.blobs.get_blob_client("jobs", child.job+"/inventory.json").data)
        self.assertIsNone(self.blobs.get_blob_client("content", child.job+"/"+child.job+"-revision-0.dat").data)
        current = package.members[321-228].saved("inventory.json")["revisions"][0]
        self.assertEqual(current["utc"], "2026-01-04T03:04:05+00:00")

    def test_changed_control_disables_all_projections_and_short_body_is_not_committed(self):
        package = self.warm()
        self.direct[342] = dict(self.revision, lastModifiedBy=dict(user=dict(id="changed")))
        self.bad_body = 310
        self.assertEqual(download(package), 0)
        self.assertEqual(sorted(self.versions), list(range(228,456)))
        self.assertEqual(package.progress["package"]["deferred"], {"310":"IncompleteRevision"})
        self.assertNotIn("matched", package.progress["package"]["mailcheck"])

    def test_short_buffered_read_never_yields_an_inventory(self):
        package = self.warm()
        self.bad_body = 310
        self.assertEqual(download(package), 0)
        self.assertEqual(package.progress["package"]["deferred"], {"310":"IncompleteRevision"})
        self.assertEqual(package.progress["package"]["mailcheck"]["matched"], 224)
        member = package.members[310-228]
        self.assertIsNone(self.blobs.get_blob_client("jobs", member.job+"/inventory.json").data)

    def test_expired_evidence_is_replaced_only_at_the_read_etag(self):
        package = self.warm()
        self.clock += 300
        old = self.blob.etag
        self.assertEqual(download(package), 0)
        self.assertEqual(len(self.reads), 4)
        self.assertEqual(self.blob.upload_blob.call_args.kwargs["etag"], old)
        self.assertEqual(self.blob.upload_blob.call_args.kwargs["match_condition"], MatchConditions.IfNotModified)

    def test_malformed_missing_unrelated_and_rebound_items_require_live_observations(self):
        package = self.warm()
        rows = {r["id"]:r for r in package.progress["batch"]["documents"]}
        before = self.blob.data
        for value in (b"", before[:-1], before+b"extra", before[:100]+b"z"*64+before[164:]):
            self.blob.data = value
            listing = observations.Listing(package, "folder")
            self.assertEqual(listing.load(rows), {})
            self.assertIsNone(listing.options)
        self.blob.data = before
        for field in observations.CONTEXT:
            with patch.dict(self.owner.state, {field:"unrelated"}):
                self.assertFalse(observations.Listing(package,"folder").load(rows))
        self.assertFalse(observations.Listing(package,"foreign").load(rows))
        for changes in (dict(etag="different"), dict(path="dir/different.eml"), dict(versions=[dict(bytes=9)])):
            with patch.dict(rows["347"], changes):
                self.assertFalse(observations.Listing(package,"folder").load(rows))
        self.blob.download_blob.side_effect = AzureError("offline")
        self.assertEqual(download(package), 0)
        self.assertEqual(len(self.reads), 4)
        self.assertEqual(self.blob.upload_blob.call_count, 1)

    def test_duplicate_unrequested_identity_disables_recording_and_write_race_is_optional(self):
        self.items.append(self.items[-1])
        self.assertEqual(download(self.package()), 0)
        self.blob.upload_blob.assert_not_called()
        self.items.pop()
        self.blob.upload_blob.side_effect = AzureError("write collision")
        self.assertEqual(download(self.package(228)), 0)
        self.blob.upload_blob.assert_called_once()

    def test_exclude_non_files_nonlocal_drafts_and_versions_without_author(self):
        self.items[11]["publication"] = dict(level="published", versionId="2.0")
        self.items[12].pop("file")
        self.items[13]["publication"] = dict(self.facet, checkedOutBy={"id":"other"})
        self.items[14]["parentReference"] = dict(id="other", driveId="src")
        self.items[15]["remoteItem"] = {}
        self.items[16]["folder"] = {}
        self.items[17]["deleted"] = {}
        self.items[18]["package"] = {}
        self.items[19]["lastModifiedBy"] = {}
        package = self.package()
        rows = {r["id"]:r for r in package.progress["batch"]["documents"]}
        listing = observations.Listing(package, "folder")
        self.assertFalse(listing.load(rows))
        listing.observe(dict(value=self.items))
        self.assertEqual(listing.save(), 491)
        self.assertFalse(observations.Listing(package, "folder").load(rows))
        self.assertEqual(len(observations.Listing(package, "folder").load(
            {k:v for k,v in rows.items() if not 11<=int(k)<=19})), 219)

    def test_incomplete_continuation_does_not_save(self):
        original = self.metadata
        def partial(url, **kwargs):
            page = original(url, **kwargs)
            if "/children?" in url and "page=2" in url:
                page["@odata.nextLink"] = "https://other.invalid"
            return page
        with patch.object(Reader, "metadata", side_effect=partial):
            self.assertEqual(download(self.package()), 0)
        self.blob.upload_blob.assert_not_called()
        self.assertEqual(len(self.versions), 228)

    def test_aborted_post_read_never_commits(self):
        original = self.metadata
        package = self.warm()
        self.clock += 170
        from copy_pressure import LocalBackoff
        def stop(url, **kwargs):
            if "/children?" in url:
                raise LocalBackoff("https://graph.microsoft.com", 503, "Backoff", {}, None)
            return original(url, **kwargs)
        with patch.object(Reader, "metadata", side_effect=stop), self.assertRaises(LocalBackoff):
            download(package)
        self.assertEqual(len(self.bodies), 228)
        self.assertEqual(self.blob.upload_blob.call_count,1)
        for child in package.members:
            self.assertIsNone(self.blobs.get_blob_client("jobs", child.job+"/inventory.json").data)
            self.assertIsNone(self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat").data)

    def refused_after_receipt(self, status=503, *, missing=False, unavailable=False):
        from copy_pressure import Pressure
        from pipeline_worker import retry
        package = self.warm()
        work = package.progress["package"]
        private = self.blobs.get_blob_client("content",package.job+"/paused-mail.dat")
        pressure = self.owner.guard.pressure = Pressure()
        pressure.downloading = True
        data = dict(step="download",key=package.job,local=package.progress)
        def stop(url, **kwargs):
            if "/children?" in url:
                self.assertEqual(len(self.bodies),228)
                pressure.observe(status,{"Retry-After":"121"},"source-info")
                raise HTTPError("https://graph.microsoft.com",status,"Busy",{},None)
            return self.metadata(url,**kwargs)
        def write(body,metadata,overwrite):
            self.assertEqual(data["due"],700)
            self.assertFalse(overwrite)
            self.assertEqual(body,b"ABC"*228)
            if unavailable:
                raise AzureError("offline")
            private.data = body
            props = SimpleNamespace(etag="v",metadata=metadata,size=len(body))
            private.download_blob = Mock(return_value=SimpleNamespace(
                properties=props,size=len(body),readall=lambda:body))
            return {"etag":"v"}
        private.upload_blob = Mock(side_effect=write)
        with patch.object(Reader,"metadata",side_effect=stop), self.assertRaises(HTTPError) as err:
            download(package)
        private.upload_blob.assert_not_called()
        if missing:
            package.members[-1].buffer.clear()
        with patch("pipeline_store.throttle",return_value=700) as pause:
            retry(self.owner,data,err.exception,pressure)
        pause.assert_called_once_with(self.owner,121)
        self.assertEqual((data["step"],data["due"],data["limited"]),("download",700,f"HTTP{status}"))
        self.assertNotIn("received_mail",vars(pressure))
        for field in ("fixture-token","signed-location","synthetic-bearer","/content","ABCABC"):
            self.assertNotIn(field,json.dumps(data))
        for child in package.members:
            self.assertIsNone(self.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)
            self.assertIsNone(self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat").data)
        self.owner.guard.pressure = Pressure()
        return Package(work["import"],self.owner,package.progress),private

    def test_metadata_503_after_complete_receipt_rechecks_before_staging_without_redownload(self):
        package,private = self.refused_after_receipt()
        work = package.progress["package"]
        self.assertEqual(work["pausedMailWrite"],228)
        private.upload_blob.assert_called_once()
        self.assertEqual(download(package),0)
        self.assertEqual(work["transfers"]["carried"],228)
        self.assertEqual(len(self.bodies),228)
        self.assertEqual(work["downloadcheck"]["matched"],228)
        self.assertEqual(len(self.reads),4)
        self.assertEqual(len(self.versions),6)
        self.assertNotIn("pausedMail",work)

    def test_remote_429_cannot_create_a_new_private_buffer(self):
        package,private = self.refused_after_receipt(429)
        private.upload_blob.assert_not_called()
        self.assertNotIn("pausedMail",package.progress["package"])

    def test_change_during_postcheck_pause_cannot_commit_the_old_payload(self):
        package,_ = self.refused_after_receipt()
        self.items[311]["eTag"] = "changed"
        self.assertEqual(download(package),0)
        self.assertEqual(package.progress["package"]["deferred"],{"311":"RevisionChanged"})
        child = package.members[311-228]
        self.assertIsNone(self.blobs.get_blob_client("jobs",child.job+"/inventory.json").data)
        self.assertIsNone(self.blobs.get_blob_client("content",child.job+"/"+child.job+"-revision-0.dat").data)

    def test_content_503_is_never_an_observation_failure(self):
        from copy_pressure import Pressure
        package = self.warm()
        pressure = self.owner.guard.pressure = Pressure()
        pressure.downloading = True
        package.buffer_lanes = 1
        def body(origin,path,size):
            if len(self.bodies)==32:
                pressure.observe(503,{},"source-content")
                raise HTTPError("https://graph.microsoft.com",503,"Busy",{},None)
            return self.receive(origin,path,size)
        with patch.object(BufferedReader,"receive",side_effect=body), self.assertRaises(HTTPError):
            download(package)
        self.assertNotIn("received_mail",vars(pressure))
        self.assertNotIn("pausedMail",package.progress["package"])

    def test_missing_body_disallows_the_entire_postcheck_buffer(self):
        package,private = self.refused_after_receipt(missing=True)
        private.upload_blob.assert_not_called()
        self.assertNotIn("pausedMail",package.progress["package"])

    def test_failed_private_write_preserves_the_original_pause_and_ordinary_download(self):
        package,private = self.refused_after_receipt(unavailable=True)
        self.assertEqual(package.progress["package"]["pausedMailWrite"],"unavailable")
        self.assertEqual(download(package),0)
        self.assertEqual(len(self.bodies),456)

    def test_selective_assignment_cannot_read_or_rebuild_a_whole_folder_fingerprint(self):
        package = self.package()
        rows = {r["id"]:r for r in package.progress["batch"]["documents"]}
        reader = Reader(self.owner.source())
        selection = dict(scopeformat="1",scopekey="a"*64,scopedigest="b"*64)
        for marker in (selection, *({k:v} for k,v in selection.items())):
            with patch.dict(self.owner.state,marker):
                self.assertIsNone(observations.eligible(package,reader,rows,"folder"))
        with patch.dict(self.owner.state,selection):
            self.assertEqual(download(package),0)
        self.assertEqual(len(self.reads),4)
        self.assertEqual(sorted(self.versions),[0,114,227])
        self.blob.download_blob.assert_not_called()
        self.blob.upload_blob.assert_not_called()

    def test_restricted_selection_and_held_work_never_read_the_optional_blob(self):
        package = self.package()
        rows = {r["id"]:r for r in package.progress["batch"]["documents"]}
        work = package.progress["package"]
        reader = Reader(self.owner.source())
        self.assertIsNotNone(observations.eligible(package,reader,rows,"folder"))
        for obj, change in ((self.owner.state, dict(limit="225")), (work, dict(pausedMail=True)),
                            (work, dict(downloaded={"0":"staged"})), (work, dict(historyStaging=True)),
                            (package.state, dict(trustImport=False)), (package.state, dict(versionmode="history")),
                            (package.state, dict(sync="history")), (rows["3"], dict(serial=True))):
            with patch.dict(obj, change):
                self.assertIsNone(observations.eligible(package,reader,rows,"folder"))
        self.blob.download_blob.assert_not_called()
