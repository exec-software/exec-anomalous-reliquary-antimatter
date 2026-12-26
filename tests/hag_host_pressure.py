#!/usr/bin/env python3
"""Check exact HAG pressure edges against injected proc and hwmon readings."""

from argparse import ArgumentParser
from pathlib import Path
from shutil import copytree
import select
import subprocess
from tempfile import TemporaryDirectory

from elf_package import private_env

ROOT = Path(__file__).resolve().parents[1]
NO_TELEMETRY = "HAG could not read host memory and CPU temperature safeguards."
OVER_CPU = "HAG reached its CPU temperature limit."


def synthetic_hwmon(sysfs, index=0, driver="k10temp"):
    classes = sysfs / "class/hwmon"
    classes.mkdir(parents=True, exist_ok=True)
    relative = Path(f"devices/pci0000:00/0000:00:{18 + index}.3/hwmon/hwmon{index}")
    chip = sysfs / relative
    chip.mkdir(parents=True)
    (chip / "name").write_text(driver + "\n")
    (chip / "temp1_label").write_text("Tctl\n")
    (chip / "temp1_input").write_text("60000\n")
    (classes / chip.name).symlink_to(Path("../..") / relative)
    return chip


def verify(args, room, binary):
    fixture = room / "fixture.nil"
    flags = ["--emit-binary-nil"] if binary else []
    subprocess.run([args.compiler, "--quiet", "--no-bundle", *flags, "-I", args.stdlib, "-I", ROOT / "backend",
                    "-o", fixture, ROOT / "tests/hag_host_pressure.matrix"], timeout=90, check=True)
    proc, sysfs = (room / name for name in ("proc", "sys"))
    proc.mkdir(mode=0o700)
    chip = synthetic_hwmon(sysfs)
    other = synthetic_hwmon(sysfs, 1, driver="coretemp")
    (other / "temp1_input").write_text("150000\n")

    def sample(available=12582912, temperature=60000):
        (proc / "meminfo").write_text(f"MemTotal: 16777216 kB\nMemAvailable: {available} kB\nMemFree: 16777216 kB\n")
        (chip / "temp1_input").write_text(f"{temperature}\n")

    env = private_env(room / "environment") | {
        "HAG_TEST_PROC": str(proc), "HAG_TEST_CHIP": str(chip), "HAG_TEST_SYSFS": str(sysfs),
    }
    command = [args.package / "bin/nilinterpreter", "--no-ai", "--memory-mode=safe", fixture]

    def expect(mode, expected):
        ran = subprocess.run(command, env=env | {"HAG_TEST_MODE": mode}, capture_output=True, text=True, timeout=10, check=True)
        assert ran.stdout == expected + "\n" and not ran.stderr, (mode, expected, ran)

    def expect_changed(change):
        with subprocess.Popen(command, env=env | {"HAG_TEST_MODE": "pinned"}, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as run:
            try:
                assert select.select([run.stdout], [], [], 5)[0] and run.stdout.readline() == "ready\n"
                change()
                output, error = run.communicate("\n", timeout=5)
                assert (run.returncode, output, error) == (0, NO_TELEMETRY + "\n", ""), (output, error)
            finally:
                if run.poll() is None:
                    run.kill()

    sample()
    expect("start", "accepted 12884901888 60000")
    expect("quiet", "qualified 10")
    expect("interruption", "qualified 16")
    expect("skip-sample", "qualified 16")
    sample(12582911)
    expect("start", "HAG requires 12 GiB of available host memory.")
    expect("deadline", "refused 60 HAG requires 12 GiB of available host memory.")
    sample(temperature=60001)
    expect("start", OVER_CPU)
    sample(4194304, 89999)
    expect("active", "accepted 4294967296 89999")
    sample(4194303, 89999)
    expect("active", "HAG requires 4 GiB of available host memory.")
    sample(4194304, 90000)
    expect("active", OVER_CPU)
    sample(temperature=150001)
    expect("active", NO_TELEMETRY)

    sample()
    (proc / "meminfo").write_text("MemFree: 16777216 kB\n")
    expect("start", NO_TELEMETRY)
    (proc / "meminfo").write_text("MemAvailable: 12582912 kB\nMemAvailable: 0 kB\n")
    expect("start", NO_TELEMETRY)
    (proc / "meminfo").write_text("MemAvailable: 12582912 MB\n")
    expect("start", NO_TELEMETRY)
    (proc / "meminfo").write_text("MemAvailable: 9999999999999999 kB\n")
    expect("start", NO_TELEMETRY)
    sample()
    (chip / "temp1_label").write_text("Tdie\n")
    expect("start", NO_TELEMETRY)
    expect("quiet", f"refused 0 {NO_TELEMETRY}")
    (chip / "temp1_label").write_text("Tctl\n")
    (other / "name").write_text("k10temp\n")
    expect("start", NO_TELEMETRY)
    (other / "name").write_text("coretemp\n")
    duplicate = chip / "temp2_label"
    duplicate.write_text("Tctl\n")
    (chip / "temp2_input").write_text("60000\n")
    expect("start", NO_TELEMETRY)
    duplicate.unlink()
    reading = chip / "temp1_input"
    outside = room / "other-reading"
    reading.rename(outside)
    reading.symlink_to(outside)
    expect("start", NO_TELEMETRY)
    reading.unlink()
    outside.rename(reading)

    alias = sysfs / "class/hwmon/hwmon0"
    old_link = alias.readlink()

    def change_alias(target):
        alias.unlink()
        alias.symlink_to(target)

    escaped = room / "outside"
    copytree(chip, escaped)
    prefix_collision = sysfs / "devices-extra/fake"
    copytree(chip, prefix_collision)
    (sysfs / "devices/link").symlink_to(escaped, target_is_directory=True)
    for target in (escaped, "../../devices/../../outside", prefix_collision, "../../devices/link"):
        change_alias(target)
        expect("start", NO_TELEMETRY)
    change_alias(old_link)
    expect_changed(lambda: change_alias(chip))
    expect("start", "accepted 12884901888 60000")
    change_alias(old_link)
    expect_changed(lambda: (other / "name").write_text("k10temp\n"))
    (other / "name").write_text("coretemp\n")

    def change_selector():
        (chip / "temp1_label").write_text("Tdie\n")
        duplicate.write_text("Tctl\n")

    expect_changed(change_selector)
    (chip / "temp1_label").write_text("Tctl\n")
    duplicate.unlink()

    def replace_chip():
        retired = chip.with_name("retired")
        chip.rename(retired)
        copytree(retired, chip)

    expect_changed(replace_chip)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("package", "compiler", "stdlib"):
        parser.add_argument(f"--{name}", required=True, type=lambda value: Path(value).resolve(strict=True))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="am-hag-host-pressure-") as folder:
        for binary in (False, True):
            room = Path(folder) / ("binary" if binary else "text")
            room.mkdir(mode=0o700)
            verify(args, room, binary)
    print("Verified physical HAG hwmon discovery, changed sensor denial, and existing pressure boundaries.")
