import json
import shlex
import subprocess
import sys

import pytest

from test_e2e_decoupled_sim import ROOT


@pytest.mark.parametrize(("preset", "tags"), [
    ("cargo_delivery", ["rgbd_camera", "cargo_dropper"]),
    ("search", ["rgbd_camera"]),
])
def test_pybullet_dry_run_passes_preset_payloads(preset: str, tags: list[str]) -> None:
    result = subprocess.run(
        [sys.executable, "scripts/launch.py", "--preset", preset, "--dry-run", "--only", "simulator"],
        cwd=ROOT, check=True, capture_output=True, text=True, timeout=10,
    )
    (command,) = (line.partition("CMD: ")[2] for line in result.stdout.splitlines() if "CMD: " in line)
    args = shlex.split(command)
    assert json.loads(args[args.index("--drone-payloads") + 1]) == {"uav_1": tags, "uav_2": tags}
    assert ("投送机=uav_1, uav_2" if "cargo_dropper" in tags else "投送机=无") in result.stdout
