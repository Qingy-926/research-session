import hashlib
import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest


ROOT = Path(__file__).resolve().parents[1]
PACK = b"# Candidate\r\n<!-- research-example -->\r\n```text\r\nexample\r\n```\r\n"


@pytest.fixture
def recipe(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"evidence\n")
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps({"review_id": "candidate", "files": [
        {"path": "source.txt", "sha256": hashlib.sha256(b"evidence\n").hexdigest()},
    ]}), encoding="utf-8")
    jobs = []
    for number in (1, 2):
        draft = tmp_path / f"draft-{number}.md"
        draft.write_bytes(PACK)
        jobs.append({"draft": draft.name, "inputs": inputs.name, "output": f"pack-{number}.md"})
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps(jobs), encoding="utf-8")
    return path


def run_prepare(*args, cwd=ROOT):
    result = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "research_session", "review", "prepare", *map(str, args)],
                            cwd=cwd, env=dict(os.environ, PYTHONPATH=str(ROOT)), capture_output=True, encoding="utf-8", timeout=30)
    assert result.stdout, result.stderr
    return result.returncode, json.loads(result.stdout)


def test_prepare_accepts_a_single_draft_without_a_recipe(recipe):
    args = ["--draft", "draft-1.md", "--inputs", "inputs.json", "--output", "pack.md"]
    code, result = run_prepare(*args, cwd=recipe.parent)
    assert code == 0 and not result["gate_passed"]
    assert (recipe.parent / "pack.md").read_bytes() == PACK
    assert (recipe.parent / "pack.md").stat().st_nlink == 1


def test_prepare_builds_inputs_and_pack_from_selected_evidence(recipe):
    root = recipe.parent
    code, result = run_prepare("--draft", "draft-1.md", "--output", "pack.md",
                               "--inputs", "new.json", "--review-id", "point-1",
                               "--input", "source.txt", "--subject", "source.txt", cwd=root)
    assert code == 0, result
    assert not result["gate_passed"] and not result["request_started"]
    assert (root / "pack.md").read_bytes() == PACK
    raw = (root / "new.json").read_bytes()
    assert result["packs"][0]["inputs_sha256"] == hashlib.sha256(raw).hexdigest()
    assert json.loads(raw) == {
        "review_id": "point-1", "review_subject": str(root / "source.txt"),
        "files": [{"path": str(root / "source.txt"),
                   "sha256": hashlib.sha256(b"evidence\n").hexdigest()}],
    }


def test_prepare_with_new_inputs_rejects_unbound_source_before_publication(recipe):
    root = recipe.parent
    (root / "draft-1.md").write_bytes(b"```text\nnot a marked source or example\n```\n")
    code, result = run_prepare("--draft", "draft-1.md", "--output", "pack.md",
                               "--inputs", "new.json", "--review-id", "point-1",
                               "--input", "source.txt", cwd=root)
    assert code == 2 and "unbound code block" in result["error"]
    assert not (root / "pack.md").exists()
    assert not (root / "new.json").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows supports atomic no-replace rename")
def test_windows_publish_does_not_need_to_unlink_a_second_name_after_commit(tmp_path, monkeypatch):
    from research_session.review import evidence as review_evidence

    target = tmp_path / "pack.md"
    with monkeypatch.context() as patch:
        def refuse_unlink(*args, **kwargs):
            raise OSError("temporary pathname cannot be removed")

        patch.setattr(review_evidence.os, "unlink", refuse_unlink)
        review_evidence.publish_pack(target, PACK)

    assert target.read_bytes() == PACK
    assert target.stat().st_nlink == 1
    assert list(tmp_path.iterdir()) == [target]


def test_prepare_validates_and_publishes_a_batch_then_reuses_exact_outputs(recipe):
    code, result = run_prepare(recipe)
    assert code == 0, result
    assert result["gate_passed"] is False and result["request_started"] is False
    assert [pack["reused"] for pack in result["packs"]] == [False, False]
    for pack, number in zip(result["packs"], (1, 2)):
        target = recipe.parent / f"pack-{number}.md"
        assert Path(pack["output"]) == target
        assert target.read_bytes() == PACK
        assert pack["pack_sha256"] == hashlib.sha256(PACK).hexdigest()
        assert pack["inputs_sha256"] == hashlib.sha256((recipe.parent / "inputs.json").read_bytes()).hexdigest()

    code, replay = run_prepare(recipe)
    assert code == 0, replay
    assert [pack["reused"] for pack in replay["packs"]] == [True, True]


