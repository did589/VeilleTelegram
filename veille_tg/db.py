"""Base SQLite d'un dossier d'enquête.

Principes :
- clé (channel_id, msg_id) : aucun doublon possible, collecte reprenable ;
- le JSON brut de Telegram est conservé pour chaque message ;
- les modifications de messages et les changements de pseudo sont historisés.
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS channels(
  peer_id INTEGER PRIMARY KEY, tg_id INTEGER, title TEXT, username TEXT, kind TEXT,
  participants_count INTEGER, first_seen TEXT, last_seen TEXT);

CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, last_name TEXT, phone TEXT,
  is_bot INTEGER, is_verified INTEGER, is_deleted INTEGER, first_seen TEXT, last_seen TEXT);

CREATE TABLE IF NOT EXISTS user_history(
  user_id INTEGER, observed_at TEXT, username TEXT, first_name TEXT, last_name TEXT);

CREATE TABLE IF NOT EXISTS post_comments(
  post_channel_id INTEGER, post_id INTEGER, comment_channel_id INTEGER, comment_msg_id INTEGER,
  PRIMARY KEY(comment_channel_id, comment_msg_id));
CREATE INDEX IF NOT EXISTS idx_pc_post ON post_comments(post_channel_id, post_id);

CREATE TABLE IF NOT EXISTS channel_history(
  peer_id INTEGER, observed_at TEXT, title TEXT, username TEXT);

CREATE TABLE IF NOT EXISTS members(
  channel_id INTEGER, user_id INTEGER, collected_at TEXT, PRIMARY KEY(channel_id, user_id));

CREATE TABLE IF NOT EXISTS messages(
  channel_id INTEGER, msg_id INTEGER, date_utc TEXT, sender_id INTEGER, text TEXT,
  reply_to_msg_id INTEGER, fwd_json TEXT, edit_date_utc TEXT, views INTEGER, forwards INTEGER,
  media_name TEXT, media_path TEXT, media_sha256 TEXT, raw_json TEXT, collected_at TEXT,
  sender_type TEXT, post_author TEXT, replies_count INTEGER,
  ttl_period INTEGER, expires_utc TEXT, capture_mode TEXT,
  deleted_seen_utc TEXT, deleted_source TEXT,
  PRIMARY KEY(channel_id, msg_id));
CREATE INDEX IF NOT EXISTS idx_msg_sender ON messages(channel_id, sender_id);
CREATE INDEX IF NOT EXISTS idx_msg_reply ON messages(channel_id, reply_to_msg_id);

CREATE TABLE IF NOT EXISTS message_history(
  channel_id INTEGER, msg_id INTEGER, version_collected_at TEXT, text TEXT,
  edit_date_utc TEXT, raw_json TEXT);

CREATE TABLE IF NOT EXISTS collection_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, ended_at TEXT, operator TEXT,
  tool_version TEXT, channel_id INTEGER, action TEXT,
  new_messages INTEGER, updated_messages INTEGER, note TEXT);
"""

MESSAGE_COLS = [
    "channel_id", "msg_id", "date_utc", "sender_id", "text", "reply_to_msg_id", "fwd_json",
    "edit_date_utc", "views", "forwards", "media_name", "media_path", "media_sha256",
    "raw_json", "collected_at", "sender_type", "post_author", "replies_count",
    "ttl_period", "expires_utc", "capture_mode",
]


class CaseDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)
            self._migrate()
            self.conn.commit()

    def _migrate(self) -> None:
        """Ajoute les colonnes apparues après la première version, sans perdre de données."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(messages)")}
        for name, typ in (("sender_type", "TEXT"), ("post_author", "TEXT"), ("replies_count", "INTEGER"),
                          ("ttl_period", "INTEGER"), ("expires_utc", "TEXT"), ("capture_mode", "TEXT"),
                          ("deleted_seen_utc", "TEXT"), ("deleted_source", "TEXT")):
            if name not in cols:
                self.conn.execute(f"ALTER TABLE messages ADD COLUMN {name} {typ}")

    def commit(self) -> None:
        with self._lock:
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.commit()
            self.conn.close()

    # ------------------------------------------------------------------ canaux
    def upsert_channel(self, peer_id: int, tg_id: int, title: str, username: Optional[str],
                       kind: str, participants_count: Optional[int]) -> None:
        now = utcnow()
        with self._lock:
            old = self.conn.execute("SELECT title, username FROM channels WHERE peer_id=?", (peer_id,)).fetchone()
            if old is None or (old["title"], old["username"]) != (title, username):
                self.conn.execute(
                    "INSERT INTO channel_history(peer_id, observed_at, title, username) VALUES (?,?,?,?)",
                    (peer_id, now, title, username),
                )
            self.conn.execute(
                """INSERT INTO channels(peer_id, tg_id, title, username, kind, participants_count,
                                        first_seen, last_seen)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(peer_id) DO UPDATE SET title=excluded.title,
                     username=excluded.username, kind=excluded.kind,
                     participants_count=COALESCE(excluded.participants_count, participants_count),
                     last_seen=excluded.last_seen""",
                (peer_id, tg_id, title, username, kind, participants_count, now, now),
            )

    def get_channel(self, peer_id: int):
        with self._lock:
            return self.conn.execute("SELECT * FROM channels WHERE peer_id=?", (peer_id,)).fetchone()

    # ------------------------------------------------------------ utilisateurs
    def upsert_user(self, u: dict) -> None:
        """u : user_id, username, first_name, last_name, phone, is_bot, is_verified,
        is_deleted, is_min. Un utilisateur « min » (infos partielles) ne modifie rien."""
        now = utcnow()
        with self._lock:
            row = self.conn.execute("SELECT * FROM users WHERE user_id=?", (u["user_id"],)).fetchone()
            if row is None:
                self.conn.execute(
                    """INSERT INTO users(user_id, username, first_name, last_name, phone, is_bot,
                                         is_verified, is_deleted, first_seen, last_seen)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (u["user_id"], u.get("username"), u.get("first_name"), u.get("last_name"),
                     u.get("phone"), u.get("is_bot"), u.get("is_verified"), u.get("is_deleted"),
                     now, now),
                )
                self._hist(u, now)
                return
            if u.get("is_min"):
                self.conn.execute("UPDATE users SET last_seen=? WHERE user_id=?", (now, u["user_id"]))
                return
            changed = any(u.get(k) != row[k] for k in ("username", "first_name", "last_name"))
            self.conn.execute(
                """UPDATE users SET username=?, first_name=?, last_name=?,
                       phone=COALESCE(?, phone), is_bot=?, is_verified=?, is_deleted=?, last_seen=?
                   WHERE user_id=?""",
                (u.get("username"), u.get("first_name"), u.get("last_name"), u.get("phone"),
                 u.get("is_bot"), u.get("is_verified"), u.get("is_deleted"), now, u["user_id"]),
            )
            if changed:
                self._hist(u, now)

    def _hist(self, u: dict, now: str) -> None:
        self.conn.execute(
            "INSERT INTO user_history(user_id, observed_at, username, first_name, last_name) VALUES (?,?,?,?,?)",
            (u["user_id"], now, u.get("username"), u.get("first_name"), u.get("last_name")),
        )

    def set_members(self, channel_id: int, user_ids: Iterable[int], collected_at: str) -> None:
        with self._lock:
            self.conn.executemany(
                "INSERT OR IGNORE INTO members(channel_id, user_id, collected_at) VALUES (?,?,?)",
                [(channel_id, uid, collected_at) for uid in user_ids],
            )

    # ---------------------------------------------------------------- messages
    def upsert_message(self, m: dict) -> str:
        """Retourne 'new', 'updated' (texte ou date d'édition modifiés) ou 'same'."""
        with self._lock:
            old = self.conn.execute(
                "SELECT text, edit_date_utc FROM messages WHERE channel_id=? AND msg_id=?",
                (m["channel_id"], m["msg_id"]),
            ).fetchone()
            if old is None:
                cols = ",".join(MESSAGE_COLS)
                marks = ",".join(":" + c for c in MESSAGE_COLS)
                self.conn.execute(f"INSERT INTO messages({cols}) VALUES ({marks})", m)
                return "new"

            status = "same"
            if old["text"] != m["text"] or old["edit_date_utc"] != m["edit_date_utc"]:
                self.conn.execute(
                    """INSERT INTO message_history(channel_id, msg_id, version_collected_at, text,
                                                   edit_date_utc, raw_json)
                       SELECT channel_id, msg_id, collected_at, text, edit_date_utc, raw_json
                       FROM messages WHERE channel_id=? AND msg_id=?""",
                    (m["channel_id"], m["msg_id"]),
                )
                self.conn.execute(
                    """UPDATE messages SET text=:text, edit_date_utc=:edit_date_utc, raw_json=:raw_json,
                           collected_at=:collected_at WHERE channel_id=:channel_id AND msg_id=:msg_id""",
                    m,
                )
                status = "updated"
            self.conn.execute(
                """UPDATE messages SET views=:views, forwards=:forwards,
                       sender_id=COALESCE(sender_id, :sender_id),
                       sender_type=COALESCE(sender_type, :sender_type),
                       post_author=COALESCE(post_author, :post_author),
                       replies_count=COALESCE(:replies_count, replies_count),
                       ttl_period=COALESCE(ttl_period, :ttl_period),
                       expires_utc=COALESCE(expires_utc, :expires_utc),
                       media_name=COALESCE(:media_name, media_name),
                       media_path=COALESCE(:media_path, media_path),
                       media_sha256=COALESCE(:media_sha256, media_sha256)
                   WHERE channel_id=:channel_id AND msg_id=:msg_id""",
                m,
            )
            return status

    # ------------------------------------------------- suppressions et trous
    def set_media(self, channel_id: int, msg_id: int, name, path, sha) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE messages SET media_name=COALESCE(?, media_name), media_path=COALESCE(?, media_path),"
                " media_sha256=COALESCE(?, media_sha256) WHERE channel_id=? AND msg_id=?",
                (name, path, sha, channel_id, msg_id),
            )

    def mark_deleted(self, channel_id: int, ids, when: str, source: str) -> list:
        """Marque comme supprimés les messages connus. source : 'direct' (notification en temps réel,
        date exacte) ou 'relecture' (constaté plus tard : date réelle inconnue).
        Retourne [(msg_id, expires_utc)] pour ceux qui viennent d'être marqués."""
        done = []
        with self._lock:
            for mid in ids:
                r = self.conn.execute(
                    "SELECT expires_utc FROM messages WHERE channel_id=? AND msg_id=? AND deleted_seen_utc IS NULL",
                    (channel_id, mid),
                ).fetchone()
                if r is not None:
                    self.conn.execute(
                        "UPDATE messages SET deleted_seen_utc=?, deleted_source=? WHERE channel_id=? AND msg_id=?",
                        (when, source, channel_id, mid),
                    )
                    done.append((mid, r[0]))
        return done

    def mark_missing_from_rescan(self, channel_id: int, returned_ids: set, window_size: int, when: str) -> list:
        """Après une relecture des derniers messages : ceux connus de la base, situés dans la fenêtre
        relue mais que Telegram ne renvoie plus, ont été supprimés."""
        if not returned_ids:
            return []
        upper = max(returned_ids)
        lower = min(returned_ids) if len(returned_ids) >= window_size else 0
        with self._lock:
            rows = self.conn.execute(
                "SELECT msg_id FROM messages WHERE channel_id=? AND msg_id BETWEEN ? AND ?"
                " AND deleted_seen_utc IS NULL",
                (channel_id, lower, upper),
            ).fetchall()
        gone = [r[0] for r in rows if r[0] not in returned_ids]
        return self.mark_deleted(channel_id, gone, when, "relecture")

    def missing_id_ranges(self, channel_id: int) -> list:
        """Trous dans la suite des identifiants (canaux et supergroupes : numérotation continue).
        Un trou = message qui a existé mais n'a jamais été capturé (supprimé avant capture)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT msg_id, date_utc FROM messages WHERE channel_id=? ORDER BY msg_id", (channel_id,)
            ).fetchall()
        gaps = []
        for prev, nxt in zip(rows, rows[1:]):
            if nxt[0] - prev[0] > 1:
                gaps.append((prev[0] + 1, nxt[0] - 1, nxt[0] - prev[0] - 1, prev[1], nxt[1]))
        return gaps

    # ------------------------------------------------------------- commentaires
    def link_comment(self, post_channel_id: int, post_id: int, comment_channel_id: int, comment_msg_id: int) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO post_comments VALUES (?,?,?,?)",
                (post_channel_id, post_id, comment_channel_id, comment_msg_id),
            )

    def posts_needing_comments(self, channel_id: int, max_posts: Optional[int] = None):
        """Publications dont le nombre de commentaires annoncé dépasse ceux déjà enregistrés.
        Retourne (id_publication, dernier_commentaire_connu)."""
        with self._lock:
            rows = self.conn.execute(
                """SELECT msg_id, last_comment FROM (
                       SELECT m.msg_id AS msg_id, m.replies_count AS announced,
                              (SELECT COUNT(*) FROM post_comments pc
                                WHERE pc.post_channel_id=m.channel_id AND pc.post_id=m.msg_id) AS stored,
                              (SELECT MAX(pc.comment_msg_id) FROM post_comments pc
                                WHERE pc.post_channel_id=m.channel_id AND pc.post_id=m.msg_id) AS last_comment
                       FROM messages m WHERE m.channel_id=? AND m.replies_count > 0)
                   WHERE announced > stored ORDER BY msg_id DESC""",
                (channel_id,),
            ).fetchall()
            rows = [(r[0], r[1] or 0) for r in rows]
            return rows[:max_posts] if max_posts else rows

    def comments_for_export(self, channel_id: int):
        with self._lock:
            return self.conn.execute(
                """SELECT pc.post_id, pc.comment_channel_id, c.msg_id, c.date_utc, c.edit_date_utc,
                          c.sender_id, c.sender_type,
                          COALESCE(u.username, ch.username) AS sender_username,
                          COALESCE(NULLIF(TRIM(COALESCE(u.first_name,'') || ' ' || COALESCE(u.last_name,'')), ''),
                                   ch.title) AS sender_name,
                          c.text, c.reply_to_msg_id, c.media_name, c.media_path, c.media_sha256
                   FROM post_comments pc
                   JOIN messages c ON c.channel_id = pc.comment_channel_id AND c.msg_id = pc.comment_msg_id
                   LEFT JOIN users u ON u.user_id = c.sender_id
                   LEFT JOIN channels ch ON ch.peer_id = c.sender_id
                   WHERE pc.post_channel_id=? ORDER BY pc.post_id, c.date_utc, c.msg_id""",
                (channel_id,),
            ).fetchall()

    def messages_missing_media(self, channel_id: int, limit: int = 500) -> list:
        """Messages dont le média n'a pas pu être téléchargé (hors médias volontairement ignorés
        pour leur taille) et qui n'ont pas été vus supprimés."""
        with self._lock:
            rows = self.conn.execute(
                """SELECT msg_id, media_name FROM messages
                   WHERE channel_id=? AND media_name IS NOT NULL AND media_path IS NULL
                     AND deleted_seen_utc IS NULL AND media_name NOT LIKE '%[non téléchargé : taille%'
                   ORDER BY msg_id DESC LIMIT ?""",
                (channel_id, limit),
            ).fetchall()
            return [(r[0], r[1]) for r in rows]

    def get_media(self, channel_id: int, msg_id: int):
        """(chemin, sha256) d'un média déjà enregistré, ou None."""
        with self._lock:
            r = self.conn.execute(
                "SELECT media_path, media_sha256 FROM messages WHERE channel_id=? AND msg_id=?",
                (channel_id, msg_id),
            ).fetchone()
            return (r[0], r[1]) if r and r[0] and r[1] else None

    def max_msg_id(self, channel_id: int) -> int:
        with self._lock:
            r = self.conn.execute("SELECT MAX(msg_id) FROM messages WHERE channel_id=?", (channel_id,)).fetchone()
            return r[0] or 0

    def missing_parent_ids(self, channel_id: int) -> list[int]:
        """Messages cités en réponse mais absents de la base."""
        with self._lock:
            rows = self.conn.execute(
                """SELECT DISTINCT m.reply_to_msg_id FROM messages m
                   LEFT JOIN messages p ON p.channel_id=m.channel_id AND p.msg_id=m.reply_to_msg_id
                   WHERE m.channel_id=? AND m.reply_to_msg_id IS NOT NULL AND p.msg_id IS NULL""",
                (channel_id,),
            ).fetchall()
            return [r[0] for r in rows]

    # ------------------------------------------------------------------ journal
    def log_collection(self, started: str, ended: str, operator: str, tool_version: str,
                       channel_id: Optional[int], action: str, new: int, updated: int, note: str = "") -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO collection_log(started_at, ended_at, operator, tool_version, channel_id,
                                              action, new_messages, updated_messages, note)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (started, ended, operator, tool_version, channel_id, action, new, updated, note),
            )
            self.conn.commit()

    # ------------------------------------------------------------------- export
    def messages_for_export(self, channel_id: int):
        with self._lock:
            return self.conn.execute(
                """SELECT m.msg_id, m.date_utc, m.edit_date_utc, m.sender_id, m.sender_type,
                          COALESCE(u.username, c.username) AS sender_username,
                          COALESCE(NULLIF(TRIM(COALESCE(u.first_name,'') || ' ' || COALESCE(u.last_name,'')), ''),
                                   c.title) AS sender_name,
                          m.post_author, m.text, m.reply_to_msg_id, p.sender_id AS reply_to_sender_id,
                          COALESCE(pu.username, pc.username) AS reply_to_username, p.text AS reply_to_text,
                          m.fwd_json, m.views, m.forwards, m.media_name, m.media_path, m.media_sha256,
                          m.ttl_period, m.expires_utc, m.collected_at, m.capture_mode,
                          m.deleted_seen_utc, m.deleted_source
                   FROM messages m
                   LEFT JOIN users u ON u.user_id = m.sender_id
                   LEFT JOIN channels c ON c.peer_id = m.sender_id
                   LEFT JOIN messages p ON p.channel_id = m.channel_id AND p.msg_id = m.reply_to_msg_id
                   LEFT JOIN users pu ON pu.user_id = p.sender_id
                   LEFT JOIN channels pc ON pc.peer_id = p.sender_id
                   WHERE m.channel_id=? ORDER BY m.date_utc, m.msg_id""",
                (channel_id,),
            ).fetchall()

    def channel_history_for_export(self, channel_id: int):
        with self._lock:
            return self.conn.execute(
                "SELECT peer_id, observed_at, title, username FROM channel_history WHERE peer_id=? ORDER BY observed_at",
                (channel_id,),
            ).fetchall()

    def members_for_export(self, channel_id: int):
        with self._lock:
            return self.conn.execute(
                """SELECT u.user_id, u.username, u.first_name, u.last_name, u.phone, u.is_bot,
                          u.is_verified, u.is_deleted, mb.collected_at
                   FROM members mb JOIN users u ON u.user_id = mb.user_id
                   WHERE mb.channel_id=? ORDER BY u.user_id""",
                (channel_id,),
            ).fetchall()

    def user_history_for_export(self, channel_id: int):
        with self._lock:
            return self.conn.execute(
                """SELECT h.user_id, h.observed_at, h.username, h.first_name, h.last_name
                   FROM user_history h
                   WHERE h.user_id IN (SELECT user_id FROM members WHERE channel_id=?
                                       UNION SELECT sender_id FROM messages WHERE channel_id=?
                                       UNION SELECT c.sender_id FROM post_comments pc
                                             JOIN messages c ON c.channel_id=pc.comment_channel_id
                                                            AND c.msg_id=pc.comment_msg_id
                                             WHERE pc.post_channel_id=?)
                   ORDER BY h.user_id, h.observed_at""",
                (channel_id, channel_id, channel_id),
            ).fetchall()

    def edits_for_export(self, channel_id: int):
        with self._lock:
            return self.conn.execute(
                """SELECT msg_id, version_collected_at, edit_date_utc, text FROM message_history
                   WHERE channel_id=? ORDER BY msg_id, version_collected_at""",
                (channel_id,),
            ).fetchall()

    def media_for_export(self, channel_id: int):
        with self._lock:
            return self.conn.execute(
                """SELECT channel_id, msg_id, media_name, media_path, media_sha256 FROM messages
                   WHERE (channel_id=? OR channel_id IN (SELECT comment_channel_id FROM post_comments
                                                          WHERE post_channel_id=?))
                     AND (media_path IS NOT NULL OR media_name IS NOT NULL)
                   ORDER BY channel_id, msg_id""",
                (channel_id, channel_id),
            ).fetchall()

    def log_for_export(self, channel_id: int):
        with self._lock:
            return self.conn.execute(
                "SELECT * FROM collection_log WHERE channel_id=? OR channel_id IS NULL ORDER BY id",
                (channel_id,),
            ).fetchall()
