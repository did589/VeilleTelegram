"""Consultation d'un dossier d'enquête : recherche, fils de réponses, rendu HTML.
Accès en lecture seule : on peut consulter les données pendant qu'une écoute tourne,
sans jamais risquer de les modifier."""
from __future__ import annotations

import html
import sqlite3
from pathlib import Path
from typing import Optional

_MSG_SELECT = """
SELECT m.msg_id, m.date_utc, m.edit_date_utc, m.sender_id, m.sender_type,
       COALESCE(u.username, c.username) AS username,
       COALESCE(NULLIF(TRIM(COALESCE(u.first_name,'') || ' ' || COALESCE(u.last_name,'')), ''), c.title) AS name,
       m.text, m.reply_to_msg_id, m.deleted_seen_utc, m.deleted_source, m.media_name, m.media_path
FROM messages m
LEFT JOIN users u ON u.user_id = m.sender_id
LEFT JOIN channels c ON c.peer_id = m.sender_id
"""


def open_ro(case_dir) -> sqlite3.Connection:
    path = Path(case_dir).resolve() / "veille.db"
    if not path.exists():
        raise FileNotFoundError(f"Aucune base trouvée dans {path.parent}")
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def summary(conn: sqlite3.Connection) -> dict:
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "messages": one("SELECT COUNT(*) FROM messages"),
        "utilisateurs": one("SELECT COUNT(*) FROM users"),
        "supprimes": one("SELECT COUNT(*) FROM messages WHERE deleted_seen_utc IS NOT NULL"),
        "sources": one("SELECT COUNT(*) FROM channels WHERE kind IN ('canal','groupe','groupe de discussion')"),
    }


