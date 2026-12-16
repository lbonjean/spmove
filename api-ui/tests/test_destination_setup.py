"""Verify the destination commands without external requests."""
from base64 import b64encode
import json
from unittest.mock import patch
from uuid import uuid4

import azure.functions as func

from destination_location import validate_name
from library_job import claim_key
from operator_api import create_destination_folder, create_destination_library, destination_folders
from selection_fixtures import OperatorFixture, item
from site_access import AccessError, DelegatedSite, _destination_create
from source_inventory import GRAPH, segment


def folder(key, name, parent="root", **extra):
    return item(key, parent=parent, name=name, folder=True, drive="dst", **extra)


class DestinationSetup(OperatorFixture):
    def setUp(self):
        super().setUp()
        self.sites[1]["id"] = f"dst.sharepoint.com,{uuid4()},{uuid4()}"
        self.root = folder("root", "Docs", None, root={})
        self.parent = folder("p", "Team #1")
        self.base = dict(self.pair, destdrive="dst")
        self.library = dict(self.pair, name="New docs")
        self.new = dict(self.base, name="Notes")
        self.parent_ref = {"id":"p","path":"Team #1"}

    def send(self, command, status, data, **headers):
        values = {"Origin":self.policy["origin"], "X-SPMove-Viewer":self.account["id"],
                  "X-MS-CLIENT-PRINCIPAL":b64encode(json.dumps(self.principal).encode()).decode(), **headers}
        req = func.HttpRequest("POST", "https://operator.test/api/operator/destination/",
                               body=json.dumps(data).encode(), headers=values)
        reply = command.build().get_user_function()(req)
        self.assertEqual(status, reply.status_code, reply.get_body())
        self.assertEqual(reply.headers["Cache-Control"], "no-store")
        self.source.request.assert_not_called()
        self.grant.assert_not_called()
        self.runtime.assert_not_called()
        return json.loads(reply.get_body())

    def test_denies_unauthorized_requests_and_foreign_drives_before_mutation(self):
        for headers in ({"Origin":"https://other.invalid"},{"X-SPMove-Viewer":str(uuid4())},
                        {"X-SPMove-Viewer":""},{"X-MS-CLIENT-PRINCIPAL":""}):
            self.send(create_destination_library, 403, self.library, **headers)
        self.verify.assert_not_called()
        self.send(create_destination_folder, 400, dict(self.new,destdrive="other"))
        self.send(create_destination_library, 400, dict(self.library,destination=self.pair["destination"]+"/NotASite"))
        self.verify.side_effect = AccessError("destination", "owner-check", "SiteOwnerRequired")
        self.assertEqual("destination", self.send(create_destination_folder, 403, self.new)["signInSide"])
        self.dest.request.assert_not_called()

    def test_rejects_paths_reserved_names_and_malformed_requests(self):
        for invalid in ("",None,False,{}, ".", "../file","a\\b","x.", " Forms", "Forms", "_vti_x", "A"*256,
                        "CON.doc", "a?", "a\r", "x\u0000y", "spmove-"+str(uuid4()), "a:b"):
            self.send(create_destination_folder, 400, dict(self.new, name=invalid))
        for bad in (dict(self.new,target={}),dict(self.new,target=None),dict(self.new,parent="p"),
                    dict(self.new,target=dict(id="p",path="a/../b")),dict(self.new,url="https://other.invalid"),
                    dict(self.new,target=dict(id="p",path="Forms/more")),dict(self.new,target=dict(id="p",path="a",extra=True))):
            self.send(create_destination_folder, 400, bad)
        self.verify.assert_not_called()
        self.assertEqual("Team #1 & 50% ’24", validate_name("Team #1 & 50% ’24"))

    def test_create_library_uses_returned_list_then_its_drive(self):
        key = str(uuid4())
        drive = dict(id="new", name="New docs", driveType="documentLibrary", webUrl=self.pair["destination"]+"/New%20docs")
        self.dest.request.side_effect = [dict(id=key,displayName=drive["name"]), dict(drive,private="hidden")]
        result = self.send(create_destination_library, 201, self.library)
        self.assertEqual(result["library"],{k:drive[k] for k in ("id","name","webUrl")})
        create, read = self.dest.request.call_args_list
        self.assertEqual(create.args[1], GRAPH+"/sites/"+segment(self.sites[1]["id"])+"/lists")
        self.assertEqual(create.args[2], {"displayName":"New docs","list":{"template":"documentLibrary"}})
        self.assertTrue(_destination_create(*create.args))
        self.assertIn("/lists/"+key+"/drive?",read.args[1])
        self.assertEqual(set(self.blobs.controls), {"spmove-ui"})

    def test_destination_library_creation_accepts_only_site_path_case_changes(self):
        key = str(uuid4())
        drive = dict(id="new", name="New docs", driveType="documentLibrary",
                     webUrl=self.pair["destination"].replace("trial","TRIAL")+"/New%20docs")
        self.dest.request.side_effect = [dict(id=key, displayName=drive["name"]), drive]
        data = dict(self.library, destination=self.pair["destination"].replace("trial","Trial"))
        self.assertEqual(self.send(create_destination_library, 201, data)["library"]["id"], "new")
        self.assertEqual(self.dest.request.call_count, 2)

    def test_existing_library_and_lost_write_never_repeat_creation(self):
        self.send(create_destination_library, 409, dict(self.library,name="TARGET"))
        self.dest.request.assert_not_called()
        self.dest.request.side_effect=[TimeoutError("private"), dict(id=str(uuid4()),displayName="New docs"),
                                       AccessError("destination","created-library","HTTP404")]
        for _ in range(2):
            error = self.send(create_destination_library, 409, self.library)
            self.assertIn("Vernieuw",error["message"])
            self.assertNotIn("private",json.dumps(error))
        self.assertEqual(self.dest.request.call_count,3)

    def test_folder_navigation_filters_files_shortcuts_and_staging_and_handles_replay(self):
        link=GRAPH+"/drives/dst/items/root/children?$skiptoken=private"
        self.dest.request.side_effect=[self.root,dict(value=[item("f",drive="dst"),folder("s","shared",remoteItem={}),
             folder("b","spmove-"+str(uuid4())),folder("sys","Forms"),folder("book","Notebook",package={})],
             **{"@odata.nextLink":link}), self.root,dict(value=[self.parent]),self.root]
        result=self.send(destination_folders,200,self.base)
        self.assertEqual(result["items"],[])
        self.assertNotIn("private",json.dumps(result))
        more=dict(self.base,page=result["page"])
        rows=self.send(destination_folders,200,more)
        self.assertEqual([x["name"] for x in rows["items"]],["Team #1"])
        self.assertNotIn("page",rows)
        self.assertTrue(self.send(destination_folders,409,more)["expired"])

    def test_cursor_fails_in_other_session_and_foreign_links_are_not_followed(self):
        for link,status in (("https://other.invalid/items/root/children?skip=1",409),
                            (GRAPH+"/drives/dst/items/root/children?skip=1",200)):
            self.dest.request.side_effect=[self.root,dict(value=[],**{"@odata.nextLink":link})]
            response=self.send(destination_folders,status,self.base)
        self.dest.session="changed"
        self.dest.request.side_effect=[self.root]
        self.send(destination_folders,403,dict(self.base,page=response["page"]))

    def test_child_uses_checked_parent_failure_on_conflict_and_verified_identity(self):
        child=folder("c","Notes","p")
        self.dest.request.side_effect=[self.parent,child,child]
        created=self.send(create_destination_folder,201,dict(self.new,target=self.parent_ref))
        self.assertEqual(created,dict(target=dict(id="c",path="Team #1/Notes")))
        first,write,last=self.dest.request.call_args_list
        self.assertIn("root:/Team%20%231?",first.args[1])
        self.assertIn("/items/p/children?@microsoft.graph.conflictBehavior=fail",write.args[1])
        self.assertTrue(_destination_create(*write.args))
        self.assertIn("root:/Team%20%231/Notes?",last.args[1])
        self.dest.request.side_effect=[self.root,AccessError("destination","create-destination-folder","HTTP409")]
        self.assertIn("bestaat",self.send(create_destination_folder,409,self.new)["message"])

    def test_forbidden_parent_and_busy_library_cannot_receive_a_write(self):
        for row in (folder("p","Team #1",remoteItem={}),folder("p","Team #1",package={}),
                    item("p",name="Team #1",drive="dst"),item("p",name="Team #1",drive="other",folder=True)):
            self.dest.request.side_effect=[row]
            self.send(create_destination_folder,403,dict(self.new,target=self.parent_ref))
        self.dest.request.side_effect=[folder("replaced","Team #1")]
        self.send(create_destination_folder,400,dict(self.new,target=self.parent_ref))
        self.assertTrue(all(len(c.args)==2 for c in self.dest.request.call_args_list))
        key=claim_key(dict(desttenant=self.account["tenant"],destdrive="dst"))
        self.blobs.get_blob_client("jobs",key).upload_blob(b"reserved")
        reply=self.send(create_destination_folder,409,self.new)
        self.assertEqual(reply["operation"], "destination-reserved")
        self.assertIn("Reservering vrijgeven", reply["message"])
        self.assertNotIn(key, str(reply))

    def test_delegated_transport_restricts_post_shape_and_side(self):
        client=DelegatedSite.__new__(DelegatedSite)
        client.config={"origin":"https://dst.sharepoint.com"}
        client.tokens={"https://graph.microsoft.com":"synthetic"}
        url=GRAPH+"/drives/b%21dst/items/parent/children?@microsoft.graph.conflictBehavior=fail"
        op="create-destination-folder"
        body={"name":"Notes","folder":{}}
        with patch("urllib.request.build_opener") as network:
            for side,endpoint,payload in (("source",url,body),("destination",url+"x",body),
                                        ("destination",url,dict(body,file={})),("destination",url.replace("fail","rename"),body),
                                        ("destination",url.replace("/items/", "/permissions/"),body)):
                client.side=side
                with self.assertRaisesRegex(AccessError,"MutationForbidden"):
                    client.request(op,endpoint,payload)
            network.assert_not_called()
