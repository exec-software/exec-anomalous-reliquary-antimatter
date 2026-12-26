#!/usr/bin/env python3
"""Exercise the v55 read-only workspace tools with a disposable native authority."""

from argparse import ArgumentParser
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from elf_package import bridge, packaged_server, private_env
from image_preview import choose
from local_chat import MODEL, add_source
from memory_tools import Turn, call, names, provider, tool_results
from movie_media import private_dir, put_private
from movie_workbench import OWNER
from workspace_bridge import create_threads


def verify(bundle, room):
    workspace = private_dir(room / "confirmed project")
    (workspace / "folder").mkdir()
    for directory in ("src", "src/nested", "vendor", ".hidden_dir"):
        (workspace / directory).mkdir()
    for entry in ("src/Direct.TSX", "src/nested/Panel.tsx", "src/nested/Readme.txt", "vendor/Ignore.tsx",
                  ".hidden_dir/Ignore.tsx", "src/.hidden.tsx", "src/.env"):
        (workspace / entry).write_text("fixture", encoding="utf-8")
    (workspace / "src/Direct.TSX").write_text("heading\n  Key-01  \nkey-02\n", encoding="utf-8")
    (workspace / "src/nested/Panel.tsx").write_text("KEY-03\n", encoding="utf-8")
    (workspace / "vendor/Ignore.tsx").write_text("key-98\n", encoding="utf-8")
    (workspace / ".hidden_dir/Ignore.tsx").write_text("key-99\n", encoding="utf-8")
    (workspace / "report.txt").write_text("Header\nLocal ☀ excerpt\nThird line\n", encoding="utf-8")
    (workspace / "binary").write_bytes(b"key-97\x00")
    exact = workspace / "exact-limit.txt"
    exact.write_bytes(b"x" * (2 * 1024 * 1024 - 2) + b"\nZ")
    os.utime(exact, ns=(1_704_067_200_125_000_000, 1_704_067_200_125_000_000))
    (workspace / "many-lines.txt").write_bytes(b"\n" * (2 * 1024 * 1024 - 1) + b"Z")
    (workspace / ".hidden").write_text("Private fixture marker", encoding="utf-8")
    (workspace / "over-limit.txt").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    outside = room / "outside.txt"
    outside.write_text("Not under the chosen root", encoding="utf-8")
    (workspace / "outside-link.txt").symlink_to(outside)
    (workspace / "linked.tsx").symlink_to(outside)
    (workspace / "linked-root").symlink_to(room, target_is_directory=True)
    exchange = private_dir(room / "window")
    put_private(exchange / "window-authority", OWNER.encode())
    environment = private_env(room / "runtime") | {
        "ANTIMATTER_FOLDER_EXCHANGE": str(exchange),
        "ANTIMATTER_STATE_DIR": str(private_dir(room / "profile")),
    }

    class Scenarios(dict):
        def __getitem__(self, name):
            if name == "replaced" and workspace.exists() and not (room / "old project").exists():
                workspace.rename(room / "old project")
                workspace.mkdir()
                (workspace / "report.txt").write_text("Replaced workspace private content", encoding="utf-8")
            return super().__getitem__(name)

    scenarios = Scenarios({
        "read": [[call("directory", "list_directory"), call("file", "read_file", path="report.txt", start_line=2, end_line=2),
                  call("limit", "read_file", path="exact-limit.txt", start_line=2)]],
        "find": [[call("nested", "find_files", pattern="src/**/*.tsx"),
                  call("base", "find_files", pattern="P?nel.tsx"),
                  call("hidden", "find_files", pattern=".env"),
                  call("missing", "find_files", pattern="absent-*.mx")]],
        "find-limited": [[call("limit", "find_files", pattern="*.tsx", limit=1),
                          call("escape", "find_files", pattern="../*.txt")]],
        "search": [[call("all", "search_text", query="key-[0-9]+"),
                    call("scoped", "search_text", query="key-[0-9]+", path="src/nested"),
                    call("case", "search_text", query="^key-[0-9]+$", ignore_case=False),
                    call("search-limit", "search_text", query="key-[0-9]+", limit=1)]],
        "search-denied": [[call("bad-expression", "search_text", query="["),
                           call("linked-search", "search_text", query="key", path="linked-root"),
                           call("outside-search", "search_text", query="key", path="../")]],
        "metadata": [[call("root", "workspace_info"), call("info", "file_info", path="exact-limit.txt"),
                      call("dense", "file_info", path="many-lines.txt"), call("binary-info", "file_info", path="binary")]],
        "metadata-types": [[call("large-info", "file_info", path="over-limit.txt"), call("root-info", "file_info", path=".")]],
        "metadata-denied": [[call("linked-info", "file_info", path="outside-link.txt"),
                             call("bad-info", "file_info", path=str(outside))]],
        "denied": [[call("outside", "read_file", path=str(outside)), call("linked", "read_file", path="outside-link.txt"),
                    call("binary", "read_file", path="binary"), call("oversize", "read_file", path="over-limit.txt")]],
        "no-window": [[call("not-admitted", "read_file", path="report.txt")]],
        "unconfirmed": [],
        "tools-off": [],
        "replaced": [[call("replaced", "read_file", path="report.txt")]],
    })
    with provider(scenarios) as (url, requests), packaged_server(bundle, room, environment, use_fixture_exchange=True) as port:
        create_threads(port, "primary", "unconfirmed")
        choose(port, exchange, "primary", workspace)
        model = add_source(port, url, MODEL)
        read = Turn(port, model, "read", mode="read", owner=OWNER)
        read.finish()
        assert {"read_file", "list_directory"} <= names(requests["read"][0])
        listing, excerpt, exact = [row["content"] for row in tool_results(requests["read"][-1])]
        assert listing.startswith(".:\n") and "folder/" in listing and "report.txt\t" in listing
        assert excerpt == "2\tLocal ☀ excerpt" and exact == "2\tZ"
        assert [activity["status"] for activity in read.activities()] == ["running", "done"] * 3
        assert all(activity["serverName"] == "Workspace" and activity["tier"] == "read" for activity in read.activities())

        discovered = Turn(port, model, "find", mode="read", owner=OWNER)
        discovered.finish()
        assert "find_files" in names(requests["find"][0])
        nested, base, hidden, missing = [row["content"] for row in tool_results(requests["find"][-1])]
        assert set(nested.splitlines()) == {"src/Direct.TSX", "src/nested/Panel.tsx"}, nested
        assert base == "src/nested/Panel.tsx" and hidden == "src/.env" and missing == "No files matched absent-*.mx."
        assert all(activity["tier"] == "read" for activity in discovered.activities()), discovered.activities()
        Turn(port, model, "find-limited", mode="read", owner=OWNER).finish()
        limited, escape = [row["content"] for row in tool_results(requests["find-limited"][-1])]
        assert len([line for line in limited.splitlines() if line.startswith("src/")]) == 1, limited
        assert "outside.txt" not in escape and not escape.startswith("src/"), escape

        search = Turn(port, model, "search", mode="read", owner=OWNER)
        search.finish()
        assert "search_text" in names(requests["search"][0])
        all_hits, scoped, case, maximum = [row["content"] for row in tool_results(requests["search"][-1])]
        assert set(all_hits.splitlines()) == {"src/Direct.TSX:2: Key-01", "src/Direct.TSX:3: key-02",
                                              "src/nested/Panel.tsx:1: KEY-03"}, all_hits
        assert scoped == "src/nested/Panel.tsx:1: KEY-03" and case == "src/Direct.TSX:3: key-02"
        assert len(maximum.splitlines()) == 2 and "more lines may match" in maximum, maximum
        assert all(activity["tier"] == "read" for activity in search.activities()), search.activities()
        Turn(port, model, "search-denied", mode="read", owner=OWNER).finish()
        bad_query, linked_root, outside_root = [row["content"] for row in tool_results(requests["search-denied"][-1])]
        assert ("character class" in bad_query and "Could not search that directory" in linked_root
                and "safe workspace-relative path" in outside_root), (bad_query, linked_root, outside_root)

        metadata = Turn(port, model, "metadata", mode="read", owner=OWNER)
        metadata.finish()
        assert {"workspace_info", "file_info"} <= names(requests["metadata"][0])
        home, info, dense, binary = [row["content"] for row in tool_results(requests["metadata"][-1])]
        Turn(port, model, "metadata-types", mode="read", owner=OWNER).finish()
        large, root_info = [row["content"] for row in tool_results(requests["metadata-types"][-1])]
        assert home.startswith(f"workspace: {workspace}\n\ntop level:\n") and "folder/" in home and ".hidden" not in home, home
        assert info == "path: exact-limit.txt\ntype: file\nsize: 2097152 bytes\nmodified: 2024-01-01T00:00:00.125Z\nlines: 2", info
        assert dense.endswith("lines: 2097152"), dense
        assert binary.endswith("content: binary"), binary
        assert "size: 2097153 bytes" in large and "lines:" not in large, large
        assert root_info.startswith("path: .\ntype: directory\nsize:"), root_info
        assert all(activity["tier"] == "read" for activity in metadata.activities()), metadata.activities()
        Turn(port, model, "metadata-denied", owner=OWNER).finish()
        linked, external = [row["content"] for row in tool_results(requests["metadata-denied"][-1])]
        assert "Could not inspect" in linked and "outside the confirmed workspace" in external, (linked, external)

        denied = Turn(port, model, "denied", owner=OWNER)
        denied.finish()
        results = [row["content"] for row in tool_results(requests["denied"][-1])]
        assert "outside the confirmed workspace" in results[0]
        assert "Could not read" in results[1] and "UTF-8 text" in results[2] and "2 MiB" in results[3]
        assert all("Not under the chosen root" not in item for item in results)
        assert all(activity["status"] != "done" for activity in denied.activities())

        anonymous = Turn(port, model, "no-window")
        anonymous.finish()
        assert [activity["status"] for activity in anonymous.activities()] == ["denied"]
        Turn(port, model, "unconfirmed", thread="unconfirmed", owner=OWNER).finish()
        Turn(port, model, "tools-off", tools=False, owner=OWNER).finish()
        for reason in ("no-window", "unconfirmed", "tools-off"):
            assert {"read_file", "list_directory", "workspace_info", "file_info", "find_files", "search_text"}.isdisjoint(names(requests[reason][0]))
        Turn(port, model, "replaced", owner=OWNER).finish()
        replaced = tool_results(requests["replaced"][-1])[0]["content"]
        assert "confirmed workspace changed" in replaced and "Replaced workspace private content" not in replaced


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="antimatter-workspace-read-tools-") as scratch:
        verify(options.package.resolve(strict=True), Path(scratch))
    print("Workspace model read tools verified native scope, line ranges, directory entries, and replaced roots.")