def list_sources(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT c.peer_id, c.title, c.username, c.kind,
                  (SELECT COUNT(*) FROM messages m WHERE m.channel_id = c.peer_id) AS n
           FROM channels c WHERE c.kind IN ('canal','groupe','groupe de discussion')
           ORDER BY c.title"""
    ).fetchall()
    return [dict(r) for r in rows]


def search_messages(conn: sqlite3.Connection, channel_id: int, text: str = "", user: str = "",
                    only_deleted: bool = False, limit: int = 2000) -> list[dict]:
    sql = _MSG_SELECT + " WHERE m.channel_id = ?"
    params: list = [channel_id]
    text = text.strip()
    user = user.strip().lstrip("@")
    if text:
        sql += " AND m.text LIKE ? ESCAPE '\\'"
        params.append(f"%{_like(text)}%")
    if user:
        like = f"%{_like(user)}%"
        sql += """ AND (CAST(m.sender_id AS TEXT) = ?
                        OR u.username LIKE ? ESCAPE '\\' OR u.first_name LIKE ? ESCAPE '\\'
                        OR u.last_name LIKE ? ESCAPE '\\' OR c.username LIKE ? ESCAPE '\\'
                        OR c.title LIKE ? ESCAPE '\\'
                        OR m.sender_id IN (SELECT user_id FROM user_history
                                           WHERE username LIKE ? ESCAPE '\\'))"""
        params += [user, like, like, like, like, like, like]
    if only_deleted:
        sql += " AND m.deleted_seen_utc IS NOT NULL"
    sql += " ORDER BY m.date_utc DESC, m.msg_id DESC LIMIT ?"
    params.append(limit)
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def get_message(conn, channel_id: int, msg_id: int) -> Optional[dict]:
    r = conn.execute(_MSG_SELECT + " WHERE m.channel_id=? AND m.msg_id=?", (channel_id, msg_id)).fetchone()
    return dict(r) if r else None


def get_thread(conn: sqlite3.Connection, channel_id: int, msg_id: int, max_depth: int = 50,
               max_replies: int = 200) -> Optional[dict]:
    """Le message, la chaîne des messages auxquels il répond, et les réponses directes."""
    msg = get_message(conn, channel_id, msg_id)
    if msg is None:
        return None
    ancestors, seen, cur = [], {msg_id}, msg
    while cur["reply_to_msg_id"] and len(ancestors) < max_depth and cur["reply_to_msg_id"] not in seen:
        seen.add(cur["reply_to_msg_id"])
        parent = get_message(conn, channel_id, cur["reply_to_msg_id"])
        if parent is None:
            ancestors.append({"missing_id": cur["reply_to_msg_id"]})
            break
        ancestors.append(parent)
        cur = parent
    ancestors.reverse()
    replies = [dict(r) for r in conn.execute(
        _MSG_SELECT + " WHERE m.channel_id=? AND m.reply_to_msg_id=? ORDER BY m.date_utc, m.msg_id LIMIT ?",
        (channel_id, msg_id, max_replies)).fetchall()]
    history = []
    if msg["sender_id"] is not None:
        history = [dict(r) for r in conn.execute(
            "SELECT observed_at, username, first_name, last_name FROM user_history WHERE user_id=? ORDER BY observed_at",
            (msg["sender_id"],)).fetchall()]
    return {"message": msg, "ancestors": ancestors, "replies": replies, "history": history}


# ------------------------------------------------------------------------ rendu
def short_date(iso: Optional[str]) -> str:
    return iso[:19].replace("T", " ") if iso else ""


def _who(m: dict) -> str:
    parts = []
    if m.get("username"):
        parts.append("@" + m["username"])
    if m.get("name"):
        parts.append(m["name"])
    label = " · ".join(parts) if parts else "expéditeur inconnu"
    return f"{label} (id {m['sender_id']})" if m.get("sender_id") is not None else label


def _block(m: dict, kind: str) -> str:
    """Un message en HTML. Tout texte venant de Telegram est échappé : il ne peut pas injecter de contenu."""
    if "missing_id" in m:
        return (f"<div style='margin:6px 0 6px 0;color:#6b7785'><i>Message {m['missing_id']} "
                f"non présent dans la base (antérieur à la collecte, ou supprimé).</i></div>")
    text = html.escape(m.get("text") or "").replace("\n", "<br>") or "<i>(pas de texte)</i>"
    bits = [html.escape(short_date(m["date_utc"])) + " UTC", html.escape(_who(m)), f"n° {m['msg_id']}"]
    if m.get("edit_date_utc"):
        bits.append("modifié " + html.escape(short_date(m["edit_date_utc"])))
    meta = " &nbsp;·&nbsp; ".join(bits)
    extra = ""
    if m.get("deleted_seen_utc"):
        extra += (f"<div style='color:#c0392b'>Supprimé du groupe, constaté le "
                  f"{html.escape(short_date(m['deleted_seen_utc']))} UTC "
                  f"({'en direct' if m.get('deleted_source') == 'direct' else 'à la relecture, date exacte inconnue'})</div>")
    if m.get("media_name"):
        extra += f"<div>Média : {html.escape(m['media_name'])}"
        if m.get("media_path"):
            extra += f" &nbsp;→ {html.escape(m['media_path'])}"
        extra += "</div>"
    style = {
        "main": "background:rgba(90,140,200,0.18);border-left:4px solid #1f6f6b;padding:8px 10px;margin:8px 0",
        "ancestor": "border-left:3px solid #6b7785;padding:4px 10px;margin:4px 0",
        "reply": "border-left:3px solid #6b7785;padding:4px 10px;margin:4px 0 4px 28px",
    }[kind]
    return f"<div style='{style}'><div style='color:#6b7785;font-size:small'>{meta}</div><div>{text}</div>{extra}</div>"


def render_thread_html(thread: Optional[dict]) -> str:
    if not thread:
        return "<p>Sélectionnez un message pour voir son contexte.</p>"
    out = []
    if thread["ancestors"]:
        out.append("<p style='color:#6b7785'>Ce message répond à :</p>")
        out += [_block(a, "ancestor") for a in thread["ancestors"]]
    out.append(_block(thread["message"], "main"))
    if thread["replies"]:
        out.append(f"<p style='color:#6b7785'>{len(thread['replies'])} réponse(s) :</p>")
        out += [_block(r, "reply") for r in thread["replies"]]
    hist = thread["history"]
    if len(hist) > 1:
        out.append("<p style='color:#6b7785'>Pseudos successifs de cet expéditeur :</p><ul>")
        for h in hist:
            who = " ".join(x for x in (h["first_name"], h["last_name"]) if x)
            out.append(f"<li>{html.escape(short_date(h['observed_at']))} : "
                       f"{'@' + html.escape(h['username']) if h['username'] else 'sans pseudo'}"
                       f"{' — ' + html.escape(who) if who else ''}</li>")
        out.append("</ul>")
    return "".join(out)
