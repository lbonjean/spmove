from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from pipeline_buffer import capacity


class SectionCapacityTests(TestCase):
    def setUp(self):
        clock=patch("pipeline_buffer.time",return_value=1000)
        clock.start()
        self.addCleanup(clock.stop)
        self.job=SimpleNamespace(state=dict(sync="current"),transfer_limits=dict(upload=10,trustImport=True))
        self.cursor=dict(importwindow=dict(limit=6,success=2),verifywindow=dict(limit=3,success=2))
        self.row=dict(id="x",path="book/section.ONE",etag="tag",versions=[dict(bytes=200)])
        binding=dict(sync="current",versionmode="current",trustImport=True,sourceitem="x",sourceetag="tag")
        self.child=dict(binding,phase="mismatch",job="child",package="group",fields="bytes",differences="1",
                        stagedbytes="170",sectionversions="1",sectioninitialbytes="170")
        self.result=dict(child="child",outcome="failed",reason="mismatch",**{"import":self.child})
        self.state=dict(binding,job="group",phase="verified",cleaned="yes",importid="accepted")
        self.work=dict(ids=["x"],child="group",**{"import":self.state})
        self.report=dict(event="JobEnd",stamp="finished",firstSectionSeconds=0,sectionBytes=200,
                         sectionFiles=1,firstSectionBytes=200,firstSectionV1Bytes=200,
                         sectionErrors=0,sectionWarnings=1)
        self.clock=dict(JobEnd="finished",issue=True,notices={"warning+none":1})
        self.data=dict(step="done",key="group",submittedAt=520,terminalObservedAt=600,sectionReadyAt=930,
                       serviceClock=self.clock,serviceReport=self.report,
                       local=dict(package=self.work,inline=True,sync=dict(mode="current"),
                                  outcomes={"x":self.result},batch=dict(documents=[self.row])))

    def test_new_isolated_failure_holds_capacity_without_counting_a_success_or_retry(self):
        original=deepcopy(self.data)
        self.assertEqual(capacity(self.job,self.cursor,[self.data]),6)
        self.assertEqual(self.data,original)
        self.assertEqual(self.cursor["probeafter"],1060)
        self.assertEqual(self.cursor["verifywindow"],dict(limit=3,success=0))
        self.assertEqual(self.cursor["importwindow"],dict(limit=6,success=0))
        self.cursor["probeafter"]=1300
        self.job.transfer_limits["upload"]=3
        self.cursor["withheldDispatches"]={"other":{}}
        self.assertEqual(capacity(self.job,self.cursor,[self.data]),2)
        self.assertEqual(self.cursor["probeafter"],1300)

    def test_unrelated_failures_and_shared_pressure_still_reduce_both_limits(self):
        failed=deepcopy(self.data)
        failed["local"]["outcomes"]["x"]["reason"]="HTTP409"
        for states in ([failed,self.data],[self.data,failed]):
            cursor=deepcopy(self.cursor)
            self.assertEqual(capacity(self.job,cursor,states),5)
            self.assertEqual(cursor["probeafter"],1300)
        self.assertEqual(capacity(self.job,self.cursor,[self.data],shared_until=1050),1)
        self.assertEqual(self.cursor["probeafter"],1350)
        self.assertEqual(self.cursor["verifywindow"]["limit"],1)

    def test_no_exception_for_old_or_unproven_evidence_or_pauses(self):
        for target,change in ((self.data,dict(attempts=1)),(self.data,dict(pressurecounts={"verify-source-info-low":1})),
                (self.data,dict(key="other")),(self.data,dict(sectionLock=dict(count=1))),
                (self.data,dict(sectionReadyAt=940)),(self.data,dict(terminalObservedAt=800,sectionReadyAt=1130)),
                (self.data,dict(pollFault="HTTP500")),(self.work,dict(historyStaging=True)),
                (self.state,dict(sync="history")),(self.state,dict(trustImport=False)),(self.state,dict(partial=True)),
                (self.state,dict(importid="")),(self.clock,dict(ambiguous=True)),(self.clock,dict(notices={"error":1})),
                (self.row,dict(path="book/index.onetoc2")),(self.row,dict(versions=[dict(bytes=1)])),
                (self.report,dict(firstSectionV1Bytes=None)),(self.report,dict(firstSectionV1Bytes=199)),
                (self.report,dict(firstSectionSeconds=30)),(self.report,dict(firstSectionBytes=170)),
                (self.report,dict(sectionFiles=True)),(self.report,dict(sectionBytes=170)),(self.report,dict(retries=1)),
                (self.report,dict(sectionErrors=None)),(self.report,dict(sectionErrors=False)),
                (self.report,dict(sectionErrors=1)),(self.report,dict(sectionWarnings=2)),
                (self.report,dict(sectionWarnings=None)),(self.report,dict(sectionWarnings=0)),
                (self.report,dict(stamp="other")),(self.child,dict(sourceetag="other")),(self.child,dict(fields="missingETag")),
                (self.child,dict(sectionversions="2")),(self.child,dict(stagedbytes="0",sectioninitialbytes="0")),
                (self.child,dict(stagedbytes="200",sectioninitialbytes="200")),(self.child,dict(sectioninitialbytes="169")),
                (self.child,dict(sectioninitialbytes="bad",stagedbytes="bad")),(self.child,dict(package="other")),
                (self.result,dict(publishing=True)),(self.result,dict(previous={})),(self.result,dict(written=0)),
                (vars(self.job),dict(download_paused=True)),(vars(self.job),dict(destination_paused=True))):
            with self.subTest(change=change),patch.dict(target,change):
                cursor=deepcopy(self.cursor)
                self.assertEqual(capacity(self.job,cursor,[self.data]),5)
                self.assertEqual(cursor["probeafter"],1300)


