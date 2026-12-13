import json
from datetime import datetime, timedelta
from unittest import TestCase

from import_clock import hour, oldest, public_hour, public_wait, record
from job_worker import compact_metadata


def event(start,end,**extra):
    baseline=datetime(2026,12,12,23,30)
    return dict(step="verify",serviceClock=dict(JobStart=(baseline+timedelta(seconds=start)).isoformat(),
        JobEnd=(baseline+timedelta(seconds=end)).isoformat(),**extra))


class ImportClockTests(TestCase):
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
