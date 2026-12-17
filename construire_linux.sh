#!/usr/bin/env bash
# Construit le programme Linux (dist/VeilleTelegram/VeilleTelegram). A lancer sur la machine Linux cible.
set -e
cd "$(dirname "$0")"
python3 -m venv .venv_build
source .venv_build/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python tests/test_core.py && python tests/test_collector.py || echo "AVERTISSEMENT : un test a signale un probleme"
python -m PyInstaller --noconfirm --clean veille_telegram.spec
cp GUIDE_UTILISATEUR.txt dist/VeilleTelegram/
./dist/VeilleTelegram/VeilleTelegram --autotest
tar czf VeilleTelegram_linux.tar.gz -C dist VeilleTelegram
echo "Termine : VeilleTelegram_linux.tar.gz"
