"""匯出 OpenAPI 規格檔，並提供一致檢查。"""

import argparse
import json
import sys
from pathlib import Path

from api.main import create_app

DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parent / "openapi.json"
REGENERATE_COMMAND = "PYTHONPATH=.:apps uv run --frozen python -m api.openapi_export"


def render_openapi_json() -> str:
    """以穩定順序產生 UTF-8、含結尾換行的 OpenAPI JSON 字串。"""
    schema = create_app().openapi()
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _label(output_path: Path) -> str:
    if output_path == DEFAULT_OUTPUT_PATH:
        return "apps/api/openapi.json"
    return output_path.name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="匯出或檢查 OpenAPI 規格檔")
    parser.add_argument(
        "--check",
        action="store_true",
        help="只檢查檔案是否與目前應用程式的 OpenAPI 一致，不一致時以結束碼 1 離開",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="輸出或檢查的檔案路徑（預設為 apps/api/openapi.json）",
    )
    args = parser.parse_args(argv)
    expected = render_openapi_json()
    output_path: Path = args.output
    if args.check:
        if not output_path.is_file():
            print(
                f"找不到 OpenAPI 規格檔 {_label(output_path)}，請執行：{REGENERATE_COMMAND}",
                file=sys.stderr,
            )
            return 1
        actual = output_path.read_text(encoding="utf-8")
        if actual != expected:
            print(
                f"OpenAPI 規格檔 {_label(output_path)} 已過期，請執行：{REGENERATE_COMMAND}",
                file=sys.stderr,
            )
            return 1
        return 0
    output_path.write_text(expected, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
