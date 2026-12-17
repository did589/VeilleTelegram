# -*- mode: python ; coding: utf-8 -*-
# Spécification PyInstaller : python -m PyInstaller --noconfirm --clean veille_telegram.spec
from PyInstaller.utils.hooks import collect_submodules

hidden = collect_submodules("veille_tg")
try:
    import cryptg  # noqa: F401  (accélère les médias ; facultatif)
    hidden.append("cryptg")
except ImportError:
    pass

# Modules Qt et Python inutiles ici : exclus pour alléger le programme
excludes = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtQml",
    "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtSql", "PySide6.QtNetwork", "PySide6.QtSvg",
    "tkinter", "unittest", "pydoc",
]

a = Analysis(["lancer_gui.py"], pathex=["."], hiddenimports=hidden, excludes=excludes, noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="VeilleTelegram",
    console=False,          # pas de fenêtre noire : l'utilisateur ne voit que l'interface
    upx=False,              # UPX augmente les faux positifs des antivirus
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="VeilleTelegram")
