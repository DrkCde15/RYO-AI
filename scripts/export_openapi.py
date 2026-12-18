#!/usr/bin/env python3
"""Exporta (ou verifica) o contrato OpenAPI do RYO.

Uso:
    python scripts/export_openapi.py            # gera docs/openapi.json
    python scripts/export_openapi.py --check    # falha se estiver desatualizado
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def build_schema_text() -> str:
    from api.server import app

    schema = app.openapi()
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Exporta o OpenAPI do RYO")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "docs" / "openapi.json",
        help="arquivo de saída (default: docs/openapi.json)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="não escreve; retorna código 1 se o arquivo estiver desatualizado",
    )
    args = parser.parse_args()

    text = build_schema_text()
    output: Path = args.output
    if args.check:
        if not output.exists():
            print(f"[openapi] arquivo ausente: {output}", file=sys.stderr)
            return 1
        current = output.read_text(encoding="utf-8")
        if current != text:
            print(
                f"[openapi] {output} desatualizado; rode "
                "`python scripts/export_openapi.py`",
                file=sys.stderr,
            )
            return 1
        print(f"[openapi] {output} em sincronia")
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    print(f"[openapi] schema salvo em {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
