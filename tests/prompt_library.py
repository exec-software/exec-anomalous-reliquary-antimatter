"""Exercise the local Prompt Library bridge and its durable state."""

import json
from pathlib import Path
import stat
import tempfile
from uuid import UUID

from smoke import bridge, serve


def main():
    with tempfile.TemporaryDirectory(prefix="antimatter-prompts-") as temp:
        state = Path(temp) / "profile"
        path = state / "prompt-library.json"
        with serve(state) as port:
            empty = {"revision": 0, "entries": []}
            assert bridge(port, "prompt-library:get") == empty
            assert not path.exists()

            authored = {
                "title": "",
                "body": "\n ## Review 🧪\r\nInclude facts about {{file}}.\r",
                "variables": {"file": "src/main.matrix\r\n", "9bad": "ignored", "empty": ""},
            }
            first = bridge(port, "prompt-library:save", authored)
            entry = first["entries"][0]
            identifier = entry["id"]
            assert UUID(identifier).version == 4
            assert first["revision"] == 1
            assert entry["title"] == "Review 🧪"
            assert entry["body"] == "\n ## Review 🧪\nInclude facts about {{file}}.\n"
            assert entry["variables"] == {"file": "src/main.matrix\n"}
            assert entry["createdAt"] == entry["updatedAt"] > 0

            stored = path.stat()
            assert stat.S_IMODE(stored.st_mode) == 0o600
            assert json.loads(path.read_bytes()) == {"version": 1, **first}
            assert bridge(port, "prompt-library:save", {**authored, "id": identifier}) == first
            assert path.stat().st_mtime_ns == stored.st_mtime_ns

            second = bridge(port, "prompt-library:save", {"title": " Second   title ", "body": "second"})
            assert [item["title"] for item in second["entries"]] == ["Second title", "Review 🧪"]
            edited = bridge(port, "prompt-library:save", {
                "id": identifier,
                "title": "Edited",
                "body": "New body",
                "variables": {"file": "a" * 2100},
            })
            assert edited["revision"] == 3
            assert [item["id"] for item in edited["entries"]] == [identifier, second["entries"][0]["id"]]
            assert edited["entries"][0]["createdAt"] == entry["createdAt"]
            assert edited["entries"][0]["variables"]["file"] == "a" * 2000

            bridge(port, "prompt-library:save", {"body": " \n "}, status=422)
            bridge(port, "prompt-library:save", {"body": "a\u001fb"}, status=422)
            bridge(port, "prompt-library:save", {"body": "a" * 65537}, status=422)
            bridge(port, "prompt-library:save", {"body": "ok", "id": "gone"}, status=422)
            bridge(port, "prompt-library:remove", "gone", status=422)

        with serve(state) as port:
            assert bridge(port, "prompt-library:get") == edited
            removed = bridge(port, "prompt-library:remove", identifier)
            assert removed == {"revision": 4, "entries": [second["entries"][0]]}
            assert bridge(port, "prompt-library:remove", identifier) == removed

        assert json.loads(path.read_bytes()) == {"version": 1, **removed}

    print("Prompt Library creation, editing, validation, removal, and restart passed.")


if __name__ == "__main__":
    main()
