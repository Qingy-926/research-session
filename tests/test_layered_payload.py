import io
import json
import re
import zipfile
from pathlib import Path

import pytest

from tools import package_release as release


@pytest.fixture(scope="module")
def installed_archive():
    files = release.collect_files(release.ROOT)
    return release.build_archive(release.ROOT, files)


@pytest.fixture
def installed(tmp_path, installed_archive):
    root = tmp_path / "installed" / "8.0.0"
    with zipfile.ZipFile(io.BytesIO(installed_archive)) as archive:
        archive.extractall(root)
    return root


def test_release_contains_resolvable_workflow_skill_and_role_entries(installed):
    release.verify_layered_payload(installed)


@pytest.mark.parametrize("target", [
    "workflows/idea-to-prereg/WORKFLOW.md",
    "roles/reviewer/ROLE.md",
    "references/methods/research-verify.md",
])
def test_installed_entry_rejects_missing_body(installed, target):
    (installed / target).unlink()
    with pytest.raises(release.PackageError, match=f"missing entry target: {re.escape(target)}"):
        release.verify_layered_payload(installed)


def test_installed_entry_rejects_external_body_even_when_present(installed):
    (installed.parent / "decoy.md").write_text("# Other version", encoding="utf-8")
    entry = installed / "skills/idea-to-prereg/SKILL.md"
    text = entry.read_text(encoding="utf-8")
    entry.write_text(text.replace("../../workflows/idea-to-prereg/WORKFLOW.md", "../../../decoy.md"),
                     encoding="utf-8")
    with pytest.raises(release.PackageError, match="invalid entry target"):
        release.verify_layered_payload(installed)


def test_installed_workflow_exposes_each_stage_and_uses_one_resume_contract(installed):
    contract = json.loads((installed / "contracts/workflow-stages.v1.json").read_bytes())
    assert set(contract["workflows"]) == set(release.WORKFLOW_IDS)
    for workflow, spec in contract["workflows"].items():
        source = installed / "workflows" / workflow / "WORKFLOW.md"
        text = source.read_text(encoding="utf-8")
        assert text.splitlines()[0] == f"# {spec['title']}"
        assert re.findall(r"(?m)^\| `([^`]+)` \|", text) == spec["stages"]
        resume = re.search(r"\]\(([^)]+/workflow-resume\.md)\)", text)
        assert resume and (source.parent / resume[1]).resolve() == installed / Path(
            "references/entry/workflow-resume.md"
        )
    resume_text = (installed / "references/entry/workflow-resume.md").read_text(encoding="utf-8")
    assert contract["resume"]["entry"] in resume_text
    assert contract["resume"]["linked_task_file"] in resume_text
