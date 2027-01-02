import ast
import json
import tomllib
from pathlib import Path
from typing import Any

import pytest

from api import openapi_export
from api.errors import ERROR_CATALOG, _HTTP_ERRORS, error_responses
from api.main import create_app

_API_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = _API_ROOT.parents[1]
_OPENAPI_PATH = _API_ROOT / "openapi.json"
_PYPROJECT_PATH = _REPO_ROOT / "pyproject.toml"

# 明確列出所有端點預期的錯誤狀態碼；新增或異動端點錯誤時須同步更新此表與 openapi.json
_EXPECTED_ERROR_STATUSES: dict[tuple[str, str], set[str]] = {
    ("GET", "/healthz"): {"400", "500"},
    ("GET", "/readyz"): {"400", "500", "503"},
    ("POST", "/api/ingest/batch"): {"400", "408", "409", "413", "415", "422", "500", "503"},
    ("POST", "/api/pipeline/run"): {"400", "404", "409", "422", "500", "503"},
    ("GET", "/api/pipeline/runs"): {"400", "422", "500", "503"},
    ("GET", "/api/batches"): {"400", "422", "500", "503"},
    ("GET", "/api/quality/report"): {"400", "404", "409", "422", "500", "503"},
    ("GET", "/api/evaluation/report"): {"400", "404", "409", "422", "500", "503"},
    ("GET", "/api/vessels"): {"400", "422", "500", "503"},
    ("GET", "/api/vessels/{mmsi}/track"): {"400", "404", "422", "500", "503"},
    ("GET", "/api/detections"): {"400", "422", "500", "503"},
    ("GET", "/api/events"): {"400", "422", "500", "503"},
    ("GET", "/api/events/{event_id}"): {"400", "404", "422", "500", "503"},
    ("GET", "/api/events/{event_id}/correlations"): {"400", "404", "422", "500", "503"},
    ("GET", "/api/events/{event_id}/evidence"): {"400", "404", "422", "500", "503"},
    ("GET", "/api/events/{event_id}/dispositions/{disposition_id}"): {
        "400",
        "404",
        "422",
        "500",
        "503",
    },
    ("POST", "/api/events/{event_id}/disposition"): {"400", "404", "409", "422", "500", "503"},
    ("GET", "/api/stations"): {"400", "500", "503"},
    ("GET", "/api/models"): {"400", "500", "503"},
    ("GET", "/api/dashboard/summary"): {"400", "500", "503"},
    ("GET", "/api/quarantine"): {"400", "422", "500", "503"},
    ("GET", "/api/ais-sources/status"): {"400", "500", "503"},
    ("POST", "/api/ais-sources/mode"): {"400", "403", "422", "500", "503"},
    ("GET", "/api/ais-sources/coverage"): {"400", "500"},
    ("GET", "/api/ais-sources/regions"): {"400", "500"},
    ("GET", "/api/ais-sources/audit"): {"400", "500", "503"},
    ("POST", "/api/ontology/sync"): {"400", "404", "422", "500", "503"},
    ("GET", "/api/ontology/tracks"): {"400", "422", "500", "503"},
    ("POST", "/api/ontology/tracks/merge"): {"400", "404", "409", "422", "500", "503"},
    ("GET", "/api/ontology/tracks/{track_id}"): {"400", "404", "422", "500", "503"},
    ("GET", "/api/ontology/tracks/{track_id}/timeline"): {"400", "404", "422", "500", "503"},
    ("POST", "/api/ontology/tracks/{track_id}/status"): {"400", "404", "409", "422", "500", "503"},
    ("POST", "/api/ontology/tracks/{track_id}/split"): {"400", "404", "409", "422", "500", "503"},
    ("POST", "/api/ontology/lineage/{lineage_id}/revert"): {"400", "404", "409", "422", "500", "503"},
    ("GET", "/api/ontology/associations"): {"400", "422", "500", "503"},
    ("POST", "/api/ontology/associations/{association_id}/decision"): {"400", "404", "409", "422", "500", "503"},
    ("GET", "/api/ontology/emitters"): {"400", "422", "500", "503"},
    ("GET", "/api/ontology/assets"): {"400", "422", "500", "503"},
    ("GET", "/api/fusion/feature-dictionary"): {"400", "500"},
    ("POST", "/api/fusion/evaluate"): {"400", "422", "500"},
    ("POST", "/api/fusion/predict-track"): {"400", "422", "500", "503"},
    ("POST", "/api/fusion/analyze-risk"): {"400", "422", "500", "503"},
    ("GET", "/api/fusion/inferences"): {"400", "422", "500", "503"},
    ("GET", "/api/workflow/rbac/matrix"): {"400", "403", "500"},
    ("POST", "/api/workflow/cases"): {"400", "403", "404", "422", "500", "503"},
    ("GET", "/api/workflow/cases"): {"400", "403", "422", "500", "503"},
    ("POST", "/api/workflow/cases/escalate-sla"): {"400", "403", "422", "500", "503"},
    ("GET", "/api/workflow/cases/{case_id}"): {"400", "403", "404", "422", "500", "503"},
    ("POST", "/api/workflow/cases/{case_id}/transition"): {
        "400",
        "403",
        "404",
        "409",
        "422",
        "500",
        "503",
    },
    ("POST", "/api/workflow/cases/{case_id}/plans/recommend"): {
        "400",
        "403",
        "404",
        "422",
        "500",
        "503",
    },
    ("POST", "/api/workflow/plans/{plan_id}/approve"): {
        "400",
        "403",
        "404",
        "409",
        "422",
        "500",
        "503",
    },
    ("POST", "/api/workflow/plans/{plan_id}/reject"): {
        "400",
        "403",
        "404",
        "409",
        "422",
        "500",
        "503",
    },
    ("POST", "/api/workflow/tasks/{task_id}/execution"): {
        "400",
        "403",
        "404",
        "409",
        "422",
        "500",
        "503",
    },
    ("GET", "/api/workflow/audit"): {"400", "403", "422", "500", "503"},
    ("POST", "/api/replay/run"): {"400", "422", "500"},
    ("POST", "/api/replay/ab-compare"): {"400", "422", "500"},
    ("GET", "/api/audit/events"): {"400", "403", "422", "500", "503"},
}


