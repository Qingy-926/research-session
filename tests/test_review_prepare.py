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


SCRIPTS = Path(__file__).resolve().parents[1] / "skills/research-session/scripts"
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


def run_prepare(*args, cwd=SCRIPTS):
    result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(SCRIPTS / "review_prepare.py"), *map(str, args)],
                            cwd=cwd, capture_output=True, encoding="utf-8", timeout=30)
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


@pytest.fixture
def material_project(tmp_path):
    project = tmp_path / "project-999-materials"
    reviews = project / "01-资料" / "reviews"
    reviews.mkdir(parents=True)
    for name in ("methods", "results", "runner", "approval", "consumer"):
        (reviews / f"{name}.txt").write_bytes(f"{name} v1\n".encode())
    (reviews / "draft.md").write_bytes(b"# Review materials\n")
    return reviews


def prepare_materials(reviews, stem, *, previous=None, new_claim=False, target="registration"):
    claims = [
        {"id": "M1", "text": "The method supports the preregistered comparison.", "sources": ["methods.txt"]},
        {"id": "R1", "text": "The result uses the declared endpoint.", "sources": ["results.txt"]},
    ]
    if new_claim:
        claims[0]["text"] = "The method covers the secondary comparison too."
    manifest = reviews / f"{stem}.inputs.json"
    files = [reviews / f"{name}.txt" for name in ("methods", "results", "runner", "approval", "consumer")]
    manifest.write_text(json.dumps({"review_id": "comparison", "files": [
        {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in files
    ]}), encoding="utf-8")
    plan = reviews / f"{stem}.plan.json"
    plan.write_text(json.dumps({
        "point": 2, "target": target, "claims": claims, "toolchain": ["runner.txt"],
        "authorization": ["approval.txt"], "consumer": ["consumer.txt"],
    }), encoding="utf-8")
    args = ["--draft", "draft.md", "--inputs", manifest, "--output", f"{stem}.md", "--material-plan", plan]
    if previous is not None:
        args.extend(["--reuse-from", previous, "--expected-reuse-sha256",
                     hashlib.sha256(previous.read_bytes()).hexdigest()])
    return run_prepare(*args, cwd=reviews)


def test_incremental_prepare_reuses_one_source_and_keeps_full_binding(material_project):
    reviews = material_project
    code, baseline = prepare_materials(reviews, "initial")
    assert code == 0, baseline
    baseline_info = baseline["packs"][0]
    assert baseline_info["submitted_sources"] == 2 and baseline_info["reused_sources"] == 0
    snapshot = Path(baseline_info["material_snapshot"])
    frozen = snapshot.read_bytes()
    (reviews / "results.txt").write_bytes(b"results v2\n")

    code, incremental = prepare_materials(reviews, "incremental", previous=snapshot)
    assert code == 0, incremental
    pack = incremental["packs"][0]
    assert pack["submitted_sources"] == 1 and pack["reused_sources"] == 1
    assert len(json.loads(Path(pack["inputs"]).read_bytes())["files"]) == 5
    assert b"results v2\n" in Path(pack["output"]).read_bytes()
    assert b"methods v1\n" not in Path(pack["output"]).read_bytes()
    assert snapshot.read_bytes() == frozen
    assert not incremental["request_started"] and not incremental["gate_passed"]

    code, new_claim = prepare_materials(reviews, "new-claim", previous=snapshot, new_claim=True)
    assert code == 0, new_claim
    assert new_claim["packs"][0]["submitted_sources"] == 2
    assert b"methods v1\n" in (reviews / "new-claim.md").read_bytes()


@pytest.mark.parametrize("changed", ["runner", "approval", "consumer", "target", "draft"])
def test_incremental_prepare_rechecks_context_before_reusing_sources(material_project, changed):
    reviews = material_project
    code, baseline = prepare_materials(reviews, "initial")
    assert code == 0, baseline
    snapshot = Path(baseline["packs"][0]["material_snapshot"])
    if changed == "draft":
        (reviews / "draft.md").write_bytes(b"# A broader research conclusion\n")
    elif changed != "target":
        (reviews / f"{changed}.txt").write_bytes(b"replaced context\n")
    code, incremental = prepare_materials(reviews, "incremental", previous=snapshot,
                                          target="publication" if changed == "target" else "registration")
    assert code == 0, incremental
    assert incremental["packs"][0]["submitted_sources"] == 2
    assert incremental["packs"][0]["reused_sources"] == 0


def test_incremental_prepare_refuses_a_changed_baseline_pack(material_project):
    reviews = material_project
    code, baseline = prepare_materials(reviews, "initial")
    assert code == 0, baseline
    pack = baseline["packs"][0]
    Path(pack["output"]).write_bytes(b"# Different package")
    code, result = prepare_materials(reviews, "incremental", previous=Path(pack["material_snapshot"]))
    assert code == 2 and "baseline pack" in result["error"]
    assert not (reviews / "incremental.md").exists()


def dry_run_material_pack(reviews, stem, point=2):
    run = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(SCRIPTS / "audit_dispatch.py"),
         "--dry-run", "--point", str(point), "--pack", f"{stem}.md", "--inputs", f"{stem}.inputs.json",
         "--ledger-dir", str(reviews / "offline-ledger")],
        cwd=reviews, capture_output=True, encoding="utf-8", timeout=30,
    )
    assert run.stdout, run.stderr
    return run.returncode, json.loads(run.stdout)


def test_formal_dry_run_rechecks_reused_materials_and_supplies_evidence(material_project):
    reviews = material_project
    code, baseline = prepare_materials(reviews, "initial")
    assert code == 0, baseline
    pack = baseline["packs"][0]
    (reviews / "results.txt").write_bytes(b"results v2\n")
    code, incremental = prepare_materials(reviews, "incremental", previous=Path(pack["material_snapshot"]))
    assert code == 0, incremental
    code, emitted = dry_run_material_pack(reviews, "incremental")
    assert code == 0, emitted
    assert emitted["pack_lint"]["source_blocks"] == 1
    prompt_path = Path(emitted["prompt_path"])
    try:
        prompt = prompt_path.read_bytes()
        assert prompt.count(b"methods v1\n") == prompt.count(b"results v2\n") == 1
    finally:
        prompt_path.unlink()

    code, wrong_point = dry_run_material_pack(reviews, "incremental", point=1)
    assert code == 2 and "material reuse context" in wrong_point["error"]
    candidate = reviews / "incremental.md"
    original = candidate.read_bytes()
    candidate.write_bytes(original.replace(b"# Review materials", b"# New research claim", 1))
    code, changed_draft = dry_run_material_pack(reviews, "incremental")
    assert code == 2 and "material reuse context" in changed_draft["error"]
    candidate.write_bytes(original)
    Path(pack["output"]).write_bytes(b"# Different package")
    code, drifted = dry_run_material_pack(reviews, "incremental")
    assert code == 2 and "baseline pack" in drifted["error"]


def test_material_prepare_checks_draft_fences_before_adding_evidence(material_project):
    reviews = material_project
    (reviews / "draft.md").write_bytes(b"# Candidate\n<!-- research-example -->\n```\nunclosed example\n")
    code, result = prepare_materials(reviews, "initial")
    assert code == 2 and "unclosed example fence" in result["error"]
    assert not (reviews / "initial.md").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows supports atomic no-replace rename")
def test_windows_publish_does_not_need_to_unlink_a_second_name_after_commit(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import review_evidence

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
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import review_evidence
    import review_prepare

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
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import review_evidence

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
