#!/usr/bin/env python3
# Copyright (C) 2008 - 2026 Execute Software. All rights reserved.
# SPDX-License-Identifier: MIT
"""Exercise the shared Linux and browser SDK selector without using a developer's SDK."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


HELPER = Path(__file__).resolve().parents[1] / "scripts/sdk-preflight.sh"
PROBE = """
. "$1"
antimatter_sdk_paths "$2"
printf '%s\\n' "$compiler" "$interpreter" "$builder" "$stdlib" "$nil_web" "$webview"
"""
TOOLS = ("nilcompiler", "nilinterpreter", "nilbuild")


def install(folder, standard):
    folder.mkdir(parents=True, exist_ok=True)
    for name in TOOLS:
        (folder / name).touch(mode=0o700)
    standard.mkdir(parents=True, exist_ok=True)
    (standard / "prelude.ny").touch()


class SDKPaths(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="NIL paths ")
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name)
        self.root = self.parent / "application"
        self.root.mkdir()

    def probe(self, **settings):
        return subprocess.run(
            ["sh", "-eu", "-c", PROBE, "sdk-test", HELPER, self.root], capture_output=True,
            text=True, env={"PATH": os.defpath, **settings},
        )

    def check(self, binaries, std, web, view, **settings):
        result = self.probe(**settings)
        self.assertEqual(result.returncode, 0, result.stderr)
        paths = [Path(line).resolve() for line in result.stdout.splitlines()]
        self.assertEqual(paths, [*(binaries / name for name in TOOLS), std, web, view])

    def test_siblings(self):
        for name in ("exec-nil-framework", "exec-nilf"):
            sdk = self.parent / name / "sdk"
            install(sdk, sdk / "nilstd")
            web, view = (self.parent / (name + suffix) for suffix in ("-web", "-webview"))
            web.mkdir()
            view.mkdir()
            self.check(sdk, sdk / "nilstd", web, view)

        local = self.root / "build"
        std = local / "deps/nil/nilstd/src"
        binaries = local / "nil-sdk/bin"
        install(binaries, std)
        for module in ("nil-web", "nil-webview"):
            (local / "deps" / module).mkdir()
        self.check(binaries, std, local / "deps/nil-web", local / "deps/nil-webview")
        self.check(sdk, sdk / "nilstd", web, view,
                   NIL_SDK=sdk, NIL_WEB_ROOT=web, NIL_WEBVIEW_ROOT=view)

    def test_source_checkout(self):
        root = self.parent / "exec-nilf"
        std = root / "nilstd/src"
        web, view = self.parent / "exec-nilf-web", self.parent / "exec-nilf-webview"
        for module in TOOLS:
            (root / module).mkdir(parents=True)
        for suffix in ("build/cmake/bin", ".execute/djinn-void/cmake/bin", "build/bin"):
            install(root / suffix, std)
            self.check(root / suffix, std, web, view)
        self.check(root / "build/bin", std, web, view, NIL_SDK=root / "build")

    def test_matching_djinn_package(self):
        root = self.parent / "exec-nilf"
        web, view = self.parent / "exec-nilf-web", self.parent / "exec-nilf-webview"
        cache = root / ".execute/djinn-void/packages"
        installed = root / "sdk"
        install(installed, installed / "nilstd")
        version = root / "VERSION"
        version.write_text("1.2.3\n")
        stale = cache / "nilf-v9.9.9"
        install(stale, stale / "nilstd")
        self.check(installed, installed / "nilstd", web, view)
        for prefix in ("nil-framework-v", "nilf-v"):
            selected = cache / (prefix + "1.2.3")
            install(selected, selected / "nilstd")
            self.check(selected, selected / "nilstd", web, view)
        (selected / "nilinterpreter").chmod(0o600)
        alternative = cache / "nil-framework-v1.2.3"
        self.check(alternative, alternative / "nilstd", web, view)
        (selected / "nilinterpreter").chmod(0o700)
        self.check(installed, installed / "nilstd", web, view, NIL_SDK=installed)
        version.write_text("1.2.3\n9.9.9\n")
        self.check(installed, installed / "nilstd", web, view)
        version.unlink()
        version.symlink_to(root / "other")
        (root / "other").write_text("9.9.9")
        self.check(installed, installed / "nilstd", web, view)

    def test_explicit_overrides_are_authoritative(self):
        selected = self.parent / "overrides"
        overrides = dict(zip(("NIL_COMPILER", "NIL_INTERPRETER", "NIL_BUILDER",
                              "NIL_STD", "NIL_WEB_ROOT", "NIL_WEBVIEW_ROOT"),
                             [selected / name for name in (*TOOLS, "stdlib", "web", "view")]))
        self.check(selected, selected / "stdlib", selected / "web", selected / "view", **overrides)

    def test_missing_submodule(self):
        root = self.parent / "exec-nilf"
        (root / "nilstd").mkdir(parents=True)
        (root / "nilf.units.json").write_text("{}")
        for settings in ({}, {"NIL_STD": root / "nilstd/src"}):
            result = self.probe(**settings)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("git submodule update --init --recursive", result.stderr)
            self.assertIn("exec-nilf", result.stderr)


if __name__ == "__main__":
    unittest.main()
