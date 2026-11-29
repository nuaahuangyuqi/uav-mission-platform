import json
import runpy
import shlex
import subprocess
import sys
from pathlib import Path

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


def test_session_keeps_latest_ten_and_flushes_foreground_logs(tmp_path: Path) -> None:
    launch = runpy.run_path(str(ROOT / "scripts/launch.py"))
    older = [tmp_path / f"20000101_0000{second:02d}" for second in range(11)]
    for path in older:
        path.mkdir()
    latest = tmp_path / "latest"
    latest.symlink_to(older[-1].name, target_is_directory=True)
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()

    session = launch["create_log_session"](tmp_path)
    assert latest.is_symlink() and latest.resolve() == session
    assert set(path for path in tmp_path.iterdir() if path.is_dir() and not path.is_symlink()) == {
        *older[2:], session, unrelated,
    }

    spec = launch["ServiceSpec"]("simulator", "127.0.0.1", 0, [
        sys.executable, "-c", "import sys; print('stdout'); sys.stderr.write('stderr')",
    ], tmp_path)
    assert launch["run_foreground"]([spec], session) == 1  # 测试子进程只输出日志，随后退出。
    assert (session / "simulator.log").read_bytes() == b"stdout\nstderr"
    assert (session / "combined.log").read_bytes() == b"[simulator] stdout\n[simulator] stderr\n"
