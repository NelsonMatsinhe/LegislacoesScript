#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
if [ ! -f .env ]; then cp .env.example .env; fi
mkdir -p data/{database,raw,text,reports,logs,debug}
echo "Para verificar cabeçalhos digitalizados: python main.py setup-ocr"
echo "Instalacao concluida. Execute: source .venv/bin/activate && python main.py scan --pages 5"
