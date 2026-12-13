"""Compare read-back evidence against a source inventory and persisted author resolutions."""
from source_inventory import utc_instant


def compare_selected(expected, observed, resolutions, mode="history", *, metadata_only=False):
    # Current-only preserves the selected snapshot; destination-native labels may differ.
    if mode == "current" and len(expected) == len(observed) == 1:
        observed = [dict(observed[0], label=expected[0]["label"])]
    return compare_versions(expected, observed, resolutions, metadata_only=metadata_only)


def compare_versions(expected, observed, resolutions, *, metadata_only=False):
    """Return a report without document bytes, credentials or identity lookup data."""
    differences = []
    actual = {}
    for version in observed:
        label = version["label"]
        if label in actual:
            differences.append({"label": label, "field": "duplicate"})
        actual[label] = version

    if len(expected) != len(observed):
        differences.append({"field": "count", "expected": len(expected), "observed": len(observed)})
    labels = set()
    for version in expected:
        label = version["label"]
        if label in labels:
            raise ValueError("Duplicate label in source inventory")
        labels.add(label)
        if label not in resolutions or not resolutions[label].get("destinationAuthorId"):
            raise ValueError("Missing persisted author resolution")
        if label not in actual:
            differences.append({"label": label, "field": "missing"})
            continue
        dest = actual[label]
        fields = {"authorId": resolutions[label]["destinationAuthorId"],
                  "utc": version["utc"], "bytes": version["bytes"]}
        if not metadata_only:
            fields["sha256"] = version["sha256"]
        for field, wanted in fields.items():
            found = dest[field]
            if field == "utc":
                wanted, found = _timestamp_key(wanted), _timestamp_key(found)
            if wanted != found:
                differences.append({"label": label, "field": field, "expected": wanted, "observed": found})
    for label in sorted(actual.keys() - labels):
        differences.append({"label": label, "field": "unexpected"})
    return {"verified": not differences, "differences": differences}


def _timestamp_key(value):
    # Equivalent instants can differ in offset or in trailing fractional zeroes.
    seconds, _, fraction = utc_instant(value).removesuffix("+00:00").partition(".")
    return (seconds + "." + fraction.rstrip("0")).rstrip(".") + "Z"