def _schema() -> dict[str, Any]:
    return create_app().openapi()


_ERROR_CALL_NAMES = {"ApiError", "error_response"}


def _error_call_argument(node: ast.Call, position: int, keyword: str) -> ast.expr | None:
    """取得呼叫的第 position 個位置參數；沒有時改找同名的關鍵字參數。"""
    if len(node.args) > position:
        return node.args[position]
    for candidate in node.keywords:
        if candidate.arg == keyword:
            return candidate.value
    return None


def _literal_error_calls_in_source(source: str, filename: str) -> list[tuple[int, int, str]]:
    """掃描單一原始碼；位置與關鍵字兩種寫法都要讀，否則改用關鍵字的呼叫會逃過目錄比對。"""
    found: list[tuple[int, int, str]] = []
    for node in ast.walk(ast.parse(source, filename=filename)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (
            func.id
            if isinstance(func, ast.Name)
            else func.attr
            if isinstance(func, ast.Attribute)
            else None
        )
        if name not in _ERROR_CALL_NAMES:
            continue
        status_node = _error_call_argument(node, 0, "status_code")
        code_node = _error_call_argument(node, 1, "code")
        if (
            isinstance(status_node, ast.Constant)
            and isinstance(status_node.value, int)
            and not isinstance(status_node.value, bool)
            and isinstance(code_node, ast.Constant)
            and isinstance(code_node.value, str)
        ):
            found.append((node.lineno, status_node.value, code_node.value))
    return found


def _literal_error_calls(api_root: Path) -> list[tuple[str, int, int, str]]:
    """找出非測試程式碼中以常數呼叫的 ApiError(status, code) 與 error_response(status, code)。"""
    found: list[tuple[str, int, int, str]] = []
    for path in sorted(api_root.rglob("*.py")):
        if "tests" in path.relative_to(api_root).parts:
            continue
        relative_path = str(path.relative_to(api_root))
        source = path.read_text(encoding="utf-8")
        for lineno, status_code, code in _literal_error_calls_in_source(source, str(path)):
            found.append((relative_path, lineno, status_code, code))
    return found


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('ApiError(404, "not_found", "找不到")', [(1, 404, "not_found")]),
        ('ApiError(status_code=409, code="conflict", message="衝突")', [(1, 409, "conflict")]),
        ('error_response(503, code="unavailable", message="忙碌")', [(1, 503, "unavailable")]),
        ('ApiError(code="conflict", message="衝突", status_code=409)', [(1, 409, "conflict")]),
        ('errors.ApiError(422, "invalid", "無效")', [(1, 422, "invalid")]),
        ("ApiError(status, 'x', 'm')", []),
        ("ApiError(status_code=status, code='x', message='m')", []),
        ("ApiError(404, code=code_name, message='m')", []),
        ("ApiError(404, message='m')", []),
        ("ApiError(True, 'x', 'm')", []),
        ("OtherError(404, 'not_found', 'm')", []),
    ],
    ids=[
        "positional",
        "keyword",
        "mixed",
        "keyword-reordered",
        "attribute-call",
        "non-literal-status",
        "non-literal-keywords",
        "non-literal-code",
        "missing-code",
        "bool-status",
        "other-callable",
    ],
)
def test_literal_error_calls_reads_positional_and_keyword_arguments(
    source: str, expected: list[tuple[int, int, str]]
) -> None:
    assert _literal_error_calls_in_source(source, "<test>") == expected


