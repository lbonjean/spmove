"""Combine small, absent documents in a single isolated Migration API submission."""
from urllib.parse import quote
from uuid import UUID, uuid5

from trial_import import Trial, TrialError
import library_document


def candidates(rows):
    names, chosen = set(), []
    count = size = 0
    for row in rows:
        name = row["path"].split("/")[-1].casefold()
        count += len(row["versions"])
        size += sum(v["bytes"] for v in row["versions"])
        if name in names or count > 100 or size > 100_000_000 or len(chosen) == 16:
            break
        chosen.append(row)
        names.add(name)
    return chosen


class Package(Trial):
    def __init__(self, state, job, progress):
        super().__init__(state, job.blobs, job.credential)
        self.guard = getattr(job, "guard", None)
        self.progress = progress
        self.job_owner = job
        self.members = []
        for identity in progress["package"]["ids"]:
            child = Trial(progress["outcomes"][identity]["import"], job.blobs, job.credential)
            child.guard = self.guard
            self.members.append(child)

    def read_back(self, save, recovering=False):
        for identity, child in zip(self.progress["package"]["ids"], self.members):
            state = self.progress["outcomes"][identity]["import"]
            if state["phase"] in ("verified", "mismatch"):
                continue

            def record(phase, **data):
                state.update(data, phase=phase)
                self.job_owner.checkpoint(self.progress)

            child.read_back(record, recovering=recovering)
        save("verified")


def start(job, progress, rows):
    if len(rows) < 2:
        return False
    proposed = candidates(rows)
    if len(proposed) < 2:
        return False
    members = []
    for row in proposed:
        if row["id"] in progress["outcomes"]:
            break
        parent = row["path"].rpartition("/")[0]
        if parent not in progress["folders"] or progress["folders"][parent].get("blocked"):
            break
        try:
            if job.optional_item(row["path"]):
                break
        except TrialError as error:
            if error.code not in ("HTTP400","HTTP403","DestinationParentMismatch"):
                raise
            break  # Process individually, recording the failure without a write.
        members.append(row)
    if len(members) < 2:
        return False
    ids = [row["id"] for row in members]
    key = str(uuid5(UUID(job.job), "package/" + members[0].get("workid", ids[0])))
    for row in members:
        identity = row["id"]
        child = str(uuid5(UUID(job.job), row.get("workid", identity)))
        state = dict(job.state, job=child, parent=job.job, kind="library-document", phase="preparing",
                     sourceitem=identity, sourceetag=row["etag"], encodedfile="yes",
                     file=quote(row["path"].split("/")[-1],safe=""), package=key)
        state.pop("cleaned",None)
        progress["outcomes"][identity] = {"child":child, "import":state}
    progress["package"] = {"ids":ids, "child":key}
    job.checkpoint(progress)
    return True


def advance(job, progress):
    package = progress["package"]
    outcomes = progress["outcomes"]
    initial = dict(outcomes[package["ids"][0]]["import"], job=package["child"], phase="requested")
    state = library_document.advance(job, progress, package, initial,
        factory=lambda state:Package(state,job,progress))
    phase = state["phase"]
    if phase in ("requested", "preparing", "dispatching", "submitted"):
        return False
    if phase != "verified":
        library_document.retain(job, package)
        for identity in package["ids"]:
            outcome = outcomes[identity]
            outcome["import"].update(phase=phase)
            outcome.update(outcome="indeterminate" if phase == "indeterminate" else "failed",
                           reason=state.get("error") or "PackageImportFailed")
    else:
        for index, identity in enumerate(package["ids"]):
            child = outcomes[identity]["import"]
            child["lastInPackage"] = index == len(package["ids"]) - 1
            if child["phase"] not in ("verified","mismatch"):
                raise ValueError("Incomplete package verification")
    del progress["package"]
    job.checkpoint(progress)
    return phase != "indeterminate"
