from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from azure.core.exceptions import ResourceNotFoundError
import history_exclusions
import library_sync as sync
import pipeline_buffer
from library_job import LibraryJob
import pipeline_parent as parent
from pipeline_window import roll_window, settling_sections, transferable
from test_library_copy import Blobs


class RollingWindowTests(TestCase):
    def setUp(self):
        state=dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",sync="current",
                   sourcetenant="source",desttenant="target",sourcedrive="src",destdrive="dst",
                   sourcesite="site",destsite="target",versionmode="current",kind="library")
        self.job=LibraryJob(state,Blobs(),Mock())
        self.job.guard=Mock()
        cursor=sync.start(self.job)
        cursor.update(review=dict(next=0,pages=[],notes=0),fieldwarnings=0)
        rows=[dict(id=str(n),etag="tag",path=f"books/team/{n}.txt",workid=f"0/{n}") for n in range(6500)]
        rows[0]["path"]="books/team/sample.one"
        results={str(i):dict(outcome="created",written=10,contentverified="metadata",
                             **{"import":dict(cleaned="yes",phase="verified")}) for i in range(4100)}
        for i in range(10):
            results[str(i)]={"outcome":"failed","reason":"IncompleteRevision",
                             "import":dict(phase="preparing",job=str(uuid4()))}
        results["10"]=dict(outcome="conflicted",reason="DestinationChangedBeforePublish",publishing=True)
        results["11"]=dict(outcome="skipped")
        folders={"":dict(id="root",created=False),"books":dict(id="books",created=True),
                 "books/team":dict(id="team",created=True),"closed":dict(id="old",created=True)}
        self.progress=dict(sync=cursor,inline=True,folders=folders,outcomes=results,refillblocked=True,
             warnings={"field":{"attribute":"color"},"other":"blocked"},
             pipeline=[dict(ids=["4100","4101"],child=str(uuid4())),dict(ids=["6470"],child=str(uuid4()))],
             batch=dict(documents=rows,folders=[dict(path="books/team"),dict(path="closed")],processed=2,
                        removed=[],next=cursor["link"]+"?page=2",seals=8,ahead=29))

    def idle_sections(self):
        self.job.transfer_limits=dict(trustImport=True)
        self.progress["batch"]["processed"]=0
        self.progress["pipeline"][0]["ids"]=["4100"]
        pending=[]
        for group in self.progress["pipeline"]:
            key=group["ids"][0]
            row=self.progress["batch"]["documents"][int(key)]
            row.update(path=f"books/team/{key}.one",versions=[dict(bytes=200)])
            work=dict(ids=[key])
            work["import"]=dict(phase="imported",trustImport=True,versionmode="current",importid=str(uuid4()))
            local=dict(package=work,batch=dict(documents=[row]),inline=True,
                       outcomes={key:{"import":dict(phase="preparing",trustImport=True)}})
            pending.append(dict(key=group["child"],step="readback",local=local,serviceClock=dict(JobEnd=69),
                                sectionReadyAt=400,due=400,submittedAt=50,terminalObservedAt=70))
        return pending

    @patch("pipeline_parent.time",return_value=100)
    @patch("pipeline_parent.monotonic",return_value=10)
    def test_section_wait_can_finish_folders_without_advancing_a_single_assignment(self,*_):
        pending=self.idle_sections()
        p=self.progress
        saved=deepcopy(pending)
        before=deepcopy(p["sync"])
        def finish_one(job,progress,deadline,save):
            self.assertIs(job,self.job)
            self.assertLessEqual(deadline,16)
            progress["batch"]["processed"]+=1
            job.checkpoint(progress)
        with patch("library_sync.apply_folders",side_effect=finish_one) as apply:
            for i in range(2):
                self.job.pipeline_continue=self.job.continue_ready=False
                self.assertFalse(transferable(p))
                parent.folder_slice(self.job,p,pending,20)
                self.assertTrue(self.job.pipeline_continue and self.job.continue_ready)
            self.assertEqual(apply.call_count,2)
        self.assertEqual(self.job.progress()["sync"],before)
        self.assertTrue(transferable(self.job.progress()))
        self.assertEqual(pending,saved)
        roll_window(self.job,self.job.progress(),sync.close_results)
        self.assertEqual(self.job.progress()["pipeline"],p["pipeline"])
        self.assertEqual(self.job.progress()["sync"]["page"],1)

    def test_idle_folder_pass_requires_the_exact_initial_delay_and_an_eligible_window(self):
        pending=self.idle_sections()
        data=pending[-1]
        p=self.progress
        self.assertTrue(settling_sections(self.job,p,pending,370))
        self.assertFalse(settling_sections(self.job,p,pending,371))
        self.assertFalse(settling_sections(self.job,p,pending[:-1],100))
        for changes in (dict(step="prepared"),dict(key="other"),dict(sectionLock=dict(count=1)),
                        dict(due=100),dict(due=470),dict(sectionReadyAt=390),dict(sectionReadyAt=0),dict(attempts=1),
                        dict(error="unknown"),dict(limited="HTTP429"),dict(serviceClock={"ambiguous":True})):
            with patch.dict(data,changes):
                self.assertFalse(settling_sections(self.job,p,pending,100),changes)
        for record,change in ((self.job.transfer_limits,dict(trustImport=False)),
                              (p["batch"],dict(seals=2)),(p["batch"],dict(removed=["old"])),
                              (p["batch"],dict(aheadreason="overlap")),
                              (p["outcomes"]["8"],dict(retrying=True)),
                              (data["local"]["package"]["import"],dict(phase="submitted")),
                              (data["local"]["batch"]["documents"][0],dict(path="alias.onetoc2"))):
            with patch.dict(record,change):
                self.assertFalse(settling_sections(self.job,p,pending,100),change)

    @patch("pipeline_parent.time",return_value=100)
    def test_only_durable_unpaused_folder_progress_requests_another_pass(self,*_):
        pending=self.idle_sections()
        def pause(job,progress,*args):
            progress["batch"]["processed"]+=1
            job.destination_paused=True
        with patch("library_sync.apply_folders",return_value=False):
            parent.folder_slice(self.job,self.progress,pending,20)
        with patch("library_sync.apply_folders",side_effect=pause):
            parent.folder_slice(self.job,self.progress,pending,20)
        self.assertNotIn("pipeline_continue",vars(self.job))
        self.assertNotIn("continue_ready",vars(self.job))

    def test_roll_preserves_totals_links_assignments_and_history_exclusions_after_crash(self):
        job,p=self.job,self.progress
        pipeline_buffer.compact(job,p)
        job.checkpoint(p)
        save=Mock()
        sync.report(save,p)
        before=save.call_args.kwargs
        with patch.object(job,"checkpoint",side_effect=TimeoutError),self.assertRaises(TimeoutError):
            roll_window(job,job.progress(),sync.close_results)
        self.assertEqual(job.progress()["sync"]["page"],0)
        roll_window(job,job.progress(),sync.close_results)
        saved=job.progress()
        self.assertFalse(transferable(saved))
        page=job.saved("sync/results/0.json")
        self.assertEqual(page["documents"],p["batch"]["documents"][:4100])
        self.assertEqual(page["folders"],p["batch"]["folders"])
        self.assertEqual(page["warnings"],p["warnings"])
        self.assertEqual(page["outcomes"]["13"]["import"]["phase"],"verified")
        self.assertEqual(saved["pipeline"],p["pipeline"])
        self.assertEqual(saved["batch"]["documents"],p["batch"]["documents"][4100:])
        self.assertEqual(saved["batch"]["firstPage"],0)
        self.assertEqual(saved["batch"]["next"],p["batch"]["next"])
        self.assertEqual(saved["sync"]["link"],p["sync"]["link"])
        self.assertEqual(saved["sync"]["rollingWindows"],1)
        self.assertEqual(saved["sync"]["review"],dict(next=1,pages=[0],notes=1))
        self.assertEqual(saved["sync"]["writtenbytes"],40880)
        self.assertEqual(saved["sync"]["metadatabytes"],40880)
        self.assertEqual(saved["folders"],{"":p["folders"][""],"books":p["folders"]["books"],
                                           "books/team":dict(id="team",created=False)})
        self.assertNotIn("refillblocked",saved)
        self.assertEqual(saved["outcomes"],{})
        self.assertEqual(saved["warnings"],{})
        for n in range(10):
            child=page["outcomes"][str(n)]["import"]["job"]
            self.assertEqual(job.saved("retained/"+child),dict(child=child))
        exclusions=dict(next=0,items={})
        history_exclusions.collect(exclusions,page)
        self.assertEqual(set(exclusions["items"]),{str(i) for i in range(11)})
        self.assertEqual(saved["sync"]["closedIds"],dict.fromkeys(exclusions["items"],True))
        sync.report(save,saved)
        for key in (*sync.COUNTS,"scannedfolders","warnings","fieldwarnings","scanned","writtenbytes",
                    "notebookfailed","sampled","metadataonly","metadatabytes"):
            self.assertEqual(before[key],save.call_args.kwargs[key],key)
        with self.assertRaises(ResourceNotFoundError):
            sync.cursor_blob(job).download_blob()

    def test_roll_keeps_the_open_window_lower_bound_across_seals(self):
        for origin,expected in ((None,4),(1,1)):
            p=deepcopy(self.progress)
            p["sync"]["page"]=12
            if origin is not None:
                p["batch"]["firstPage"]=origin
            with patch.object(self.job,"checkpoint"):
                roll_window(self.job,p,Mock())
            self.assertEqual(p["batch"]["firstPage"],expected)

    def test_unsettled_or_ambiguous_window_must_drain(self):
        p=self.progress
        batch=p["batch"]
        row=batch["documents"][6300]
        old=p["outcomes"]["100"]
        self.assertTrue(transferable(p))
        for record,change in ((p,dict(package={})),(p,dict(adopted={})),(p["sync"],dict(mode="history")),
                              (p,dict(pipeline=[])),(batch,dict(seals=7)),(batch,dict(removed=["deleted"])),
                              (batch,dict(processed=1)),(batch,dict(aheadreason="overlap")),(batch,dict(end="end")),
                              (row,dict(id="2")),(row,dict(serial=True)),(row,dict(priorpage=0)),
                              (p["pipeline"][1],dict(ids=["1"])),(p["pipeline"][1],dict(ids=["4100"])),
                              (old,dict(previous=dict(parked=True))),(old,dict(retrying="failed")),
                              (old,dict(outcome="indeterminate")),(old,dict(outcome="updated")),
                              (old["import"],dict(phase="submitted")),(old["import"],dict(cleaned="no"))):
            with patch.dict(record,change):
                self.assertFalse(transferable(p),change)
        with patch.dict(batch,seals=3),patch.dict(p,warnings={str(i):{} for i in range(4001)}):
            self.assertTrue(transferable(p))
        with patch.dict(self.job.state,sync="changes"):
            roll_window(self.job,p,sync.close_results)
            self.job.guard.assert_not_called()

    def test_retention_failure_never_commits_partial_totals(self):
        self.job.checkpoint(self.progress)
        with patch("library_document.retain",side_effect=TimeoutError),self.assertRaises(TimeoutError):
            roll_window(self.job,self.job.progress(),sync.close_results)
        saved=self.job.progress()
        self.assertEqual(saved["sync"]["page"],0)
        self.assertEqual(saved["sync"]["created"],0)
        self.assertEqual(len(saved["outcomes"]),4100)
        roll_window(self.job,saved,sync.close_results)
        self.assertEqual(self.job.progress()["sync"]["page"],1)
