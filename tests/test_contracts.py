import argparse
import ast
import graphlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract_support

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
SCRIPTS = ROOT / "scripts"
CONTRACT_FILES = ("provider-adapter.v1.json", "run-manifest.v1.json", "recovery.v1.json")


def load_script(module_name, filename):
    spec = importlib.util.spec_from_file_location(module_name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def contract(name):
    return json.loads((CONTRACTS / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def dispatch():
    return load_script("contracts_audit_dispatch", "audit_dispatch.py")


@pytest.fixture(scope="module")
def manifest_module():
    return load_script("contracts_run_manifest", "run_manifest.py")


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
        dispatch._provider_config(args)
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
    graph = {}
    for path in [SCRIPTS / "audit_dispatch.py", *SCRIPTS.glob("review_*.py")]:
        tree = ast.parse(path.read_bytes())
        imports = {item.name for node in ast.walk(tree) if isinstance(node, ast.Import) for item in node.names}
        imports.update(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom))
        assert "audit_dispatch" not in imports, path.name
        graph[path.stem] = {name for name in imports if name and name.startswith("review_")}
    return graph


def test_review_layers_are_acyclic_and_do_not_import_dispatch():
    graphlib.TopologicalSorter(review_dependencies()).prepare()


def test_review_components_covered_by_both_inventories(dispatch):
    import rule_sources
    components = set(rule_sources.REVIEW_COMPONENTS)
    graph = review_dependencies()
    reachable = {"audit_dispatch", "review_format", "review_prepare"}
    for module in reversed(list(graphlib.TopologicalSorter(graph).static_order())):
        if module in reachable:
            reachable.update(graph[module])
    assert {name + ".py" for name in reachable} <= set(dispatch.review_evidence.MATERIAL_TOOLCHAIN)
    assert {"scripts/" + name for name in components} <= set(rule_sources.RULE_FILES)
    assert all((SCRIPTS / name).is_file() for name in components)


def test_recovery_enums_match_the_scripts_real_output():
    recovery = contract("recovery.v1.json")
    dispatch_text = "\n".join((SCRIPTS / filename).read_text(encoding="utf-8") for filename in (
        "audit_dispatch.py", "review_maintenance.py", "review_transport.py", "review_local.py", "review_publication.py",
    ))
    # Receipt context stages describe the review, not CLI/error stages.
    context_stages = set(contract("review-context.v1.json")["review_stages"])
    stages = set(re.findall(r'"stage":\s*"([a-z_]+)"', dispatch_text))
    stages |= set(re.findall(r'_(?:fail|validation)\(\s*"([a-z_]+)"', dispatch_text))
    stages -= context_stages
    assert stages == set(recovery["dispatch_stages"])
    ledger_text = "\n".join((SCRIPTS / name).read_text(encoding="utf-8") for name in (
        "review_ledger.py", "review_claim.py", "review_history.py",
    ))
    ledger_stages = set(re.findall(r'return\s+\("([a-z_]+)",', ledger_text))
    assert ledger_stages == set(recovery["ledger_stages"])
    assert set(recovery["error_stages"]) <= stages | ledger_stages
    assert set(recovery["recovery_stages"]) <= stages
    assert set(recovery["fixture_stages"]) <= stages
    for code in recovery["provider_error_codes"]:
        assert '"%s"' % code in dispatch_text
    continuity_text = (SCRIPTS / "review_continuity.py").read_text(encoding="utf-8")
    for disposition in recovery["receipt_dispositions"]:
        literal = '"%s"' % disposition
        assert literal in dispatch_text or literal in continuity_text, disposition
