"""Private storage, role and header fixtures for operator route tests."""
from base64 import b64encode
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import patch, Mock
from uuid import UUID, uuid4, uuid5

import azure.functions as func
from azure.core.exceptions import ResourceModifiedError

from operator_identity import assign_roles
from test_library_copy import Blob, Blobs, Control


TENANT = str(uuid4())
CLIENT = str(uuid4())
WORKER = str(uuid4())
OWNER = str(uuid4())
ORIGIN = "https://operator.test"


def configure(test, *, instance="test", tenant=TENANT):
    env = patch.dict("os.environ", DESTINATION_TENANT_ID=tenant, DESTINATION_DELEGATED_CLIENT_ID=CLIENT,
                     SPMOVE_INSTANCE=instance, SPMOVE_JOB_ACTIONS="true", AZURE_CLIENT_ID=WORKER)
    env.start()
    test.addCleanup(env.stop)
    return dict(instance=instance, tenant=tenant, origin=ORIGIN, source="https://src.sharepoint.com/sites/test",
                destination="https://dst.sharepoint.com/sites/test")


def login(blobs, owner=OWNER, *roles, label="owner@example.test", website=None, tenant=TENANT):
    principal = dict(identityProvider="aad", userId=website or "site-" + owner, userDetails=label)
    claims = [dict(typ="oid", val=owner), dict(typ="tid", val=tenant)]
    claims.extend(dict(typ="roles", val=r) for r in roles or ("Operator",))
    assigned = assign_roles(blobs, dict(principal, claims=claims))
    return dict(principal, userRoles=["anonymous", "authenticated", *assigned])


def headers(principal, origin=ORIGIN):
    return {"Origin": origin, "X-MS-CLIENT-PRINCIPAL": b64encode(json.dumps(principal).encode()).decode()}


def request(blobs, principal, action="jobs", data=None, origin=ORIGIN, *, viewer=None, **query):
    from operator_api import operator_route
    path = "/api/operator/" + action
    fields = headers(principal, origin)
    if viewer is not None:
        fields["X-SPMove-Viewer"] = viewer
    req = func.HttpRequest("GET" if data is None else "POST", ORIGIN + path, params=query,
                           route_params={"action": action}, headers=fields,
                           body=json.dumps(data).encode())
    with patch("operator_api.clients", return_value=nullcontext((blobs, Mock()))):
        r = operator_route.build().get_user_function()(req)
    assert r.headers["Cache-Control"] == "no-store"
    return r.status_code, json.loads(r.get_body())


class IndexedBlob(Blob):
    def __init__(self, store, name):
        super().__init__()
        self.store, self.name, self.metadata = store, name, {}

    def upload_blob(self, data, **args):
        self.store.cost["write"] += 1
        result = super().upload_blob(data, **args)
        self.metadata = args.get("metadata", {}).copy()
        return result

    def download_blob(self):
        self.store.cost["read"] += 1
        result = super().download_blob()
        result.properties.metadata = self.metadata.copy()
        return result

    def get_blob_properties(self):
        return self.download_blob().properties

    def set_blob_metadata(self, metadata, *, etag, match_condition):
        if self.etag != etag:
            raise ResourceModifiedError()
        self.store.cost["write"] += 1
        self.metadata = metadata.copy()
        self.etag += 1


class Parent(Control):
    def __init__(self, store, name):
        super().__init__()
        self.name, self.store = name, store
        self.etag = 0
        self.last_modified = datetime.now(timezone.utc)

    def get_container_properties(self):
        self.store.cost["parent"] += 1
        result = super().get_container_properties()
        result.name = self.name
        result.last_modified, result.etag = self.last_modified, self.etag
        return result

    def set_container_metadata(self, metadata, **args):
        if "etag" in args and args["etag"] != self.etag:
            raise ResourceModifiedError()
        super().set_container_metadata(metadata, **args)
        self.etag += 1
        self.last_modified = datetime.now(timezone.utc)

    def list_blobs(self, *, name_starts_with, include, results_per_page):
        assert self.name == "jobs" and include == ["metadata"]
        self.store.folders.append(name_starts_with)
        n = 0
        for (container, name), blob in sorted(self.store.blobs.items()):
            if container == self.name and name.startswith(name_starts_with) and blob.data is not None:
                if n % results_per_page == 0:
                    self.store.cost["page"] += 1
                n += 1
                yield SimpleNamespace(name=name, metadata=blob.metadata.copy(), etag=blob.etag)
        if not n:
            self.store.cost["page"] += 1


