import argparse
import ast
import graphlib
import json
import re
from importlib.util import resolve_name
from pathlib import Path

import pytest

import contract_support
from support import load_package

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
PACKAGE = ROOT / "research_session"
REVIEW_DIR = PACKAGE / "review"
CONTRACT_FILES = ("provider-adapter.v1.json", "run-manifest.v1.json", "recovery.v1.json")


def contract(name):
    return json.loads((CONTRACTS / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def dispatch():
    return load_package("audit_dispatch")


@pytest.fixture(scope="module")
def manifest_module():
    return load_package("run_manifest")


def test_contract_files_declare_their_version_and_id():
    assert (CONTRACTS / "README.md").is_file()
    for name in CONTRACT_FILES:
        data = contract(name)
        assert data["contract_version"] == "v1", name
        assert data["$id"] == "https://github.com/Qingy-926/research-session/contracts/" + name


def test_provider_schema_matches_the_keys_the_script_accepts(dispatch, tmp_path):
    schema = contract("provider-adapter.v1.json")
    assert set(schema["properties"]) == {"url", "model", "provider", "api_key_env"}
    assert schema["additionalProperties"] is False
    extra = tmp_path / "provider-extra.json"
    extra.write_text(json.dumps({"url": "https://provider.example/v1/responses", "shared_token": "x"}),
                     encoding="utf-8")
    args = argparse.Namespace(provider_config=str(extra), responses_url=None, port=None, api_key_env=None)
    with pytest.raises(dispatch.ProviderNotConfigured):
        dispatch.provider_config(args)
    assert contract_support.validate(schema, {"url": "https://provider.example/v1/responses",
                                              "model": "fixture-model", "provider": "fixture-provider",
                                              "api_key_env": "FIXTURE_PROVIDER_TOKEN"}) == []


def test_resolved_route_validates_against_the_provider_schema(dispatch):
    schema = contract("provider-adapter.v1.json")
    args = argparse.Namespace(
        provider_config=json.dumps({"url": "https://provider.example/v1/responses",
                                    "model": "fixture-review-model",
                                    "provider": "fixture-provider",
                                    "api_key_env": "FIXTURE_PROVIDER_TOKEN"}),
        responses_url=None, port=None, api_key_env=None)
    route = dispatch.responses_route(args, None)
    resolved = {"url": route["url"], "model": route["wire_model"], "provider": route["provider"],
                "api_key_env": route["api_key_env"]}
    assert contract_support.validate(schema, resolved) == []


def test_run_manifest_build_validates_and_round_trips(manifest_module, tmp_path):
    schema = contract("run-manifest.v1.json")
    receipt = tmp_path / "pack.md.review.json"
    receipt.write_text('{"schema": "synthetic"}\n', encoding="utf-8")
    reference = tmp_path / "evidence.md"
    reference.write_text("synthetic evidence\n", encoding="utf-8")
    payload = {"ok": True, "gate_passed": True, "receipt": str(receipt),
               "binding": {"files": [{"path": str(reference), "sha256": "0" * 64}],
                           "route": {"url": "https://provider.example/v1/responses",
                                     "wire_model": "fixture-review-model", "provider": "fixture-provider",
                                     "api_key_env": "FIXTURE_PROVIDER_TOKEN"}},
               "error": None}
    manifest = manifest_module.build(payload, 0, manifest_module.started_at())
    assert manifest["status"] == "gate_passed"
    assert contract_support.validate(schema, manifest) == []
    path = manifest_module.emit_for_run(tmp_path, manifest)
    assert json.loads(Path(path).read_text(encoding="utf-8")) == manifest
    completed = manifest_module.build({"ok": True}, 0, manifest_module.started_at())
    assert completed["status"] == "completed"
    assert contract_support.validate(schema, completed) == []
    assert completed["config_sha256"] is None


def review_dependencies():
    sources = {"research_session.audit_dispatch": PACKAGE / "audit_dispatch.py"}
    for path in REVIEW_DIR.glob("*.py"):
        name = "research_session.review" if path.stem == "__init__" else f"research_session.review.{path.stem}"
        sources[name] = path
    graph = {}
    for name, path in sources.items():
        package = name if path.stem == "__init__" else name.rpartition(".")[0]
        imports = set()
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                imports.update(item.name for item in node.names)
            elif isinstance(node, ast.ImportFrom):
                base = resolve_name("." * node.level + (node.module or ""), package)
                for item in node.names:
                    target = f"{base}.{item.name}"
                    imports.add(target if target in sources else base)
        assert not {"audit_dispatch", "research_session.audit_dispatch"} & imports, path
        assert not any(mod.startswith(("scripts", "review_")) for mod in imports), path
        graph[name] = imports & sources.keys()
    return graph


def test_review_layers_are_acyclic_and_do_not_import_dispatch():
    graphlib.TopologicalSorter(review_dependencies()).prepare()


def test_receipt_schemas_match_the_reader():
    from research_session.review import SCHEMA, LEGACY_SCHEMAS

    assert set(contract("review-context.v1.json")["receipt_schemas"]) == {SCHEMA, *LEGACY_SCHEMAS}


def test_recovery_enums_match_the_scripts_real_output():
    recovery = contract("recovery.v1.json")
    dispatch_text = "\n".join((PACKAGE / filename).read_text(encoding="utf-8") for filename in (
        "audit_dispatch.py", "review/maintenance.py", "review/transport.py", "review/local.py", "review/publication.py",
    ))
    # Receipt context stages describe the review, not CLI/error stages.
    context_stages = set(contract("review-context.v1.json")["review_stages"])
    stages = set(re.findall(r'"stage":\s*"([a-z_]+)"', dispatch_text))
    stages |= set(re.findall(r'_(?:fail|validation)\(\s*"([a-z_]+)"', dispatch_text))
    stages -= context_stages
    assert stages == set(recovery["dispatch_stages"])
    ledger_text = "\n".join((REVIEW_DIR / name).read_text(encoding="utf-8") for name in (
        "ledger.py", "claim.py", "history.py",
    ))
    ledger_stages = set(re.findall(r'return\s+\("([a-z_]+)",', ledger_text))
    assert ledger_stages == set(recovery["ledger_stages"])
    assert set(recovery["error_stages"]) <= stages | ledger_stages
    assert set(recovery["recovery_stages"]) <= stages
    assert set(recovery["fixture_stages"]) <= stages
    for code in recovery["provider_error_codes"]:
        assert '"%s"' % code in dispatch_text
    continuity_text = (REVIEW_DIR / "continuity.py").read_text(encoding="utf-8")
    for disposition in recovery["receipt_dispositions"]:
        literal = '"%s"' % disposition
        assert literal in dispatch_text or literal in continuity_text, disposition
