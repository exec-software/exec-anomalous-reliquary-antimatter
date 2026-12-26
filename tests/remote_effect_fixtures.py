"""Inspect committed Remote effect pages in isolated profiles."""

from hashlib import sha256
import json


def command_key(device, command_id):
    return sha256((device.split(".", 1)[0] + "\n" + command_id).encode()).hexdigest()


def page_prefix(index, key):
    return sha256((index["salt"] + "\n" + key).encode()).hexdigest()[:2]


def selected_page(profile, index, prefix):
    selector = index["pages"][prefix]
    path = profile / "remote-effect-index" / f"{prefix}-{selector['slot']}.json"
    data = path.read_bytes()
    assert sha256(data).hexdigest() == selector["digest"]
    rows = json.loads(data)
    assert len(rows) == selector["count"]
    if rows:
        oldest = min(rows, key=lambda row: (row["appliedAt"], row["sequence"]))
        assert (selector["oldest"], selector["sequence"], selector["firstKey"]) == (oldest["appliedAt"], oldest["sequence"], oldest["key"])
    return rows


def effect_record(profile, history, device, command_id):
    index = history["effectIndex"]
    key = command_key(device, command_id)
    prefix = page_prefix(index, key)
    if prefix not in index["pages"]:
        return None
    return next((row for row in selected_page(profile, index, prefix) if row["key"] == key), None)


def effect_records(profile, history):
    index = history["effectIndex"]
    return [row for prefix in index["pages"] for row in selected_page(profile, index, prefix)]
