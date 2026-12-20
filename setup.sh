#!/usr/bin/env bash
# Instalacao minima do RYO (Linux/macOS). Sem modelos, Chromium ou PyTorch.
set -euo pipefail
cd "$(dirname "$0")"

PY=python3
command -v "$PY" >/dev/null 2>&1 || PY=python

echo "==> Criando ambiente virtual .venv"
"$PY" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate

echo "==> Instalando dependencias base"
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt

if [ ! -f .env ]; then
  echo "==> Criando .env com SECRET_KEY gerada automaticamente"
  cp .env.example .env
  python - <<'PY'
from pathlib import Path
import re
import secrets

caminho = Path(".env")
texto = caminho.read_text(encoding="utf-8")
chave = secrets.token_hex(32)
if re.search(r"^SECRET_KEY=", texto, re.MULTILINE):
    texto = re.sub(r"^SECRET_KEY=.*$", f"SECRET_KEY={chave}", texto, flags=re.MULTILINE)
else:
    texto += f"\nSECRET_KEY={chave}\n"
caminho.write_text(texto, encoding="utf-8")
PY
else
  echo "==> .env ja existe (mantido)"
fi

echo
echo "==> Instalando comandos ryo e ryo-ai em ~/.local/bin"
mkdir -p "$HOME/.local/bin"
ln -sf "$(pwd)/ryo" "$HOME/.local/bin/ryo"
ln -sf "$(pwd)/ryo-ai" "$HOME/.local/bin/ryo-ai"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) echo "AVISO: adicione ~/.local/bin ao PATH para usar os comandos globalmente." ;;
esac

echo
echo "Pronto. Ative o ambiente com:  source .venv/bin/activate"
echo "Comandos:  ryo (CLI) | ryo-ai (interface desktop)"
echo "Ou:        ./run.sh cli | ./run.sh api | ./run.sh web | ./run.sh mcp"
echo "Testes:    python -m pytest tests/ -v"
