@echo off
REM Instalacao minima do RYO (Windows). Sem modelos, Chromium ou PyTorch.
setlocal
cd /d "%~dp0"

echo ==> Criando ambiente virtual .venv
python -m venv .venv
call .venv\Scripts\activate.bat

echo ==> Instalando dependencias base
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt

if not exist .env (
  echo ==> Criando .env com SECRET_KEY gerada automaticamente
  copy .env.example .env >nul
  python -c "from pathlib import Path; import re,secrets; p=Path('.env'); t=p.read_text(encoding='utf-8'); k=secrets.token_hex(32); t=re.sub(r'^SECRET_KEY=.*$','SECRET_KEY='+k,t,flags=re.M) if re.search(r'^SECRET_KEY=',t,re.M) else t+chr(10)+'SECRET_KEY='+k+chr(10); p.write_text(t,encoding='utf-8')"
) else (
  echo ==> .env ja existe ^(mantido^)
)

echo.
echo Pronto. Ative com:  .venv\Scripts\activate
echo Comandos:  ryo.cmd (CLI^) ^| ryo-ai.cmd (interface desktop^)
echo Ou:        run.bat cli ^| run.bat api ^| run.bat web ^| run.bat mcp
echo Testes:    python -m pytest tests\ -v