class Store(Blobs):
    def __init__(self, policy):
        super().__init__()
        self.cost, self.folders = Counter(), []
        self.create_container("spmove-ui", dict(policy=json.dumps(policy)))

    def get_blob_client(self, container, name):
        return self.blobs.setdefault((container, name), IndexedBlob(self, name))

    def get_container_client(self, name):
        return self.controls.setdefault(name, Parent(self, name))

    def list_containers(self, name_starts_with="spmove-job-", include_metadata=True):
        self.cost["list_parents"] += 1
        for name, parent in list(self.controls.items()):
            if name.startswith(name_starts_with) and parent.metadata is not None:
                yield SimpleNamespace(name=name, metadata=parent.metadata.copy(), etag=parent.etag,
                                      last_modified=parent.last_modified)

    def add(self, owner=OWNER, **values):
        state = dict(instance="test", job=str(uuid4()), submitter=owner, upn="user@example.test",
                     sourcetenant=str(uuid4()), desttenant=TENANT, destclient=WORKER,
                     kind="library", phase="completed", sourcename="Bron", destname="Doel")
        state.update(values)
        self.create_container("spmove-job-" + state["job"], state)
        return self.controls["spmove-job-" + state["job"]]


def ended_review(store, policy, *, counts=None):
    """The service has ended, but the original package still holds the destination."""
    import job_control
    from library_job import claim_destination
    from pipeline_store import encoded, record

    parent = store.add(phase="indeterminate", stage="sync", copyflow="whole", sourcename="Versieproef",
                       sync="history", versionmode="history", error="ChildImportUncertain",
                       site=policy["destination"], destsite="site-id", destdrive="drive",
                       sourcedrive="other-drive", sourcesite="source-id", importactive="1",
                       pipelinestages="uncertain", ended=datetime.now(timezone.utc).isoformat())
    state = parent.metadata.copy()
    job = state["job"]
    ids = [str(i) for i in range(8)]
    key = str(uuid5(UUID(job), "package/" + ids[0]))
    control = job_control.initialize(store, state)
    parent.metadata = job_control.control_record(state)
    claim_destination(store, state)
    control["pending"] = {key: "pipeline"}
    target = job_control._record(store, job)
    job_control._save(target, control, etag=target.etag)
    rows = [dict(id=i, workid=i, path="folder/" + i, etag="a") for i in ids]
    outcomes = {}
    for i in ids:
        child = str(uuid5(UUID(job), i))
        service = dict(state, job=child, parent=job, package=key, kind="library-document",
                       sourceitem=i, sourceetag="a", phase="preparing")
        outcomes[i] = {"child": child, "import": service}
    service = dict(outcomes[ids[0]]["import"], job=key, phase="indeterminate", importid=str(uuid4()),
                   error="ImportConfirmationRequired", cursor="123")
    stamp = "2026-01-01T10:00:00.000"
    local = dict(package={"child": key, "import": service, "ids": ids}, outcomes=outcomes,
                 batch=dict(documents=rows), sync=dict(mode="history"), inline=True)
    package = dict(key=key, parent=job, step="uncertain", local=local, polls=2, submittedAt=123,
                   serviceClock={"JobEnd": stamp}, serviceReport={"event": "JobEnd", "stamp": stamp})
    progress = dict(inline=True, outcomes={}, pipeline=[dict(child=key, ids=ids)],
                    batch=local["batch"], sync=local["sync"])
    store.get_blob_client("jobs", job + "/library-progress.json").upload_blob(encoded(progress))
    if counts is not None:
        package["serviceReport"]["endCounts"] = counts
    record(store, job, key).upload_blob(encoded(package))
    return parent, state, control, package