class ProtectedCapacityTests(TestCase):
    def setUp(self):
        clock=patch("pipeline_buffer.time",return_value=1000)
        clock.start()
        self.addCleanup(clock.stop)
        self.job=SimpleNamespace(state=dict(sync="current"),transfer_limits=dict(upload=4))
        child=dict(phase="verified",trustImport=True,assurance="metadata",destinationetag="one")
        self.results={str(n):dict(outcome="created",written=1,contentverified="metadata",**{"import":dict(child)})
                      for n in range(249)}
        self.results["0"]=dict(outcome="conflicted",publishing=True,reason="DestinationChangedBeforePublish",
                               conflictStage="moveHTTP412",**{"import":dict(child)})
        self.work=dict(ids=list(self.results),**{"import":dict(phase="verified",trustImport=True,importid="ok")})
        self.data=dict(step="done",admitted=2,submittedAt=900,terminalObservedAt=960,
                       serviceClock=dict(JobEnd=950,issue=True,notices={"warning+none":1}),
                       local=dict(package=self.work,outcomes=self.results))
        self.cursor=dict(importwindow=dict(limit=2,success=2),verifywindow=dict(limit=3,success=2))

    def test_isolated_guarded_refusal_holds_capacity_without_success_or_replay(self):
        before=deepcopy(self.data)
        self.assertEqual(capacity(self.job,self.cursor,[self.data]),2)
        self.assertEqual(self.data,before)
        self.assertEqual(self.cursor["probeafter"],1060)
        for key in ("importwindow","verifywindow"):
            self.assertEqual(self.cursor[key]["success"],0)
        self.cursor.update(probeafter=1250,withheldImports={"a":{},"b":{},"c":{}})
        self.assertEqual(capacity(self.job,self.cursor,[self.data]),1)
        self.assertEqual(self.cursor["probeafter"],1250)

    def test_another_problem_reduces_capacity_even_after_one_guarded_refusal(self):
        for changes in (dict(outcome="failed"),dict(outcome="conflicted"),dict(previous=dict(id="old"))):
            bad=deepcopy(self.data)
            bad["local"]["outcomes"]["1"].update(changes)
            cursor=deepcopy(self.cursor)
            self.assertEqual(capacity(self.job,cursor,[self.data,bad]),1)
            self.assertEqual(cursor["probeafter"],1300)
        self.assertEqual(capacity(self.job,self.cursor,[self.data,dict(step="status",limited="HTTP429")]),1)
        self.assertEqual(self.cursor["verifywindow"]["limit"],1)

    def test_no_exception_for_ambiguous_evidence_or_pressure(self):
        for target,change in ((self.data,dict(attempts=1)),(self.data,dict(pressurecounts={"verify-source-info-503":1})),
                (self.work,dict(sampleFailure=True)),(self.work["import"],dict(partial=True)),
                (self.data["serviceClock"],dict(ambiguous=True)),(self.data["serviceClock"],dict(JobEnd=None)),
                (self.data["serviceClock"],dict(notices={"error":1})),(self.results["0"],dict(written=0)),
                (self.results["0"],dict(moveobserved=True)),(self.results["0"],dict(conflictStage="moveHTTP409")),
                (self.results["0"]["import"],dict(destinationetag="")),(self.results["1"],dict(contentverified=""))):
            with self.subTest(change=change),patch.dict(target,change):
                self.assertEqual(capacity(self.job,deepcopy(self.cursor),[self.data]),1)
