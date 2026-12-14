import json
from datetime import datetime, timedelta
from unittest import TestCase

from import_clock import hour, idle_sample, oldest, public_hour, public_idle, public_wait, record
from job_worker import compact_metadata


def event(start,end,**extra):
    baseline=datetime(2026,12,12,23,30)
    return dict(step="verify",serviceClock=dict(JobStart=(baseline+timedelta(seconds=start)).isoformat(),
        JobEnd=(baseline+timedelta(seconds=end)).isoformat(),**extra))


class ImportClockTests(TestCase):
    def test_idle_only_joins_dense_samples_with_prepared_work_and_no_import(self):
        state=dict(kind="library",sync="current",importidle=0,downloadsample="900",
                   pipelinestages="prepared,verify",importactive="0",importwaiting="1")
        compact_metadata(state)
        self.assertNotIn("importidle",state)
        self.assertEqual(public_idle(state),0)
        self.assertEqual(idle_sample(state,960),60)
        state.update(importidle=60,downloadsample="960")
        compact_metadata(state)
        self.assertEqual(public_idle(state),60)
        self.assertEqual(idle_sample(state,1110),210)
        self.assertEqual(idle_sample(state,1111),0)
        self.assertEqual(idle_sample(state,959),0)
        self.assertEqual(idle_sample(dict(state,downloadsample="bad"),1000),0)
        for change in (dict(importactive="1"),dict(importwaiting="0"),dict(downloadsample=""),
                       *(dict(pipelinestages=stage) for stage in (
                           "prepared,uncertain","prepared,import","prepared,status","verify","")),
                       *(dict(diagnostics=json.dumps(dict(importidle=value)))
                         for value in (None,True,-1,31*86400+1,"private"))):
            self.assertIsNone(public_idle(dict(state,**change)))
            self.assertEqual(idle_sample(dict(state,**change),1000),0)

    def test_wait_uses_only_oldest_acknowledged_open_import_and_allowlisted_event(self):
        state=dict(phase="submitted",importid="private",lastevent="JobWarning")
        status=dict(step="status",submittedAt=199.9,local=dict(package={"import":state}))
        later=dict(step="status",submittedAt=220,local=dict(package={"import":dict(state,lastevent="JobStart")}))
        value=oldest([later,dict(status,step="verify",submittedAt=1),status],590)
        self.assertEqual(value,[390,"JobWarning"])
        metadata=dict(kind="library",sync="current",importwait=value)
        compact_metadata(metadata)
        self.assertEqual(public_wait(metadata),dict(seconds=390,event="JobWarning"))
        for invalid in (None,True,591,-1):
            self.assertIsNone(oldest([later,dict(status,submittedAt=invalid)],590))
        state.update(lastevent="private")
        self.assertIsNone(oldest([status],590))
        for bad in ([10,"private"],[-1,"JobError"],[True,"JobStart"],None):
            self.assertIsNone(public_wait(dict(diagnostics=json.dumps(dict(importwait=bad)))))

    def test_long_wait_count_includes_only_aged_acknowledged_imports(self):
        def submission(start,stage="status"):
            state=dict(phase="submitted",importid="private",lastevent="JobQueued")
            return dict(step=stage,submittedAt=start,local=dict(package={"import":state}))
        rows=[submission(100),submission(50),submission(101),submission(1,"verify"),submission(1,"import")]
        value=oldest(rows,1000)
        self.assertEqual(value,[950,"JobQueued",2])
        metadata=dict(kind="library",sync="current",importwait=value,
                      pipelinestages="status,status,status,verify,import")
        compact_metadata(metadata)
        self.assertEqual(public_wait(metadata),dict(seconds=950,event="JobQueued",delayed=2))
        for invalid in (True,"private",0,1,4,50):
            output=public_wait(dict(metadata,diagnostics=json.dumps(dict(importwait=[950,"JobQueued",invalid]))))
            self.assertEqual(output,dict(seconds=950,event="JobQueued"))
        for stages in ("status,import,verify",None,False):
            self.assertNotIn("delayed",public_wait(dict(metadata,pipelinestages=stages)))
        self.assertNotIn("delayed",public_wait(dict(metadata,diagnostics=json.dumps(dict(importwait=[880,"JobQueued",2])))))

    def test_only_confirmed_intervals_crossing_a_full_hour(self):
        cursor={}
        record(cursor,[event(30,60),event(0,40),event(50,65),event(75,3599.999)])
        self.assertIsNone(hour(cursor))
        record(cursor,[event(1,3600,ambiguous=True),event(6,5),dict(event(1,3600),step="status"),
                       dict(step="verify",serviceClock=dict(JobEnd="invalid"))])
        self.assertIsNone(hour(cursor))
        record(cursor,[event(3599,3600),event(60,65)])
        self.assertEqual(hour(cursor),[3590,10])
        cursor=json.loads(json.dumps(cursor))
        record(cursor,[event(3599,3600),event(60,65)])
        self.assertEqual(hour(cursor),[3590,10])
        record(cursor,[event(64.5,74.9)])
        self.assertEqual(hour(cursor),[3599,1])
        record(cursor,[event(3600,3675)])
        self.assertEqual(hour(cursor),[3600,0])
        record(cursor,[event(10000,10001)])
        self.assertEqual(hour(cursor),[1,3599])

    def test_excess_ranges_do_not_fabricate_gaps(self):
        cursor={}
        record(cursor,[event(2*n,2*n+1) for n in range(257)]+[event(3599,3600)])
        self.assertEqual(len(cursor["serviceWindow"]["ranges"]),256)
        self.assertIsNone(hour(cursor))
        record(cursor,[event(3599,3610)])
        self.assertIsNotNone(hour(cursor))

    def test_diagnostics_publish_only_valid_second_counts(self):
        for value in (None,[],[1,True],[3600,1],[0,-1],["private",0],[1,2,3], [3600,0]):
            metadata=dict(kind="library",sync="current",servicehour=value,selection="private")
            compact_metadata(metadata)
            self.assertNotIn("servicehour",metadata)
            expected=dict(confirmed=3600,longestGap=0) if value==[3600,0] else None
            self.assertEqual(public_hour(metadata),expected)
