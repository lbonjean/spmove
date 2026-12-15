import json
from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from import_clock import (hour, idle_sample, observe, oldest, public_hour, public_idle, public_wait, record,
                          mail_poll_delay, mail_group, remember_mail)
from job_worker import compact_metadata


def event(start,end,**extra):
    baseline=datetime(2026,12,12,23,30)
    return dict(step="verify",serviceClock=dict(JobStart=(baseline+timedelta(seconds=start)).isoformat(),
        JobEnd=(baseline+timedelta(seconds=end)).isoformat(),**extra))


class ImportClockTests(TestCase):
    def mail(self):
        state=dict(sync="current",versionmode="current",trustImport=True,phase="verified",importid="ok")
        rows=[dict(path="private/file.EML",id=str(i),versions=[{"bytes":18800}]) for i in range(249)]
        work={"ids":[r["id"] for r in rows],"import":state}
        results={key:dict(outcome="created",contentverified="metadata") for key in work["ids"]}
        clock=event(2,90,JobQueued="2026-12-12T23:30:00",issue=True,notices={"warning+none":1})["serviceClock"]
        return dict(step="done",key="job",serviceClock=clock,terminalObservedAt=9500,protectNumbers=True,
                    local=dict(batch=dict(documents=rows),outcomes=results,package=work))

    @patch("import_clock.time",return_value=10000)
    def test_only_recent_successful_groups_can_change_first_mail_poll(self,now):
        data=self.mail()
        cursor={}
        for i in range(8):
            data.update(key=str(i),terminalObservedAt=9500+i)
            data["serviceClock"]["JobEnd"]=event(2,90 if i<5 else 60)["serviceClock"]["JobEnd"]
            self.assertEqual(mail_poll_delay(cursor,10000),68)
            remember_mail(cursor,data)
            remember_mail(cursor,data)
        self.assertEqual(mail_poll_delay(cursor,10000),95)
        self.assertNotIn("private",json.dumps(cursor))
        self.assertEqual(mail_poll_delay(cursor,13100),68)
        self.assertEqual(mail_poll_delay(cursor,9490),68)
        remember_mail(cursor,dict(data,key="extra",terminalObservedAt=9600))
        self.assertEqual(len(cursor["mailDurations"]),8)
        self.assertNotIn("0",cursor["mailDurations"])
        self.assertEqual(mail_poll_delay(cursor,10000),68)
        cursor["mailDurations"]["extra"]=None
        self.assertEqual(mail_poll_delay(cursor,10000),68)
        remember_mail(cursor,data)
        self.assertEqual(len(cursor["mailDurations"]),1)

    def test_prior_service_time_must_reach_the_first_delivery_in_five_groups(self):
        samples={str(i):[9900,90_000 if i<4 else 54_000] for i in range(8)}
        for duration in (67_999,68_000,74_999,100_000,100_001):
            with self.subTest(duration=duration):
                samples["4"][1]=duration
                self.assertEqual(mail_poll_delay(dict(mailDurations=samples),10000),
                                 95 if 68_000<=duration<=100_000 else 68)

    def test_intermediate_delay_needs_bounded_intervals_near_the_first_delivery(self):
        samples={str(i):[9900,82_000] for i in range(8)}
        cursor=dict(mailDurations=samples)
        self.assertEqual(mail_poll_delay(cursor,10000),82)
        for slow,other,delay in ((95_000,82_000,82),(100_000,88_000,82),(93_000,88_001,95),
                                 (100_001,80_000,95),(68_000,67_999,82)):
            samples["6"][1],samples["7"][1]=slow,other
            self.assertEqual(mail_poll_delay(cursor,10000),delay)
        for pair in samples.values():
            pair[1]=65_000
        self.assertEqual(mail_poll_delay(cursor,10000),68)

    def test_fast_mail_window_requires_seven_within_74_and_all_within_82(self):
        samples={str(i):[9900,duration] for i,duration in enumerate(
            (60_000,62_000,63_999,64_000,66_000,68_000,74_000,82_000))}
        cursor=dict(mailDurations=samples)
        self.assertEqual(mail_poll_delay(cursor,10000),74)
        self.assertEqual(mail_poll_delay(cursor,10000,mixed=True),82)
        for key,duration,delay in (("6",74_001,82),("7",82_001,82),("3",63_999,68),("6",68_000,74)):
            with patch.dict(samples,{key:[9900,duration]}):
                self.assertEqual(mail_poll_delay(cursor,10000),delay)
        with patch.dict(samples,{"0":[6400,60_000]}):
            self.assertEqual(mail_poll_delay(cursor,10000),68)
        del samples["0"]
        self.assertEqual(mail_poll_delay(cursor,10000),68)

    def test_only_the_first_observation_of_a_mixed_group_can_use_the_mail_schedule(self):
        samples={str(i):[9900,duration] for i,duration in enumerate(
            (60_000,62_000,63_999,64_000,66_000,66_500,68_000,98_000))}
        cursor=dict(mailDurations=samples)
        self.assertEqual(mail_poll_delay(cursor,10000,mixed=True),82)
        for key,duration in (("3",63_999),("6",67_999),("6",88_001),("7",100_001)):
            with patch.dict(samples,{key:[9900,duration]}):
                self.assertEqual(mail_poll_delay(cursor,10000,mixed=True),68)
        self.assertEqual(mail_poll_delay(cursor,13500,mixed=True),68)
        for pair in samples.values():
            pair[1]=90_000
        self.assertEqual(mail_poll_delay(cursor,10000,mixed=True),68)
        self.assertEqual(mail_poll_delay(cursor,10000),95)

    @patch("import_clock.time",return_value=10000)
    def test_mixed_history_failed_and_ambiguous_evidence_is_excluded(self,now):
        data=self.mail()
        local=data["local"]
        work=local["package"]
        clock=data["serviceClock"]
        self.assertTrue(mail_group(local))
        for target,change in ((data,dict(step="verify")),(data,dict(protectNumbers=False)),
                (data,dict(overlapProbe=True)),(data,dict(serviceReport=dict(sqlWaitMs=10))),
                (data,dict(serviceReport=dict(retries=1))),(clock,dict(ambiguous=True)),
                (clock,dict(notices={"warning+none":2})), (clock,dict(JobQueued="bad")),
                (clock,dict(JobQueued=clock["JobEnd"])),(work,dict(historyStaging=True)),
                (work,dict(deferred={"1":"failed"})),(work["import"],dict(trustImport=False)),
                (work["import"],dict(sync="changes")),(work["import"],dict(versionmode="history")),
                (work["import"],dict(partial=True)),(local["outcomes"]["0"],dict(outcome="failed")),
                (local["batch"]["documents"][0],dict(versions=[dict(bytes=60_000_000)]))):
            with self.subTest(change=change),patch.dict(target,change):
                cursor={}
                remember_mail(cursor,data)
                self.assertEqual(cursor,{})
        for row in local["batch"]["documents"][:50]:
            row["path"]="regular.txt"
        self.assertFalse(mail_group(local))

    def test_receipt_time_is_per_import_and_does_not_refresh_on_replay_or_empty_poll(self):
        uid=str(uuid4())
        report,clock={},{}
        progress=dict(JobId=uid,Event="JobProgress",Time="12/14/2026 10:00:02.103",FilesCreated="7",
                      WaitTimeOnSqlThrottlingMilliseconds="150",TotalRetryCount="1",Message="private")
        with patch("import_clock.time",return_value=120):
            observe(clock,uid,[progress],report=report)
        with patch("import_clock.time",return_value=220):
            for events in ([],[progress],[dict(progress,Time="12/14/2026 09:59:50.101")],
                           [dict(progress,JobId=str(uuid4()),Time="12/14/2026 10:05:00.101")],
                           [dict(progress,Time="yesterday")]):
                observe(clock,uid,events,report=report)
        self.assertEqual(clock,{})
        self.assertEqual(report,dict(received=120,event="JobProgress",stamp="2026-12-14T10:00:02.103",
                                     created=7,retries=1,sqlWaitMs=150))
        state=dict(phase="submitted",importid=uid,versionmode="current",lastevent="JobProgress")
        item=dict(step="status",submittedAt=100,serviceReport=report,
                  local=dict(package={"ids":list(range(91)),"import":state}))
        def result():
            return public_wait(dict(pipelinestages="status,download",
                                    diagnostics=json.dumps(dict(importwait=oldest([item],800)))))
        self.assertEqual(result(),dict(seconds=700,event="JobProgress",sinceEvent=680,reportedFiles=7,packageFiles=91))
        state["versionmode"]="history"
        self.assertEqual(result(),dict(seconds=700,event="JobProgress",sinceEvent=680))
        with patch("import_clock.time",return_value=799):
            observe(clock,uid,[dict(progress,Event="JobPostponed",Time="12/14/2026 10:30:55.101")],report=report)
        self.assertNotIn("created",report)
        self.assertEqual(result(),dict(seconds=700,event="JobProgress"))
        state["lastevent"]="JobPostponed"
        self.assertEqual(result(),dict(seconds=700,event="JobPostponed",sinceEvent=1))
        self.assertNotIn("private",json.dumps(result()))
        item["pollFault"]="HTTP500"
        self.assertEqual(result(),dict(seconds=700,event="JobPostponed"))

    def test_age_and_partial_counts_are_bounded_and_do_not_disclose_other_fields(self):
        def result(*values,stages="status"):
            return public_wait(dict(pipelinestages=stages,
                           diagnostics=json.dumps(dict(importwait=[1200,"JobProgress",1,*values]))))
        for value in (True,"private",None,1.5,-1,1201):
            self.assertEqual(result(value,1,1),dict(seconds=1200,event="JobProgress"))
        self.assertEqual(result(2,1,1,stages="verify"),dict(seconds=1200,event="JobProgress"))
        for values in ((1,0),(0,0),(3,2),(True,1),(-1,1),(1,250),(1,"private")):
            self.assertEqual(result(1,*values),dict(seconds=1200,event="JobProgress",sinceEvent=1))
        self.assertEqual(result(0,0,249),dict(seconds=1200,event="JobProgress",sinceEvent=0,
                                             reportedFiles=0,packageFiles=249))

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
