from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from pipeline_buffer import capacity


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