def test_published_pack_is_reported_and_reused_when_temp_link_cleanup_fails(recipe, monkeypatch):
    from research_session.review import evidence as review_evidence
    from research_session.review import prepare as review_prepare

    root = recipe.parent
    argv = ["review_prepare.py", "--draft", str(root / "draft-1.md"),
            "--inputs", str(root / "inputs.json"), "--output", str(root / "published.md")]
    original_unlink = os.unlink
    failed = False

    def unlink_once(path, *args, **kwargs):
        nonlocal failed
        if Path(path).name.startswith(".review-pack-") and Path(path).name.endswith(".pending") and not failed:
            failed = True
            raise PermissionError("injected post-publication cleanup failure")
        return original_unlink(path, *args, **kwargs)

    first_output = io.StringIO()
    posix_publish_os = SimpleNamespace(name="posix", link=os.link, unlink=unlink_once,
                                      fdopen=os.fdopen, fsync=os.fsync)
    with patch.object(sys, "argv", argv), patch.object(review_evidence, "os", posix_publish_os), \
            contextlib.redirect_stdout(first_output):
        first_code = review_prepare.main()
    first = json.loads(first_output.getvalue())
    target = root / "published.md"
    assert first_code == 0, first
    assert first["packs"][0]["published"] is True and first["packs"][0]["reused"] is False
    assert first["packs"][0]["cleanup_pending"]
    assert target.read_bytes() == PACK

    second_output = io.StringIO()
    with patch.object(sys, "argv", argv), contextlib.redirect_stdout(second_output):
        second_code = review_prepare.main()
    second = json.loads(second_output.getvalue())
    assert second_code == 0, second
    assert second["packs"][0]["published"] is True and second["packs"][0]["reused"] is True
    assert target.read_bytes() == PACK and target.stat().st_nlink == 1


def test_cleanup_failure_does_not_report_a_missing_published_target(tmp_path, monkeypatch):
    from research_session.review import evidence as review_evidence

    target = tmp_path / "pack.md"
    original_link = os.link

    def remove_published_target(source, destination):
        original_link(source, destination)
        target.unlink()

    def refuse_cleanup(path, *args, **kwargs):
        if Path(path).name.startswith(".review-pack-"):
            raise PermissionError("injected cleanup failure")
        return os.unlink(path, *args, **kwargs)

    posix_publish_os = SimpleNamespace(name="posix", link=remove_published_target,
                                       unlink=refuse_cleanup, fdopen=os.fdopen, fsync=os.fsync)
    with monkeypatch.context() as patch:
        patch.setattr(review_evidence, "os", posix_publish_os)
        with pytest.raises((FileNotFoundError, ValueError)):
            review_evidence.publish_pack(target, PACK)
    assert not target.exists()


@pytest.mark.parametrize("failure", ["unbound fence", "invalid UTF-8", "changed source",
                                     "conflicting output", "duplicate output", "bound output"])
def test_prepare_rejects_an_invalid_batch_before_writing_any_pack(recipe, failure):
    root = recipe.parent
    if failure == "unbound fence":
        (root / "draft-2.md").write_bytes(b"```text\nexample\n```\n")
    elif failure == "invalid UTF-8":
        (root / "draft-2.md").write_bytes(PACK.replace(b"\r\nexample", b"\r\n\xff"))
    elif failure == "changed source":
        (root / "source.txt").write_bytes(b"changed\n")
    elif failure == "conflicting output":
        (root / "pack-2.md").write_bytes(b"do not overwrite")
    else:
        jobs = json.loads(recipe.read_bytes())
        if failure == "bound output":
            (root / "source.txt").write_bytes(PACK)
            manifest = root / "inputs.json"
            inputs = json.loads(manifest.read_bytes())
            inputs["files"][0]["sha256"] = hashlib.sha256(PACK).hexdigest()
            manifest.write_text(json.dumps(inputs), encoding="utf-8")
            jobs[1]["output"] = "source.txt"
        else:
            jobs[1]["output"] = jobs[0]["output"]
        recipe.write_text(json.dumps(jobs), encoding="utf-8")

    code, result = run_prepare(recipe)
    assert code == 2, result
    assert result["packs"] == [] and result["request_started"] is False
    assert not (root / "pack-1.md").exists()
    if failure == "conflicting output":
        assert (root / "pack-2.md").read_bytes() == b"do not overwrite"
    else:
        assert not (root / "pack-2.md").exists()
    if failure == "bound output":
        assert (root / "source.txt").read_bytes() == PACK
