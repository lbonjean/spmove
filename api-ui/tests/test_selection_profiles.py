from unittest.mock import Mock, patch
from uuid import uuid4

from azure.core.exceptions import ResourceModifiedError

from library_job import LibraryJob
from selection_fixtures import OperatorFixture
from test_library_copy import settings
from test_selection_rules import choice, fixture_items
import selection_profiles as profiles
import selection_scope as scope
import job_control


class ProfileTests(OperatorFixture):
    def setUp(self):
        super().setUp()
        self.items = fixture_items()
        self.source.request.side_effect = lambda operation,url:self.items[url.partition("?")[0].split("/")[-1]]
        self.runtime.return_value.metadata.side_effect = lambda url:self.source.request("runtime",url)
        self.binding = dict(self.pair,sourcedrive="src",destdrive="dst")
        self.rules = [choice("projects"),choice("archive",False),choice("keep")]
        self.payload = dict(self.binding,scope=dict(format=1,rules=self.rules),name="Projecten")

    def create(self):
        return self.call(self.payload,action="save-profile")

    def edit(self, profile):
        return dict(self.payload,id=profile["id"],edit=profile["edit"])

    def submit(self, profile, **fields):
        ref = dict(id=profile["id"],revision=profile["revision"],**fields)
        return dict(self.binding,scope=dict(format=1,rules=profile["rules"],profile=ref))

    def test_profiles_are_private_to_the_destination_folder(self):
        from selection_fixtures import item
        target={"id":"team","path":"Team"}
        self.dest.request.return_value=item("team",folder=True,drive="dst",name="Team")
        created = self.call(dict(self.payload,target=target),action="save-profile")
        self.assertEqual(self.call(self.binding,action="profiles"),{"profiles":[]})
        listing=self.call(dict(self.binding,target=target),action="profiles")
        self.assertEqual(listing["profiles"][0]["id"],created["id"])
        self.dest.request.return_value=item("new",folder=True,drive="dst",name="Team")
        self.call(dict(self.binding,target=target),400,"profiles")

    def test_create_list_and_reopen_use_only_delegated_metadata_and_private_storage(self):
        with patch("operator_api.grant_plans") as grants,patch("operator_api.DestinationGraph") as runtime:
            created = self.create()
            summaries = self.call(self.binding,action="profiles")
            self.source.request.reset_mock()
            opened = self.call(dict(self.binding,id=created["id"]),action="profile")
            self.assertTrue(self.source.request.called)
            self.assertTrue(all(c.args[0]=="selection" and len(c.args)==2 and not c.kwargs
                                for c in self.source.request.call_args_list))
            runtime.assert_not_called()
            self.runtime.assert_not_called()
            self.grant.assert_not_called()
            grants.assert_not_called()
        self.assertEqual(opened,created)
        self.assertEqual(created["rules"],self.rules)
        self.assertEqual(created["eligible"],[])
        self.assertEqual(summaries,{"profiles":[dict(id=created["id"],name="Projecten",revision=1)]})
        self.assertNotIn("digest",created)
        self.assertEqual(set(self.blobs.controls),{"spmove-ui"})
        self.assertEqual(self.verify.call_count,3)
        self.dest.request.assert_not_called()
        self.assertTrue(all(container=="jobs" and "Projects" not in name and self.account["id"] not in name
                            for container,name in set(self.blobs.blobs)-self.identity_keys))

    def test_ownership_loss_stale_exclusions_and_unknown_libraries_cannot_open_or_revise(self):
        created = self.create()
        reopen = dict(self.binding,id=created["id"])
        with patch("operator_api.verified_sites",side_effect=PermissionError):
            for action,data in (("profiles",self.binding),("profile",reopen),("save-profile",self.edit(created))):
                self.call(data,403,action)
        with patch.object(self.dest,"collection",return_value=[]):
            self.call(reopen,400,"profile")
            self.call(self.edit(created),400,"save-profile")
        with patch.dict(self.items["archive"],id="substituted"):
            self.call(reopen,409,"profile")
            self.call(self.edit(created),409,"save-profile")
        self.call(self.binding,403,"profiles",authenticated=False)
        self.call(self.edit(created),403,"save-profile",origin="https://elsewhere.test")
        self.assertEqual(self.call(reopen,action="profile"),created)
        self.grant.assert_not_called()

    def test_operator_and_both_library_bindings_are_private(self):
        created = self.create()
        def denied(**changes):
            self.assertEqual(self.call(dict(self.binding,**changes),action="profiles"),{"profiles":[]})
            result = self.call(dict(self.binding,id=created["id"],**changes),404,"profile")
            self.assertNotIn(created["name"],str(result))
            self.call(dict(self.edit(created),**changes),404,"save-profile")
        with patch.dict(self.account,id=str(uuid4())):
            denied()
            self.call(dict(self.submit(created),sync="current"),404,"sync")
        with patch.dict(self.sites[0],id="second-site"):
            denied()
        with patch.dict(self.sites[1],id="second-destination"):
            denied()
        with patch.object(self.dest,"collection",return_value=[dict(id="dst2",name="Other",webUrl=self.pair["destination"]+"/Other")]):
            denied(destdrive="dst2")
        with patch.object(self.source,"collection",return_value=[dict(id="src2",name="Other",webUrl=self.pair["source"]+"/Other")]):
            self.assertEqual(self.call(dict(self.binding,sourcedrive="src2"),action="profiles"),{"profiles":[]})
            self.call(dict(self.binding,sourcedrive="src2",id=created["id"]),404,"profile")
        with patch.dict(self.policy,selection="direct"):
            self.call(self.binding,404,"profiles")
            self.call(dict(self.submit(created),sync="current"),409,"sync")

    def test_account_switch_before_polling_rejects_the_stale_tab_before_delegated_access(self):
        created = self.create()
        old = self.account["id"]
        before = {name:blob.data for name,blob in self.blobs.blobs.items() if name not in self.identity_keys}
        self.verify.reset_mock()
        with patch.dict(self.account,id=str(uuid4())):
            for action,data in (("children",self.request),("profiles",self.binding),
                                ("profile",dict(self.binding,id=created["id"])),("save-profile",self.payload),
                                ("sync",dict(self.submit(created),sync="current"))):
                result = self.call(data,403,action,viewer=old)
                self.assertNotIn(created["name"],str(result))
        self.verify.assert_not_called()
        for name,value in before.items():
            self.assertEqual(value,self.blobs.blobs[name].data)
        self.assertEqual(set(self.blobs.controls),{"spmove-ui"})

    def test_conditional_save_rejects_stale_browser_and_storage_races(self):
        profile = self.create()
        revised = self.call(dict(self.edit(profile),name="Jaaroverzicht"),action="save-profile")
        self.assertEqual(revised["revision"],profile["revision"])
        self.assertNotEqual(revised["edit"],profile["edit"])
        self.call(self.edit(profile),409,"save-profile")
        catalog = next(blob for (_,path),blob in self.blobs.blobs.items() if path.endswith("/index.json"))
        with patch.object(catalog,"upload_blob",side_effect=ResourceModifiedError("race")) as upload:
            self.call(dict(self.edit(revised),name="Concurrent"),409,"save-profile")
            self.assertEqual(upload.call_args.kwargs["etag"],catalog.etag)
        self.assertEqual(self.call(dict(self.binding,id=profile["id"]),action="profile"),revised)
        normalized = [*self.rules,choice("doc")]
        result = self.call(dict(self.edit(revised),scope=dict(format=1,rules=normalized)),action="save-profile")
        self.assertEqual(result["revision"],profile["revision"])
        self.assertEqual(result["rules"],self.rules)

    def test_revision_and_submitted_snapshot_are_independent_of_later_edits(self):
        profile = self.create()
        with patch("library_job.LibraryJob.settings",return_value=settings()):
            key = self.call(dict(self.submit(profile),sync="history"),202,"sync")["job"]
        state = job_control.control_state(self.blobs.get_container_client("spmove-job-"+key).metadata)
        self.assertIn(profile["id"],profiles.catalog(self.blobs,state)[1]["profiles"])
        self.assertEqual(profiles.catalog(self.blobs,dict(state,instance="different"))[1]["profiles"],{})
        job = LibraryJob(state,self.blobs,Mock())
        self.assertEqual(state["versionmode"],"history")
        self.assertNotIn(profile["name"],str(state))
        self.assertNotIn(profile["id"],str(state))
        before = job.saved("scope.json")
        revised = self.call(dict(self.edit(profile),scope=dict(format=1,rules=[choice("doc")])),action="save-profile")
        self.assertEqual(revised["revision"],2)
        self.assertEqual(revised["id"],profile["id"])
        self.assertEqual(revised["eligible"],[])
        self.assertEqual(scope.load(job).rules,profile["rules"])
        self.assertEqual(job.scope_profile["revision"],1)
        self.assertEqual(job.saved("scope.json"),before)
        self.call(dict(self.submit(profile),mode="current",limit=1),409,"preview")
        changed = self.submit(revised)
        changed["scope"]["rules"] = profile["rules"]
        self.call(dict(changed,mode="current",limit=1),409,"preview")

    def test_changes_require_saved_matching_policy_and_no_implicit_whole_fallback(self):
        profile = self.create()
        for fields in ({},{"mode":"changes"},{"mode":"current"},{"mode":"history"}):
            self.call(dict(self.submit(profile,**fields),sync="changes"),409,"sync")
        self.call(dict(self.binding,sync="changes",scope=self.payload["scope"]),409,"sync")
        self.call(dict(self.submit(profile,mode="history"),sync="current"),409,"sync")
        self.assertEqual(set(self.blobs.controls),{"spmove-ui"})
        self.assertFalse(any("library-delta" in path for _,path in self.blobs.blobs))

    def test_strict_profile_request_shapes(self):
        for fields in ({"name":""},{"name":"x"*121},{"name":"line\nbreak"},{"id":str(uuid4())},{"extra":1}):
            self.call(dict(self.payload,**fields),400,"save-profile")
        self.call(dict(self.payload,scope={"format":1,"rules":[]}),400,"save-profile")
        self.call(dict(self.payload,scope=dict(self.payload["scope"],profile={})),409,"save-profile")
        self.call(dict(self.binding,id="foreign"),400,"profiles")
        self.assertTrue(all(blob.data is None for k,blob in self.blobs.blobs.items() if k not in self.identity_keys))
