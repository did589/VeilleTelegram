"""Configuration locale. Aucun identifiant n'est écrit dans le code source.

Les réglages sont stockés dans le profil de l'utilisateur :
  Windows : %APPDATA%\\VeilleTelegram\\config.json
  Linux   : ~/.local/share/VeilleTelegram/config.json
Chaque utilisateur a donc ses propres identifiants API et sa propre session.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

APP_NAME = "VeilleTelegram"


def app_dir() -> Path:
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or Path.home())
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Settings:
    api_id: int = 0                  # obtenu sur my.telegram.org (propre à chaque utilisateur)
    api_hash: str = ""
    phone: str = ""                  # format international, ex. +33...
    operator: str = ""               # identifiant de l'enquêteur, tracé dans le journal
    collect_phones: bool = False     # à n'activer que si nécessaire (donnée sensible)
    download_media: bool = True
    max_media_mb: int = 0            # 0 = aucune limite ; sinon les médias plus gros sont signalés, non téléchargés
    last_case_dir: str = ""          # dernier dossier d'enquête ouvert
    rescan_last: int = 100           # à chaque collecte, relit les N derniers messages pour détecter les modifications

    @classmethod
    def load(cls) -> "Settings":
        path = app_dir() / "config.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            known = {f.name for f in fields(cls)}
            return cls(**{k: v for k, v in data.items() if k in known})
        return cls()

    def save(self) -> None:
        (app_dir() / "config.json").write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def is_complete(self) -> bool:
        return bool(self.api_id and self.api_hash and self.phone)

    @property
    def session_path(self) -> str:
        digits = re.sub(r"\D", "", self.phone) or "default"
        sessions = app_dir() / "sessions"
        sessions.mkdir(exist_ok=True)
        return str(sessions / f"session_{digits}")
