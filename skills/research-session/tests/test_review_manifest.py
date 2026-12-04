"""Exercise local manifest creation through the CLI and its existing consumer."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
MANIFEST = [sys.executable, "-B", str(SCRIPTS / "review_manifest.py")]


def command(output, *inputs):
    files = [flag for item in inputs for flag in ("--input", str(item))]
    return [*MANIFEST, "--review-id", "stable-object", "--output", str(output), *files]


def test_generated_manifest_binds_verbatim_bytes_and_loads_in_existing_lint(tmp_path):
    output_directory = tmp_path / "reviews"
    output_directory.mkdir()
    output = output_directory / "inputs.json"
    pack = output_directory / "pack.md"
    pack.write_bytes(b"Review object description.\n")
    source = tmp_path / "source file.txt"
    source.write_bytes(b"evidence\r\n")
    binary = tmp_path / "artifact.bin"
    binary.write_bytes(b"\x00\xff")
    (tmp_path / "unlisted.txt").write_bytes(b"not declared")

    created = subprocess.run(command(output, source.name, binary), cwd=tmp_path, capture_output=True)
    assert created.returncode == 0, created.stderr
    assert json.loads(output.read_bytes()) == {
        "review_id": "stable-object",
        "files": [
            {"path": str(binary.resolve()), "sha256": hashlib.sha256(b"\x00\xff").hexdigest()},
            {"path": str(source.resolve()), "sha256": hashlib.sha256(b"evidence\r\n").hexdigest()},
        ],
    }

    lint = [sys.executable, "-B", str(SCRIPTS / "audit_dispatch.py"), "--lint-pack", "--pack",
            str(pack), "--point", "1", "--inputs", str(output)]
    checked = subprocess.run(lint, cwd=tmp_path, capture_output=True)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    binary.write_bytes(b"\x00\xaa")
    stale = subprocess.run(lint, cwd=tmp_path, capture_output=True)
    assert stale.returncode == 2, stale.stdout + stale.stderr
    assert json.loads(stale.stdout)["gate_passed"] is False


@pytest.mark.parametrize(
    ("extra", "error"),
    [((), b"--input"), (("missing.txt",), b"missing.txt"),
     (("./source.txt",), b"duplicate"), ((".",), b"regular file")],
)
def test_invalid_input_does_not_create_a_manifest(tmp_path, extra, error):
    source = tmp_path / "source.txt"
    source.write_bytes(b"evidence")
    output = tmp_path / "inputs.json"
    inputs = (source, *extra) if extra else ()
    result = subprocess.run(command(output, *inputs), cwd=tmp_path, capture_output=True)
    assert result.returncode == 2, result.stdout + result.stderr
    assert error in result.stderr
    assert not output.exists()


def test_existing_manifest_is_never_overwritten(tmp_path):
    output = tmp_path / "inputs.json"
    output.write_bytes(b"previous manifest")
    source = tmp_path / "source.txt"
    source.write_bytes(b"evidence")
    result = subprocess.run(command(output, source), cwd=tmp_path, capture_output=True)
    assert result.returncode == 2, result.stdout + result.stderr
    assert output.read_bytes() == b"previous manifest"


def test_concurrent_writers_publish_only_one_complete_manifest(tmp_path):
    output = tmp_path / "inputs.json"
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    processes = [
        subprocess.Popen(command(output, source), cwd=tmp_path, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
        for source in (first, second)
    ]
    for process in processes:
        process.communicate(timeout=15)
    codes = [process.returncode for process in processes]
    assert sorted(codes) == [0, 2]
    winner = (first, second)[codes.index(0)]
    assert json.loads(output.read_bytes()) == {
        "review_id": "stable-object",
        "files": [{"path": str(winner.resolve()), "sha256": hashlib.sha256(winner.read_bytes()).hexdigest()}],
    }
    assert set(tmp_path.iterdir()) == {output, first, second}
