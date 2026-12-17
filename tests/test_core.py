"""Tests du noyau sans connexion Telegram : base, historiques, export, empreintes."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from veille_tg.db import CaseDB
from veille_tg.integrity import export_channel, sha256_file, verify_export

CH = -1001234567890


def msg(mid, text, sender=None, reply=None, edit=None, media_path=None, media_sha=None,
        sender_type="utilisateur", post_author=None, replies=None, channel=None):
    return dict(channel_id=channel or CH, msg_id=mid, date_utc=f"2026-01-01T10:00:{mid:02d}+00:00",
                sender_id=sender, text=text, reply_to_msg_id=reply, fwd_json=None,
                edit_date_utc=edit, views=1, forwards=0, media_name="p.jpg" if media_path else None,
                media_path=media_path, media_sha256=media_sha, raw_json="{}", collected_at="2026-01-02T00:00:00+00:00",
                sender_type=sender_type, post_author=post_author, replies_count=replies,
                ttl_period=None, expires_utc=None, capture_mode='relecture')


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        case = Path(tmp)
        db = CaseDB(case / "veille.db")
        db.upsert_channel(CH, 1234567890, "Canal test", "canal_test", "groupe", 2)

        user = dict(user_id=1, username="alpha", first_name="A", last_name=None, phone=None,
                    is_bot=0, is_verified=0, is_deleted=0, is_min=False)
        db.upsert_user(user)
        db.upsert_user({**user, "username": "alpha2"})             # changement de pseudo
        db.upsert_user({**user, "username": None, "is_min": True})  # infos partielles : ignoré
        db.upsert_user({**user, "user_id": 2, "username": "beta"})
        db.set_members(CH, [1, 2], "2026-01-02T00:00:00+00:00")
        h = db.conn.execute("SELECT COUNT(*) FROM user_history WHERE user_id=1").fetchone()[0]
        assert h == 2, f"historique pseudo attendu 2, obtenu {h}"

        media = case / "media" / "1234567890"
        media.mkdir(parents=True)
        (media / "3.jpg").write_bytes(b"fausse image")
        rel = str((media / "3.jpg").relative_to(case))

        assert db.upsert_message(msg(1, "bonjour", sender=1)) == "new"
        assert db.upsert_message(msg(1, "bonjour", sender=1)) == "same"          # pas de doublon
        assert db.upsert_message(msg(2, "=1+1 réponse", sender=2, reply=1)) == "new"
        assert db.upsert_message(msg(3, "photo", sender=1, media_path=rel,
                                     media_sha=sha256_file(media / "3.jpg"))) == "new"
        assert db.upsert_message(msg(1, "bonjour modifié", sender=1, edit="2026-01-01T11:00:00+00:00")) == "updated"
        assert db.conn.execute("SELECT COUNT(*) FROM message_history").fetchone()[0] == 1
        assert db.max_msg_id(CH) == 3
        db.upsert_message(msg(4, "orpheline", sender=2, reply=99))
        assert db.missing_parent_ids(CH) == [99]

        db.log_collection("a", "b", "op1", "0.1.0", CH, "messages", 4, 1)
        out = export_channel(db, case, CH, "op1")
        assert verify_export(out) == [], verify_export(out)

        rows = (out / "messages.csv").read_text(encoding="utf-8-sig").splitlines()
        assert any("'=1+1" in r for r in rows), "neutralisation des formules manquante"
        reply_row = [r for r in rows if r.startswith("2;")][0]
        assert "alpha2" in reply_row and "bonjour modifié" in reply_row, reply_row  # fil de réponse reconstitué

        (out / "messages.csv").write_text("altéré", encoding="utf-8")
        assert verify_export(out) == ["messages.csv modifié"]

        (media / "3.jpg").write_bytes(b"autre contenu")
        out2 = export_channel(db, case, CH, "op1")
        assert "MODIFIE" in (out2 / "medias.csv").read_text(encoding="utf-8-sig")

        # --- publication de canal (sans expéditeur) : l'ID du canal sert d'expéditeur
        db.upsert_message(msg(5, "annonce", sender=CH, sender_type="publication du canal", post_author="Rédac"))
        # --- message connu dont l'expéditeur manquait : complété à la relecture
        db.upsert_message(msg(6, "ancien", sender=None, sender_type=None))
        db.upsert_message(msg(6, "ancien", sender=2, sender_type="utilisateur"))
        r = db.conn.execute("SELECT sender_id, sender_type FROM messages WHERE msg_id=6").fetchone()
        assert tuple(r) == (2, "utilisateur"), tuple(r)
        # --- canal expéditeur (administrateur anonyme / autre canal) et historique du titre
        db.upsert_channel(-1009999, 9999, "Autre canal", "autre", "expéditeur (canal/groupe)", None)
        db.upsert_message(msg(7, "au nom d'un canal", sender=-1009999, sender_type="canal ou groupe"))
        db.upsert_channel(CH, 1234567890, "Canal renommé", "canal_test", "groupe", 2)
        out3 = export_channel(db, case, CH, "op1")
        csv3 = (out3 / "messages.csv").read_text(encoding="utf-8-sig").splitlines()
        assert any(r.startswith("5;") and f";{CH};publication du canal;" in r and "Rédac" in r for r in csv3), csv3
        assert any(r.startswith("7;") and "autre" in r and "Autre canal" in r for r in csv3), csv3
        hist = (out3 / "historique_canal.csv").read_text(encoding="utf-8-sig")
        assert "Canal test" in hist and "Canal renommé" in hist, hist
        assert "alpha2" in (out3 / "historique_pseudos.csv").read_text(encoding="utf-8-sig")
        assert "bonjour" in (out3 / "messages_modifies.csv").read_text(encoding="utf-8-sig")
        assert verify_export(out3) == []

        # --- commentaires : publication annoncée avec 2 commentaires, stockés dans le groupe de discussion
        DISC = -1005555
        db.upsert_message(msg(10, "publication commentée", sender=CH, sender_type="publication du canal", replies=2))
        assert db.posts_needing_comments(CH) == [(10, 0)]
        db.upsert_channel(DISC, 5555, "Discussion", "disc", "groupe de discussion", None)
        db.upsert_user({**user, "user_id": 3, "username": "gamma", "first_name": "G"})
        db.upsert_message(msg(1, "premier commentaire", sender=3, channel=DISC)); db.link_comment(CH, 10, DISC, 1)
        assert db.posts_needing_comments(CH) == [(10, 1)]          # il en manque encore un, reprise après le n°1
        db.upsert_message(msg(2, "second", sender=2, channel=DISC, media_path=None)); db.link_comment(CH, 10, DISC, 2)
        assert db.posts_needing_comments(CH) == []                  # complet : plus rien à relire
        db.upsert_message(msg(10, "publication commentée", sender=CH, sender_type="publication du canal", replies=3))
        assert db.posts_needing_comments(CH) == [(10, 2)]          # un nouveau commentaire annoncé
        out4 = export_channel(db, case, CH, "op1")
        com = (out4 / "commentaires.csv").read_text(encoding="utf-8-sig").splitlines()
        assert any(r.startswith("10;") and "gamma" in r and "premier commentaire" in r for r in com), com
        assert len(com) == 3, com                                   # en-tête + 2 commentaires
        assert "gamma" in (out4 / "historique_pseudos.csv").read_text(encoding="utf-8-sig")
        assert verify_export(out4) == []

        # --- migration d'une base créée par la version 0.1.0 (sans les nouvelles colonnes)
        import sqlite3
        old_path = case / "ancienne.db"
        c = sqlite3.connect(old_path)
        c.execute("CREATE TABLE messages(channel_id INTEGER, msg_id INTEGER, date_utc TEXT, sender_id INTEGER, text TEXT,"
                  " reply_to_msg_id INTEGER, fwd_json TEXT, edit_date_utc TEXT, views INTEGER, forwards INTEGER,"
                  " media_name TEXT, media_path TEXT, media_sha256 TEXT, raw_json TEXT, collected_at TEXT,"
                  " PRIMARY KEY(channel_id, msg_id))")
        c.execute("INSERT INTO messages(channel_id, msg_id, text) VALUES (1, 1, 'ancien message')")
        c.commit(); c.close()
        db2 = CaseDB(old_path)
        assert db2.conn.execute("SELECT text, sender_type FROM messages").fetchone()[0] == "ancien message"
        assert db2.upsert_message(msg(2, "nouveau")) == "new"
        print("Tous les tests passent.")


if __name__ == "__main__":
    main()
