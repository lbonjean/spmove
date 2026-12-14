from unittest import TestCase
from unittest.mock import Mock
from azure.core.exceptions import ResourceNotFoundError
from failure_index import catch_up, count, record


class FailureIndexTests(TestCase):
    def test_only_known_causes_from_the_owners_aggregate_are_public(self):
        import json
        from failure_index import public_causes
        from job_worker import compact_metadata
        metadata=dict(kind="library",sync="current",conflicted="4",failed="0",issue=(
            "DestinationFolderConflict,private detail,HTTP412,HTTP412,folder/HTTP403,HTTP404?hidden"))
        compact_metadata(metadata)
        self.assertEqual(public_causes(metadata),["DestinationFolderConflict","HTTP412"])
        self.assertEqual(public_causes(dict(metadata,failed="1",conflicted="0",sync="history")),
                         ["DestinationFolderConflict","HTTP412"])
        for change in (dict(conflicted="0"),dict(conflicted="bad"),dict(sync="preview"),
                       dict(kind="library-document"),dict(diagnostics="invalid")):
            self.assertEqual(public_causes(dict(metadata,**change)),[])
        for issue in (False,None,"",["HTTP403"],{"name":"HTTP403"},"HTTP403,"+"x"*513,"private,Other"):
            self.assertEqual(public_causes(dict(metadata,diagnostics=json.dumps(dict(issue=issue)))),[])

    def test_summary_never_merges_packages_or_exposes_private_reasons(self):
        from failure_index import package_summary,public_issue,package_issue
        from job_worker import compact_metadata
        result={"import":dict(package="private-group",phase="preparing"),"reason":"HTTP404","outcome":"failed"}
        cursor={}
        other=dict(result,**{"import":dict(package="other",phase="preparing")})
        self.assertIsNone(package_summary(cursor,[result,other,dict(result,reason="private")]))
        value=package_summary(cursor,[result]*249+[other])
        self.assertEqual(value,["preparing","HTTP404",249])
        metadata=dict(sync="current",kind="library",failed="375",packageissue=value)
        compact_metadata(metadata)
        self.assertEqual(public_issue(metadata),dict(stage="preparing",reason="HTTP404",count=249))
        self.assertIsNone(public_issue(dict(metadata,failed="1")))
        for value in ('["data","HTTP403",12]','["service","private",25]','["download","HTTP404",true]'):
            self.assertIsNone(public_issue(dict(metadata,diagnostics='{"packageissue":'+value+'}')))
        package_issue(cursor,"service","private",8)
        self.assertEqual(package_summary(cursor,[]),["service","StageError",8])

    def test_legacy_pages_are_read_once_and_retry_replaces_previous_failure(self):
        cursor=dict(page=10)
        job=Mock()
        docs=[dict(id="section",path="folder/a.ONE"),dict(id="image",path="a.jpeg"),
              dict(id="index",path="folder/index.onetoc2")]
        results={r["id"]:dict(outcome="failed") for r in docs}
        job.saved.side_effect=[dict(documents=docs,outcomes=results)]+[dict(documents=[],outcomes={})]*9
        progress=dict(sync=cursor,outcomes={})
        catch_up(job,cursor)
        self.assertEqual(job.saved.call_count,8)
        self.assertEqual(count(progress,3),"")
        catch_up(job,cursor)
        catch_up(job,cursor)
        self.assertEqual(job.saved.call_count,10)
        self.assertEqual(cursor["review"],dict(next=10,pages=[0],notes=2))
        self.assertEqual(count(progress,3),"2")
        progress["batch"]=dict(documents=[dict(docs[0],priorpage=0)])
        progress["outcomes"]["section"]=dict(retrying=True)
        self.assertEqual(count(progress,3),"2")
        progress["outcomes"]["section"]=dict(outcome="created")
        self.assertEqual(count(progress,2),"1")
        record(cursor["review"],progress["batch"]["documents"],progress["outcomes"])
        cursor["page"]+=1
        self.assertEqual(count(dict(sync=cursor,outcomes={}),2),"1")
        job.source.assert_not_called()

    def test_unavailable_evidence_never_reports_a_guess(self):
        job=Mock()
        job.saved.side_effect=ResourceNotFoundError()
        cursor=dict(page=1)
        catch_up(job,cursor)
        catch_up(job,cursor)
        job.saved.assert_called_once()
        self.assertEqual(count(dict(sync=cursor,outcomes={}),2),"")

    def test_conflict_and_recovered_file_do_not_count_as_failed(self):
        cursor=dict(page=0)
        catch_up(Mock(),cursor)
        docs=[dict(id="a",path="a.one"),dict(id="b",path="b.onetoc2"),dict(id="c",path="c.onetemp")]
        outcomes=dict(a=dict(outcome="conflicted"),b=dict(outcome="created"),c=dict(outcome="failed"))
        progress=dict(sync=cursor,batch=dict(documents=docs),outcomes=outcomes)
        self.assertEqual(count(progress,1),"1")
        self.assertEqual(count(progress,0),"")
        record(cursor["review"],docs,outcomes)
        self.assertEqual(cursor["review"]["pages"],[0])
