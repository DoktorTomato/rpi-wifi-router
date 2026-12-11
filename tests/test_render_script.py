import json
import subprocess
import sys

from conftest import ROOT


def run(tmp_path, local, *args):
    path = tmp_path / "local.json"
    path.write_text(json.dumps(local), encoding="utf-8")
    command = [sys.executable, str(ROOT / "scripts" / "render.py"), "--local", str(path), *args]
    return subprocess.run(command, capture_output=True, text=True)


def test_renders_with_local_overrides(tmp_path):
    out = tmp_path / "out"
    result = run(tmp_path, {"profiles": {"router": {"wan_ssh": True}}}, "--out", str(out))
    assert result.returncode == 0, result.stderr
    assert b'comment "wan-ssh"' in (out / "etc" / "nftables.conf").read_bytes()


def test_old_local_json_stops_the_render(tmp_path):
    result = run(tmp_path, {"wifi": {"passphrase": "s3cret-old"}}, "--check")
    assert result.returncode == 2
    assert "unknown field: wifi" in result.stderr
    assert "s3cret" not in result.stderr
