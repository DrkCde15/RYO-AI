"""Contratos workers/v1: JSON Schemas, fixtures, modelos Python e paridade Go."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import ValidationError as PydanticValidationError

from core.workers import contracts
from core.workers.contracts import (
    SCHEMA_DIR,
    SCHEMA_NAMES,
    SCHEMA_VERSION,
    WorkerCancellation,
    WorkerHeartbeat,
    WorkerJob,
    WorkerResult,
    WorkerResultError,
    load_schema,
    validate_payload,
)

ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = SCHEMA_DIR / "fixtures"
VALID_DIR = FIXTURES_DIR / "valid"
INVALID_DIR = FIXTURES_DIR / "invalid"
GO_CONTRACTS = ROOT / "workers" / "go" / "contracts" / "contracts.go"

MODEL_BY_KIND = {
    "job": WorkerJob,
    "result": WorkerResult,
    "heartbeat": WorkerHeartbeat,
    "cancellation": WorkerCancellation,
}


def _fixtures(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.json"))


def _kind(path: Path) -> str:
    return path.name.split(".", 1)[0]


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", SCHEMA_NAMES)
def test_schema_files_are_valid_draft_2020_12(name):
    schema = load_schema(name)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == f"https://ryo.ai/contracts/workers/v1/{name}.schema.json"
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema.get("properties"), f"{name}: properties vazias"
    assert schema.get("required"), f"{name}: required vazio"
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:  # pragma: no cover - mensagem de diagnóstico
        pytest.fail(f"schema {name} inválido: {exc}")


def test_unknown_schema_name_is_rejected():
    with pytest.raises(ValueError):
        load_schema("../job")
    with pytest.raises(ValueError):
        load_schema("unknown")


@pytest.mark.parametrize("path", _fixtures(VALID_DIR), ids=lambda p: p.name)
def test_valid_fixtures_pass_schema_and_pydantic(path):
    kind = _kind(path)
    data = _load(path)

    validate_payload(data, kind)

    model_cls = MODEL_BY_KIND[kind]
    model = model_cls.model_validate(data)

    # Round-trip do modelo Pydantic também respeita o JSON Schema.
    dumped = model.model_dump(mode="json", exclude_none=True)
    validate_payload(dumped, kind)


@pytest.mark.parametrize("path", _fixtures(INVALID_DIR), ids=lambda p: p.name)
def test_invalid_fixtures_fail_schema_and_pydantic(path):
    kind = _kind(path)
    data = _load(path)

    with pytest.raises(Exception) as schema_error:
        validate_payload(data, kind)
    assert schema_error.type.__name__ == "ValidationError"

    with pytest.raises(PydanticValidationError):
        MODEL_BY_KIND[kind].model_validate(data)


def test_valid_and_invalid_fixtures_cover_all_contracts():
    assert VALID_DIR.is_dir() and INVALID_DIR.is_dir()
    valid_kinds = {_kind(p) for p in _fixtures(VALID_DIR)}
    invalid_kinds = {_kind(p) for p in _fixtures(INVALID_DIR)}
    assert valid_kinds == set(SCHEMA_NAMES)
    assert invalid_kinds == set(SCHEMA_NAMES)
    assert len(_fixtures(INVALID_DIR)) >= 15


def test_semantic_rules_not_expressible_in_schema():
    base_result = {
        "schema_version": "v1",
        "job_id": "j1",
        "status": "succeeded",
        "attempt": 1,
        "started_at": "2026-12-18T12:00:05Z",
        "finished_at": "2026-12-18T12:00:01Z",
        "duration_ms": 100,
        "output": {"ok": True},
    }
    # O JSON Schema aceita a ordem dos timestamps; o modelo Pydantic rejeita.
    validate_payload(base_result, "result")
    with pytest.raises(PydanticValidationError):
        WorkerResult.model_validate(base_result)

    with pytest.raises(PydanticValidationError):
        WorkerResult.model_validate(
            {**base_result, "started_at": "2026-12-18T12:00:00", "finished_at": "2026-12-18T12:00:01"}
        )


def test_job_priority_default_and_metadata_errors():
    minimal = _load(VALID_DIR / "job.minimal.json")
    job = WorkerJob.model_validate(minimal)
    assert job.priority is None
    assert job.effective_priority == 50

    full = WorkerJob.model_validate(_load(VALID_DIR / "job.rag_ingest.json"))
    assert full.effective_priority == 50

    with pytest.raises(PydanticValidationError):
        WorkerJob.model_validate({**minimal, "priority": 101})
    with pytest.raises(PydanticValidationError):
        WorkerJob.model_validate({**minimal, "metadata": {"tenant": 123}})


def test_python_schema_version_matches_contract():
    assert SCHEMA_VERSION == "v1"
    assert all("schema_version" in load_schema(name)["required"] for name in SCHEMA_NAMES)


# ---------------------------------------------------------------------------
# Paridade Go <-> JSON Schema <-> Pydantic
# ---------------------------------------------------------------------------

_STRUCT_RE = re.compile(r"type\s+(\w+)\s+struct\s*\{(.*?)\n\}", re.S)
_GO_FIELD_RE = re.compile(
    r'^\s*[A-Z]\w*\s+[^`\n]+`json:"([^",]+)(,omitempty)?"`\s*$',
    re.M,
)


def _parse_go_structs(source: str) -> dict[str, dict[str, bool]]:
    structs: dict[str, dict[str, bool]] = {}
    for name, body in _STRUCT_RE.findall(source):
        fields: dict[str, bool] = {}
        for json_name, omitempty in _GO_FIELD_RE.findall(body):
            fields[json_name] = bool(omitempty)
        structs[name] = fields
    return structs


def _pydantic_fields(model_cls) -> tuple[set[str], set[str]]:
    properties = set(model_cls.model_fields)
    required = {
        name
        for name, field in model_cls.model_fields.items()
        if field.is_required()
    }
    return properties, required


@pytest.mark.parametrize(
    ("kind", "go_struct", "model_cls"),
    [
        ("job", "Job", WorkerJob),
        ("result", "Result", WorkerResult),
        ("heartbeat", "Heartbeat", WorkerHeartbeat),
        ("cancellation", "Cancellation", WorkerCancellation),
    ],
)
def test_go_pydantic_and_schema_parity(kind, go_struct, model_cls):
    assert GO_CONTRACTS.is_file(), f"arquivo Go ausente: {GO_CONTRACTS}"
    go_structs = _parse_go_structs(GO_CONTRACTS.read_text(encoding="utf-8"))
    assert go_struct in go_structs, f"struct Go {go_struct} não encontrada"

    schema = load_schema(kind)
    schema_props = set(schema["properties"])
    schema_required = set(schema["required"])

    go_fields = go_structs[go_struct]
    go_props = set(go_fields)
    go_required = {name for name, omitempty in go_fields.items() if not omitempty}

    py_props, py_required = _pydantic_fields(model_cls)

    assert go_props == schema_props, f"{kind}: propriedades Go divergem do schema"
    assert py_props == schema_props, f"{kind}: propriedades Pydantic divergem do schema"
    assert go_required == schema_required, f"{kind}: required Go diverge do schema"
    assert py_required == schema_required, f"{kind}: required Pydantic diverge do schema"


def test_go_error_struct_matches_schema_and_pydantic():
    go_structs = _parse_go_structs(GO_CONTRACTS.read_text(encoding="utf-8"))
    error_schema = load_schema("result")["properties"]["error"]

    go_fields = go_structs["ResultError"]
    assert set(go_fields) == set(error_schema["properties"])
    assert {name for name, omitempty in go_fields.items() if not omitempty} == set(
        error_schema["required"]
    )

    py_props, py_required = _pydantic_fields(WorkerResultError)
    assert py_props == set(error_schema["properties"])
    assert py_required == set(error_schema["required"])


def test_go_schema_version_constant_matches():
    source = GO_CONTRACTS.read_text(encoding="utf-8")
    assert re.search(r'const\s+SchemaVersion\s*=\s*"v1"', source)
    assert contracts.SCHEMA_VERSION == "v1"
