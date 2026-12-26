#!/usr/bin/env python3
"""Check Antimatter's real Linux counters through the Matrix bridge."""

import argparse
import math
import os
from pathlib import Path
import re
import tempfile
import time

from elf_package import packaged_server, private_env
from smoke import bridge, serve


def read_int(path):
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def check_rates(sample):
    assert 0 <= sample["cpu"]["usage"] <= 1
    assert len(sample["cpu"]["perCore"]) == sample["cpu"]["cores"]
    assert all(0 <= ratio <= 1 for ratio in sample["cpu"]["perCore"])
    assert math.isclose(sample["cpu"]["usage"], sum(sample["cpu"]["perCore"]) / sample["cpu"]["cores"])
    assert sample["diskIo"] is not None
    rates = list(sample["diskIo"].values())
    for interface in sample["network"]:
        assert interface["name"] != "lo"
        rates.extend((interface["rx"], interface["tx"]))
    assert all(math.isfinite(rate) and rate >= 0 for rate in rates)


def check_hardware(port, sample):
    observations = bridge(port, "device-memory:sample")
    assert observations["supported"] is True
    assert observations["sampledAt"] > 0
    expected = {}
    for entry in Path("/sys/class/drm").glob("card*"):
        if re.fullmatch(r"card\d+", entry.name):
            device = entry / "device"
            vram = read_int(device / "mem_info_vram_total")
            gtt = read_int(device / "mem_info_gtt_total")
            if vram is not None or gtt is not None:
                expected[entry.name] = (vram, gtt)
    assert {device["card"]: (device["vramTotal"], device["gttTotal"])
            for device in observations["devices"]} == expected
    expected_pages = read_int(Path("/sys/module/ttm/parameters/pages_limit"))
    if expected_pages is not None:
        assert observations["gttLimit"] == expected_pages * os.sysconf("SC_PAGE_SIZE")
    assert all(gpu["usage"] is None or 0 <= gpu["usage"] <= 1 for gpu in sample["gpus"])
    if Path("/sys/class/hwmon").is_dir():
        temperatures = [read_int(entry) for entry in Path("/sys/class/hwmon").glob("hwmon*/temp*_input")]
        if any(value is not None for value in temperatures):
            assert sample["temperatures"], sample
    for temperature in sample["temperatures"]:
        assert math.isfinite(temperature["celsius"])
        assert temperature["critical"] is None or 0 < temperature["critical"] < 200


def check(root, package):
    env = private_env(root / "runtime") | {"ANTIMATTER_STATE_DIR": str(root / "profile")}
    service = packaged_server(package, root, env) if package else serve(root / "profile", env)
    with service as port:
        bridge(port, "vitals:sample", "/etc/passwd", status=400)
        bridge(port, "device-memory:sample", {}, status=400)
        bridge(port, "vitals:sample", status=403, headers={"Origin": "https://invalid.example"})
        first = bridge(port, "vitals:sample")
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        assert first["platform"] == "linux"
        assert first["host"]["name"] == os.uname().nodename
        assert first["host"]["release"] == os.uname().release
        assert 0 <= uptime - first["host"]["uptimeSeconds"] < 5
        total = int(re.search(r"^MemTotal:\s+(\d+)", Path("/proc/meminfo").read_text(), re.MULTILINE)[1]) * 1024
        assert first["memory"]["total"] == total
        assert first["memory"]["used"] + first["memory"]["available"] == total
        assert first["cpu"]["cores"] > 0 and first["cpu"]["model"]
        assert first["cpu"]["perCore"] == [0] * first["cpu"]["cores"]
        assert first["diskIo"] is None and first["network"] == []
        for mount in first["mounts"]:
            stat = os.statvfs(mount["mount"])
            assert mount["total"] == stat.f_blocks * stat.f_frsize
            assert 0 <= mount["used"] <= mount["total"]
        check_hardware(port, first)
        time.sleep(0.4)
        second = bridge(port, "vitals:sample")
        assert second["at"] > first["at"] and second["host"]["uptimeSeconds"] > first["host"]["uptimeSeconds"]
        check_rates(second)
        # Ranking needs two incremental /proc scans. Allow both to finish on
        # hosts with thousands of visible processes during parallel ELF checks.
        deadline = time.monotonic() + 15
        sample = second
        while time.monotonic() < deadline and (not sample["processes"] or not sample["app"]):
            time.sleep(0.3)
            sample = bridge(port, "vitals:sample")
        assert sample["app"] and sample["app"][0]["type"] == "NIL server"
        assert sample["app"][0]["pid"] > 0 and sample["app"][0]["memory"] > 0
        assert 0 < len(sample["processes"]) <= 8
        assert sample["processes"] == sorted(sample["processes"], key=lambda process: (-process["cpu"], -process["memory"], process["pid"]))
        # Polling multiple panels rapidly should share one sample. An unusually
        # slow caller may cross the 250 ms window, so only require an exact match
        # when caller and request together were within the cache budget.
        fresh = bridge(port, "vitals:sample")
        start = time.time()
        cached = bridge(port, "vitals:sample")
        if (time.time() - fresh["at"] / 1000) < 0.25 and start >= fresh["at"] / 1000:
            assert cached == fresh
    print("Live Linux CPU, memory, disk, network, temperature and device counters passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="Test a relocated standalone ELF bundle")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="antimatter-vitals-") as scratch:
        check(Path(scratch), options.package and options.package.resolve())
