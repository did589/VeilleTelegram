"""Export des données et preuves d'intégrité (SHA-256, manifeste)."""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__
from .db import CaseDB


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _safe(value):
    """Neutralise l'injection de formules à l'ouverture dans Excel (préfixe une apostrophe).
    Les données d'origine restent intactes dans la base SQLite."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _write_csv(path: Path, header: list[str], rows) -> None:
    # utf-8-sig et séparateur « ; » : s'ouvre correctement dans Excel en français
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(header)
        for row in rows:
            w.writerow([_safe(v) for v in row])


def _deletion_type(deleted_seen, source, expires) -> str:
    if not deleted_seen:
        return ""
    if source != "direct":
        return "disparu, date exacte inconnue (constaté à la relecture)"
    if expires:
        try:
            d = datetime.fromisoformat(deleted_seen)
            e = datetime.fromisoformat(expires)
            if d >= e.replace(microsecond=0) - timedelta(seconds=120):
                return "échéance d'autodestruction atteinte"
            return "supprimé AVANT l'échéance d'autodestruction"
        except ValueError:
            pass
    return "supprimé (notification en direct)"


def export_channel(db: CaseDB, case_dir: Path, channel_id: int, operator: str = "") -> Path:
    case_dir = Path(case_dir)
    ch = db.get_channel(channel_id)
    if ch is None:
        raise ValueError("Canal inconnu dans cette base.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = case_dir / "exports" / f"export_{abs(channel_id)}_{stamp}"
    out, n = base, 1
    while out.exists():                 # un export ne réutilise jamais le dossier d'un autre
        n += 1
        out = base.parent / f"{base.name}_{n}"
    out.mkdir(parents=True)

    msgs = db.messages_for_export(channel_id)
    _write_csv(
        out / "messages.csv",
        ["id_message", "date_utc", "edite_utc", "id_expediteur", "type_expediteur", "pseudo_expediteur",
         "nom_expediteur", "signature_publication", "texte", "reponse_a_id", "reponse_a_id_expediteur", "reponse_a_pseudo", "reponse_a_texte",
         "transfert_json", "vues", "transferts", "media_nom", "media_chemin", "media_sha256",
         "autodestruction_s", "expire_utc", "capture_utc", "mode_capture",
         "suppression_constatee_utc", "suppression_source", "suppression_type"],
        [tuple(r) + (_deletion_type(r["deleted_seen_utc"], r["deleted_source"], r["expires_utc"]),)
         for r in msgs],
    )
    gaps = db.missing_id_ranges(channel_id)
    _write_csv(
        out / "ids_manquants.csv",
        ["id_debut", "id_fin", "nombre", "date_message_precedent_utc", "date_message_suivant_utc"],
        [tuple(g) for g in gaps],
    )

    members = db.members_for_export(channel_id)
    comments = db.comments_for_export(channel_id)
    _write_csv(
        out / "commentaires.csv",
        ["id_publication", "id_groupe_discussion", "id_commentaire", "date_utc", "edite_utc", "id_expediteur",
         "type_expediteur", "pseudo_expediteur", "nom_expediteur", "texte", "reponse_a_id", "media_nom",
         "media_chemin", "media_sha256"],
        [tuple(r) for r in comments],
    )
    _write_csv(
        out / "membres.csv",
        ["id", "pseudo", "prenom", "nom", "telephone", "bot", "verifie", "supprime", "releve_utc"],
        [tuple(r) for r in members],
    )
    _write_csv(
        out / "historique_pseudos.csv",
        ["id", "observe_utc", "pseudo", "prenom", "nom"],
        [tuple(r) for r in db.user_history_for_export(channel_id)],
    )
    _write_csv(
        out / "historique_canal.csv",
        ["id_canal", "observe_utc", "titre", "pseudo_canal"],
        [tuple(r) for r in db.channel_history_for_export(channel_id)],
    )
    _write_csv(
        out / "messages_modifies.csv",
        ["id_message", "version_collectee_utc", "edite_utc", "texte_ancienne_version"],
        [tuple(r) for r in db.edits_for_export(channel_id)],
    )

    media_rows = []
    for r in db.media_for_export(channel_id):
        status = ""
        if r["media_path"]:
            p = case_dir / r["media_path"]
            if not p.exists():
                status = "ABSENT"
            else:
                status = "CONFORME" if sha256_file(p) == r["media_sha256"] else "MODIFIE"
        else:
            status = "NON_TELECHARGE"
        media_rows.append((r["channel_id"], r["msg_id"], r["media_name"], r["media_path"], r["media_sha256"], status))
    _write_csv(out / "medias.csv", ["id_canal", "id_message", "nom", "chemin", "sha256", "verification"], media_rows)

    files = []
    for p in sorted(out.iterdir()):
        files.append({"name": p.name, "bytes": p.stat().st_size, "sha256": sha256_file(p)})

    manifest = {
        "outil": "veille_tg",
        "version": __version__,
        "genere_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "operateur": operator,
        "canal": {k: ch[k] for k in ch.keys()},
        "compteurs": {"messages": len(msgs), "commentaires": len(comments), "membres": len(members),
                       "medias": len(media_rows), "messages_jamais_captures_estimes": sum(g[2] for g in gaps)},
        "journal_collecte": [dict(r) for r in db.log_for_export(channel_id)],
        "fichiers": files,
    }
    manifest_path = out / "MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "MANIFEST.sha256").write_text(
        f"{sha256_file(manifest_path)}  MANIFEST.json\n", encoding="utf-8"
    )
    return out


def verify_export(export_dir: Path) -> list[str]:
    """Recalcule les empreintes d'un export. Retourne la liste des anomalies (vide = intègre)."""
    export_dir = Path(export_dir)
    problems = []
    manifest_path = export_dir / "MANIFEST.json"
    expected = (export_dir / "MANIFEST.sha256").read_text(encoding="utf-8").split()[0]
    if sha256_file(manifest_path) != expected:
        problems.append("MANIFEST.json modifié")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for f in manifest["fichiers"]:
        p = export_dir / f["name"]
        if not p.exists():
            problems.append(f"{f['name']} absent")
        elif sha256_file(p) != f["sha256"]:
            problems.append(f"{f['name']} modifié")
    return problems