def test_committed_openapi_matches_generated_schema() -> None:
    expected = openapi_export.render_openapi_json()

    assert _OPENAPI_PATH.is_file(), f"請執行：{openapi_export.REGENERATE_COMMAND}"
    actual = _OPENAPI_PATH.read_text(encoding="utf-8")
    assert actual == expected
    assert actual.endswith("\n")
    assert actual == json.dumps(json.loads(actual), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def test_openapi_export_check_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "openapi.json"

    assert openapi_export.main(["--check", "--output", str(target)]) == 1
    assert openapi_export.REGENERATE_COMMAND in capsys.readouterr().err

    assert openapi_export.main(["--output", str(target)]) == 0
    assert openapi_export.main(["--check", "--output", str(target)]) == 0

    target.write_text("{}\n", encoding="utf-8")
    assert openapi_export.main(["--check", "--output", str(target)]) == 1
    assert openapi_export.REGENERATE_COMMAND in capsys.readouterr().err


def test_app_version_matches_pyproject() -> None:
    expected = tomllib.loads(_PYPROJECT_PATH.read_text(encoding="utf-8"))["project"]["version"]
    app = create_app()

    assert app.version == expected
    assert app.openapi()["info"]["version"] == expected


def test_every_operation_declares_exact_error_statuses_and_examples() -> None:
    schema = _schema()
    actual_statuses: dict[tuple[str, str], set[str]] = {}
    schemas = schema["components"]["schemas"]

    assert "ErrorBody" in schemas
    assert "HTTPValidationError" not in schemas
    assert "ValidationError" not in schemas

    for path, path_item in schema["paths"].items():
        for method, operation in path_item.items():
            key = (method.upper(), path)
            error_codes = {
                status for status in operation["responses"] if not status.startswith("2")
            }
            actual_statuses[key] = error_codes
            for status in error_codes:
                response = operation["responses"][status]
                media = response["content"]["application/json"]
                assert media["schema"] == {"$ref": "#/components/schemas/ErrorBody"}
                examples = media["examples"]
                assert examples
                for code, example in examples.items():
                    assert code in ERROR_CATALOG
                    assert str(ERROR_CATALOG[code].status_code) == status
                    assert example["value"]["error"]["code"] == code
                    assert example["value"]["error"]["message"] == ERROR_CATALOG[code].description

    assert actual_statuses == _EXPECTED_ERROR_STATUSES


def test_error_catalog_covers_all_literal_codes_and_http_errors() -> None:
    seen_codes: set[str] = set()
    calls = _literal_error_calls(_API_ROOT)
    assert calls, "AST 掃描應找到至少一處 ApiError 或 error_response 呼叫"

    for filename, lineno, status_code, code in calls:
        assert code in ERROR_CATALOG, f"{filename}:{lineno} 的錯誤代碼 {code} 未列於 ERROR_CATALOG"
        assert (
            ERROR_CATALOG[code].status_code == status_code
        ), f"{filename}:{lineno} 的 {code} 狀態碼不符：{status_code}"
        seen_codes.add(code)

    for status_code, (code, _message) in _HTTP_ERRORS.items():
        assert code in ERROR_CATALOG, f"_HTTP_ERRORS[{status_code}] 的 {code} 未列於 ERROR_CATALOG"
        assert ERROR_CATALOG[code].status_code == status_code
        seen_codes.add(code)

    assert ERROR_CATALOG["http_error"].status_code is None
    seen_codes.add("http_error")

    assert set(ERROR_CATALOG) == seen_codes


def test_error_responses_rejects_code_without_fixed_status() -> None:
    with pytest.raises(ValueError, match="http_error"):
        error_responses("http_error")


def test_ingest_declares_required_ndjson_body() -> None:
    operation = _schema()["paths"]["/api/ingest/batch"]["post"]
    body = operation["requestBody"]

    assert body["required"] is True
    assert list(body["content"]) == ["application/x-ndjson"]
    assert body["content"]["application/x-ndjson"]["schema"] == {
        "type": "string",
        "format": "binary",
    }


def test_source_schemas_use_literal_source_names() -> None:
    schemas = _schema()["components"]["schemas"]
    expected = ["ais", "rf", "heartbeat"]

    assert schemas["QualityReport"]["properties"]["sources"]["propertyNames"]["enum"] == expected
    assert schemas["QuarantineItem"]["properties"]["source"]["enum"] == expected


def test_defaulted_response_fields_are_required_and_request_defaults_stay_optional() -> None:
    schemas = _schema()["components"]["schemas"]

    assert set(schemas["BatchStage"]["required"]) >= {
        "input_count",
        "output_count",
        "new_count",
        "duration_ms",
        "finished_at",
    }
    assert set(schemas["EventCounts"]["required"]) >= {
        "dark_target",
        "ais_gap",
        "implausible_jump",
        "station_degraded",
    }
    assert "synthetic" in schemas["DashboardSummary"]["required"]
    assert "same_time_tolerance_m" in schemas["ImplausibleJumpDetails"]["required"]
    assert "status" in schemas["HealthStatus"]["required"]

    assert "note" not in schemas["DispositionRequest"]["required"]
    assert "stage" not in schemas["PipelineRunRequest"]["required"]
