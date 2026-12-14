from copy import deepcopy
from io import BytesIO
from urllib.error import HTTPError
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import pipeline_buffer as buffer
import pipeline_steps as steps
import pipeline_store as store
from library_job import LibraryJob
from library_package import initialize
from section_lock import refusal
from test_library_copy import Blobs
from trial_import import Trial, TrialError


class SectionTests(TestCase):
    def setUp(self):
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",sync="current",
                   sourcetenant="source",desttenant="target",sourcedrive="src",destdrive="dst",
                   versionmode="current",kind="library")
        job=self.job=LibraryJob(state,Blobs(),Mock())
        job.guard=Mock(pressure=None)
        job.checkpoint=Mock()
        job.transfer_limits=dict(trustImport=True)
        self.source=Mock(pressure=None)
        self.source.metadata.return_value={"eTag":"source"}
        job.source=Mock(return_value=self.source)
        job.optional_item=Mock(return_value=None)
        job.revalidate=Mock(return_value=True)
        self.row=dict(id="id",path="book/section.ONE",etag="source",versions=[dict(bytes=200)])
        self.local=local=dict(inline=True,sync=dict(mode="current",timing={}),folders={"book":{"id":"final"}},
                              warnings={},outcomes={},batch=dict(documents=[self.row]))
        initialize(job,local,[self.row])
        work=local["package"]
        self.outcome=local["outcomes"]["id"]
        member=self.outcome["import"]
        member.update(phase="verified",destinationetag="before",stagedid="new",cleaned="yes")
        work["import"]=dict(member,job=work["child"],cleaned="yes",importid="accepted")
        self.data=dict(step="verify",key=work["child"],terminalObservedAt=30,serviceClock={"JobEnd":"ack"},
                       local=local)
        Trial(member,job.blobs,job.credential).report("intent.json",
            dict(name="section.ONE",driveId="dst",folderId="private",target={"fileId":"wanted"}))
        self.staged=dict(id="new",eTag="before",cTag="same",file={},size=200,
                         sharepointIds=dict(listItemUniqueId="wanted"))
        self.moves=[]
        self.error=TrialError("HTTP423")
        def request(operation,url,body=None,**options):
            if operation=="read-staged-file":
                self.assertIn("/items/private:/section.ONE",url)
                return self.staged
            if operation=="publish-new-file":
                self.assertIn("conflictBehavior=fail",url)
                self.assertEqual(options,dict(method="PATCH",etag="before"))
                self.moves.append(body)
                if self.error:
                    raise self.error
                moved=dict(self.staged,name="section.ONE",eTag="after",parentReference=dict(id="final",driveId="dst"))
                job.optional_item.return_value=moved
                return moved
            if operation=="staging-folder-etag":
                return {"eTag":"empty"}
            if operation=="staging-folder-contents":
                return {"value":[]}
            self.assertEqual(operation,"remove-empty-staging-folder")
            return {}
        job.request=Mock(side_effect=request)

    def deliver(self,now):
        with patch("pipeline_steps.time",return_value=now),patch("library_job.time.time",return_value=now), \
                patch("library_package.Package.submit",side_effect=AssertionError), \
                patch("library_package.Package.read_back",side_effect=AssertionError):
            result=steps.advance(self.job,self.data,Mock())
        self.assertNotIn("section_delivery",vars(self.job))
        return result

    def imported(self):
        self.data.update(step="status",submittedAt=10)
        self.local["package"]["import"].update(phase="imported",cleaned="")
        self.outcome["import"]=dict(self.outcome["import"],phase="preparing")

    def test_terminal_section_counters_reuse_the_normal_status_poll(self):
        self.imported()
        uid=str(uuid4())
        self.data["serviceClock"]={}
        self.data.pop("terminalObservedAt")
        self.local["package"]["import"].update(phase="submitted",importid=uid)
        end=dict(Event="JobEnd",JobId=uid,Time="12/14/2026 10:11:12.123",
                 BytesProcessed="200",FilesCreated="1",Message="private",FileName="secret")
        with patch("library_package.Package.request",return_value=dict(Logs=[end])) as read, \
                patch("pipeline_steps.time",return_value=40):
            self.assertEqual(steps.advance(self.job,self.data,Mock()),("readback",330))
        read.assert_called_once()
        self.assertEqual(read.call_args.args[0],"migration-progress")
        report=self.data["serviceReport"]
        self.assertEqual(report["sectionBytes"],200)
        self.assertEqual(report["sectionFiles"],1)
        self.assertEqual(set(report),{"event","received","stamp","sectionBytes","sectionFiles"})
        self.assertEqual(self.local["package"]["import"]["phase"],"imported")
        self.assertNotIn("outcome",self.outcome)
        self.assertFalse(self.moves)

    def test_only_bounded_numeric_counters_from_this_terminal_event(self):
        from import_clock import observe
        uid=str(uuid4())
        end=dict(Event="JobEnd",JobId=uid,Time="12/14/2026 10:11:12.123",BytesProcessed="20",FilesCreated="1")
        for enabled,event in ((False,end),(True,dict(end,JobId=str(uuid4()))),(True,dict(end,Event="JobProgress")),
                (True,dict(end,Time="bad")),(True,dict(end,BytesProcessed=True,FilesCreated=-1)),
                (True,dict(end,BytesProcessed="private",FilesCreated="")),
                (True,dict(end,BytesProcessed=10**10,FilesCreated="250"))):
            report={}
            observe({},uid,[event],report=report,section=enabled)
            self.assertNotIn("sectionBytes",report)
            self.assertNotIn("sectionFiles",report)
        report={}
        observe({},uid,[dict(end,BytesProcessed="0",FilesCreated=0),end],report=report,section=True)
        self.assertEqual((report["sectionBytes"],report["sectionFiles"]),(0,0))

    def test_initial_wait_is_anchored_to_the_original_terminal_observation(self):
        self.imported()
        self.assertEqual(self.deliver(40),("readback",320))
        self.assertEqual(self.deliver(110),("readback",250))
        self.data.update(step="readback")
        self.assertFalse(buffer.readback_ready(self.data,359))
        self.assertTrue(buffer.readback_ready(self.data,360))
        self.data.update(step="verify")
        self.assertEqual(self.deliver(359),("readback",1))
        self.job.request.assert_not_called()
        self.assertNotIn("publishing",self.outcome)
        self.assertNotIn("sectionLock",self.data)

    def test_no_initial_wait_for_unrelated_or_unproven_imports(self):
        self.imported()
        work=self.local["package"]
        for obj,change in ((self.row,dict(path="book/index.onetoc2")),(self.row,dict(path="book/other.txt")),
                (self.job.state,dict(sync="history")),(work,dict(historyStaging=True)),
                (work["import"],dict(trustImport=False)),(work["import"],dict(importid="")),
                (work["import"],dict(partial=True)),(self.data["serviceClock"],dict(ambiguous=True)),
                (self.outcome,dict(previous=dict(id="old"))),(self.outcome,dict(publishing=True)),
                (self.outcome,dict(outcome="failed")),(self.data,dict(terminalObservedAt=0))):
            with self.subTest(change=change),patch.dict(obj,change):
                self.assertEqual(self.deliver(40),("readback",0))
                self.assertNotIn("sectionReadyAt",self.data)
        self.assertEqual(self.deliver(460),("readback",0))
        self.assertNotIn("sectionReadyAt",self.data)

    def test_checked_out_or_flagged_section_never_gets_a_first_move(self):
        for change,reason in ((dict(malware={}),"StagedSectionFlagged"),
                              (dict(publication=dict(level="checkout")),"StagedSectionCheckedOut")):
            with self.subTest(change=change),patch.dict(self.staged,change),patch.dict(self.outcome):
                self.assertEqual(self.deliver(100),("done",0))
                self.assertIn("publication,malware",self.job.request.call_args.args[1])
                self.assertEqual(self.outcome["reason"],reason)
        self.assertEqual(self.moves,[])

    def test_wait_keeps_import_and_fresh_reads_before_a_confirmed_move(self):
        self.error=TrialError("HTTP423","130")
        self.assertEqual(self.deliver(100),("readback",130))
        self.assertNotIn("outcome",self.outcome)
        self.assertEqual(self.deliver(211),("readback",19))
        self.assertEqual(len(self.moves),1)
        self.error=None
        self.assertEqual(self.deliver(230),("done",0))
        self.assertEqual(self.outcome["outcome"],"created")
        self.assertEqual(self.outcome["contentverified"],"metadata")
        self.assertEqual(self.source.metadata.call_count,2)
        self.assertEqual(self.job.optional_item.call_count,3)
        self.assertEqual(self.moves,[dict(name="section.ONE",parentReference={"id":"final"})]*2)
        self.assertEqual(self.data["sectionLock"]["count"],1)

    def test_bounded_and_no_replay_after_failure(self):
        self.assertEqual(self.deliver(100),("readback",90))
        self.assertEqual(self.deliver(190),("readback",240))
        self.assertEqual(self.deliver(430),("done",0))
        self.assertEqual(self.outcome["reason"],"HTTP423")
        self.assertEqual(self.outcome["failureStage"],"publish-new-file")
        self.assertEqual(self.deliver(600),("done",0))
        self.assertEqual(len(self.moves),3)

    def test_graph_refusal_discards_response_text_and_unrecognized_fields(self):
        body=b'{"error":{"code":"LOCKED","message":"private","innerError":{"code":"lockOwnerMismatch","innererror":{"code":"private"}}}}'
        self.assertEqual(refusal(BytesIO(body)),"lockOwnerMismatch")
        for value in (b"{}",b'{"error":{"code":"private"}}',b'{"error":null}',b"x"*10000):
            self.assertEqual(refusal(BytesIO(value)),"unknown")
        # Use the actual HTTP error wrapper on a synthetic destination.
        self.job.section_delivery=self.data
        self.job.http=Mock()
        self.job.credential.get_token.return_value.token="local-placeholder"
        self.job.http.open.side_effect=HTTPError("https://graph.microsoft.com",423,"private",{},BytesIO(body))
        with patch.dict("os.environ",SOURCE_TENANT_ID="source",DESTINATION_TENANT_ID="target"), \
                self.assertRaises(TrialError) as caught:
            Trial.request(self.job,"publish-new-file","https://graph.microsoft.com/v1.0/drives/dst/items/id",
                          {},method="PATCH",etag="before")
        del self.job.section_delivery
        self.error=caught.exception
        self.assertEqual(self.error.lock_code,"lockOwnerMismatch")
        self.assertEqual(self.deliver(100),("done",0))
        self.assertNotIn("sectionLock",self.data)
        self.assertEqual(self.data["sectionRefusal"],"lockOwnerMismatch")
        self.assertEqual(self.outcome["reason"],"HTTP423")

    def test_checked_out_or_flagged_section_never_gets_a_second_move(self):
        self.assertEqual(self.deliver(100),("readback",90))
        original=deepcopy(self.data)
        for change,reason in ((dict(malware={}),"StagedSectionFlagged"),
                              (dict(publication=dict(level="checkout")),"StagedSectionCheckedOut"),
                              (dict(publication=dict(checkedOutBy={"id":"private"})),"StagedSectionCheckedOut")):
            with self.subTest(change=change),patch.dict(self.staged,change):
                self.data=deepcopy(original)
                self.assertEqual(self.deliver(190),("done",0))
                self.assertIn("publication,malware",self.job.request.call_args.args[1])
                self.assertEqual(self.data["local"]["outcomes"]["id"]["reason"],reason)
                self.assertNotIn("checkedOutBy",str(self.data))
        self.assertEqual(len(self.moves),1)

    def test_changed_evidence_blocks_a_second_mutation(self):
        self.assertEqual(self.deliver(100),("readback",90))
        original=deepcopy(self.data)
        for change in (dict(eTag="other"),dict(cTag="other"),dict(size=201),dict(id="other")):
            with self.subTest(change=change),patch.dict(self.staged,change):
                self.data=deepcopy(original)
                self.assertEqual(self.deliver(190),("done",0))
                self.assertEqual(self.data["local"]["outcomes"]["id"]["reason"],"VerifiedStagingChanged")
        self.job.revalidate.assert_not_called()
        self.data=deepcopy(original)
        self.job.optional_item.return_value=dict(id="other",sharepointIds=dict(listItemUniqueId="occupied"))
        self.assertEqual(self.deliver(190),("done",0))
        self.assertEqual(self.data["local"]["outcomes"]["id"]["outcome"],"conflicted")
        self.data=deepcopy(original)
        self.source.metadata.return_value={"eTag":"changed"}
        self.assertEqual(self.deliver(190),("done",0))
        self.assertEqual(self.data["local"]["outcomes"]["id"]["reason"],"SourceChangedSincePreview")
        self.assertEqual(len(self.moves),1)

    def test_no_deferral_on_unproven_import_or_an_unrelated_error(self):
        original=deepcopy(self.data)
        for cause in ("missing","prior","unbounded","read","conflict","ordinary","ambiguous"):
            self.data=deepcopy(original)
            local=self.data["local"]
            outcome=local["outcomes"]["id"]
            self.error=TrialError("HTTP423","901" if cause=="unbounded" else "")
            if cause=="missing":
                self.data.pop("terminalObservedAt")
            if cause=="prior":
                outcome["publishing"]=True
            if cause=="conflict":
                self.error=TrialError("HTTP412")
            if cause=="ordinary":
                local["batch"]["documents"][0]["path"]="book/file.txt"
            if cause=="ambiguous":
                self.data["serviceClock"]["ambiguous"]=True
            with self.subTest(cause=cause),patch.object(self.job,"request",
                    Mock(side_effect=self.error) if cause=="read" else self.job.request):
                self.assertEqual(self.deliver(100),("done",0))
                self.assertNotIn("sectionLock",self.data)
                self.assertEqual(outcome["outcome"],"conflicted" if cause=="conflict" else "failed")

    @patch("test_library_copy.Blob.acquire_lease",create=True,new=Mock())
    def test_waiting_section_takes_no_verification_slot(self):
        self.assertEqual(self.deliver(100),("readback",90))
        self.data.update(step="readback",due=190)
        peer=dict(step="readback",key=str(uuid4()),local={"package":{"import":{"phase":"imported"}}},due=0)
        pending=[self.data,peer]
        for data in pending:
            store.record(self.job.blobs,self.job.job,data["key"]).upload_blob(store.encoded(data))
        with patch("pipeline_buffer.time",return_value=180):
            buffer.release(self.job,pending,1,1)
        self.assertEqual([d["step"] for d in pending],["readback","verify"])
        with patch("pipeline_buffer.time",return_value=190):
            buffer.release(self.job,[self.data],1,1)
        self.assertEqual(self.data["step"],"verify")
