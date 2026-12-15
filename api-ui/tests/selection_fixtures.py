"""Synthetic delegated sessions, drive metadata and private storage."""
from contextlib import nullcontext
import base64
import json
import os
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import azure.functions as func

from operator_api import operator_route
from source_inventory import GRAPH
from test_library_copy import Blobs
from overview_fixture import Store, configure, login, TENANT


def item(key, parent="root", name=None, folder=False, drive="src", **extra):
    row = dict(id=key, name=name or key, parentReference=dict(id=parent, driveId=drive), eTag="tag-"+key)
    if folder:
        row.update(folder={})
    else:
        row.update(file={}, size=3)
    return dict(row, **extra)


class FixtureDrive:
    def __init__(self):
        from test_selection_rules import fixture_items
        self.items = fixture_items()
        self.reads, self.listed, self.versioned = [], [], []
        self.pages = {}
        self.base = GRAPH+"/drives/src"

    def projects_pages(self):
        from selection_rules import FIELDS
        route = self.base+"/items/projects/children"
        first, second = route+"?$select="+FIELDS+"&$top=100", route+"?page=2"
        self.items["late"] = item("late","projects","Later.docx")
        self.pages[first] = {"value":[self.items[k] for k in ("archive","doc")],"@odata.nextLink":second}
        self.pages[second] = {"value":[self.items[k] for k in ("doc","late")]}
        return first, second

    def metadata(self,url):
        self.reads.append(url)
        if url in self.pages:
            if isinstance(self.pages[url],Exception):
                raise self.pages[url]
            return self.pages[url]
        route = url.split("?")[0]
        if route==self.base+"/root":
            return self.items["root"]
        if "/items/" in route:
            key, _, part = route.split("/items/")[1].partition("/")
            if part=="children":
                self.listed.append(key)
                return {"value":[row for row in self.items.values() if row["parentReference"]["id"]==key]}
            if part=="versions":
                self.versioned.append(key)
                return {"value":[dict(id=label,size=size,lastModifiedDateTime="2026-12-10T12:00:00Z",
                                      lastModifiedBy=dict(user=dict(id="author"))) for label,size in (("2.0",3),("1.0",2))]}
            if part=="listItem/fields":
                return {"_ColorHex":None}
            if not part:
                return self.items[key]
        if route==self.base+"/list":
            return dict(id="list")
        if route.endswith("/columns"):
            return dict(value=[])
        raise AssertionError(url)


def selected_job(choices, *, sync=None, mode="history", limit="", blobs=None, graph=None, profile=None):
    from library_job import LibraryJob
    from selection_rules import Rules
    from selection_scope import freeze
    from test_library_copy import settings
    from test_selection_rules import choice
    graph, blobs = graph or FixtureDrive(), blobs or Blobs()
    state = dict(job=str(uuid4()),site="https://target.sharepoint.com/sites/test",submitter="owner",
                 sourcetenant="source",desttenant="target",sourceclient="reader",destclient="worker",
                 sourcesite="site-src",destsite="site-dst",sourcedrive="src",destdrive="dst",
                 kind="library",phase="requested" if sync else "inventory-requested",limit=limit,
                 versionmode=sync if sync and sync!="changes" else mode)
    if sync:
        state["sync"] = sync
    job = LibraryJob(state,blobs,Mock())
    rules = Rules("src",[choice(key,include) for key,include in choices])
    job.state.update(freeze(job,rules,profile))
    job.source = Mock(return_value=graph)
    job.settings = Mock(return_value=settings())
    job.guard = Mock()
    job.optional_item = Mock(side_effect=lambda path:{"id":"dest-root","folder":{}} if not path else None)
    return job


def direct_job(choices, *, sync="current", **kwargs):
    job = selected_job(choices,sync=sync,**kwargs)
    if not hasattr(job.blobs,"list_containers"):
        job.blobs.list_containers = Mock(return_value=[])
    job.optional_item = Mock(side_effect=lambda path:{"id":path or "root","folder":{}}
                             if path in ("","Projects","Projects/Archive","Empty") else None)
    job.request = Mock(return_value={})
    return job


class OperatorFixture(TestCase):
    def setUp(self):
        self.policy = configure(self)
        self.source = Mock(session="source-session")
        self.dest = Mock(session="destination-session")
        self.sites = [dict(id="site-"+side, webUrl=f"https://{side}.sharepoint.com/sites/trial")
                      for side in ("src", "dst")]
        self.pair = dict(source=self.sites[0]["webUrl"], destination=self.sites[1]["webUrl"])
        self.account = dict(id=str(uuid4()), upn="operator@example.test", tenant=TENANT)
        self.policy.update(self.pair, selection="profiles")
        self.blobs = Store(self.policy)
        self.principal = login(self.blobs,self.account["id"],label=self.account["upn"])
        self.identity_keys = set(self.blobs.blobs)
        self.root = item("root", None, folder=True, root={})
        self.base = GRAPH + "/drives/src"
        self.request = dict(self.pair, sourcedrive="src", parent=None)
        self.source.collection.return_value = [dict(id="src", name="Docs", webUrl=self.pair["source"] + "/Docs")]
        self.dest.collection.return_value = [dict(id="dst", name="Target", webUrl=self.pair["destination"] + "/Docs")]
        self.verify = Mock(return_value=(self.source, self.dest, self.sites))
        self.grant = Mock()
        self.runtime = Mock()
        self.runtime.return_value.collection.return_value = self.source.collection.return_value
        for context in (
            patch.dict(os.environ, SOURCE_TENANT_ID="source", SOURCE_CLIENT_ID="reader", SOURCE_CLIENT_SECRET="fixture"),
            patch("operator_api.clients", return_value=nullcontext((self.blobs, Mock()))),
            patch("operator_api.verified_sites", self.verify),
            patch("operator_api.SourceGraph", self.runtime),
            patch("operator_api.establish_grants", self.grant),
            patch("operator_api.grant_plans", return_value=[dict(ready=True), dict(ready=True)]),
            patch("operator_api.DestinationGraph.collection", return_value=self.dest.collection.return_value),
        ):
            context.start()
            self.addCleanup(context.stop)

    def call(self, data, status=200, action="children", *, authenticated=True, origin=None, viewer=None):
        self.blobs.get_container_client("spmove-ui").metadata = {"policy":json.dumps(self.policy)}
        principal = self.principal
        if authenticated and principal["userId"] != "site-" + self.account["id"]:
            principal = login(self.blobs,self.account["id"],label=self.account["upn"])
        if action=="jobs":
            from job_overview import reconcile
            reconcile(self.blobs,self.blobs.list_containers(name_starts_with="spmove-job-",include_metadata=True))
        headers = {"Origin":origin or self.policy["origin"]}
        if authenticated:
            headers["X-MS-CLIENT-PRINCIPAL"] = base64.b64encode(json.dumps(principal).encode()).decode()
            if data is not None:
                headers["X-SPMove-Viewer"] = self.account["id"] if viewer is None else viewer
        req = func.HttpRequest("POST" if data is not None else "GET",
                              "https://operator.test/api/operator/" + action, route_params={"action":action},
                              body=json.dumps(data).encode(), headers=headers)
        result = operator_route.build().get_user_function()(req)
        self.assertEqual(result.status_code, status, result.get_body())
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        return json.loads(result.get_body())
