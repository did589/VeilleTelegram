"""Teste la logique du collecteur avec un faux client Telegram (aucun réseau)."""
import asyncio
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from telethon.tl.types import User

from veille_tg.collector import Collector, DialogInfo
from veille_tg.config import Settings
from veille_tg.integrity import export_channel, verify_export

PEER = -1001000000001
T0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=3)   # dates relatives à maintenant
ALPHA = User(id=7, first_name="Alpha", username="alpha")


class FakeMsg:
    def __init__(self, mid, text, ttl=None, edited=None, minutes=None):
        self.id, self.text = mid, text
        self.date = T0 + timedelta(minutes=minutes if minutes is not None else mid)
        self.sender, self.sender_id = ALPHA, 7
        self.post, self.post_author = False, None
        self.reply_to_msg_id, self.fwd_from = None, None
        self.edit_date, self.views, self.forwards = edited, 1, 0
        self.file, self.replies, self.ttl_period = None, None, ttl

    def to_dict(self):
        return {"id": self.id, "text": self.text}

    async def get_sender(self):
        return self.sender


class FakeClient:
    def __init__(self):
        self.store = {}
        self.handlers = []

    async def iter_messages(self, entity, limit=None, min_id=None, reverse=False, reply_to=None):
        msgs = sorted(self.store.values(), key=lambda m: m.id, reverse=not reverse)
        if min_id:
            msgs = [m for m in msgs if m.id > min_id]
        for m in (msgs[:limit] if limit else msgs):
            yield m

    async def get_messages(self, entity, ids=None):
        return [self.store.get(i) for i in ids]

    async def __call__(self, *a, **k):
        raise RuntimeError("non disponible dans le test")

    def add_event_handler(self, cb, ev): self.handlers.append((cb, ev))
    def remove_event_handler(self, cb, ev): self.handlers.remove((cb, ev))
    def is_connected(self): return True


def make(tmp):
    s = Settings(api_id=1, api_hash="x", phone="+330000", operator="op1", download_media=False, rescan_last=5)
    col = Collector(s, tmp, log=lambda m: None)
    col.client = FakeClient()
    dlg = DialogInfo(PEER, 1000000001, "Groupe test", None, "groupe", object())
    return col, dlg


def q(col, sql, *a):
    return col.db.conn.execute(sql, a).fetchall()


class MediaMsg(FakeMsg):
    """Message avec média : mesure les téléchargements simultanés, comme le fait Windows (verrou de fichier)."""
    stats = {"calls": 0, "active": 0, "max_active": 0, "fail": 0}

    def __init__(self, mid, text="photo"):
        super().__init__(mid, text)
        self.file = SimpleNamespace(name="p.jpg", ext=".jpg", size=100)

    async def download_media(self, file=None, progress_callback=None):
        st = MediaMsg.stats
        st["calls"] += 1
        st["active"] += 1
        st["max_active"] = max(st["max_active"], st["active"])
        try:
            await asyncio.sleep(0.2)
            if st["fail"] > 0:
                st["fail"] -= 1
                raise OSError("[WinError 32] fichier utilisé par un autre processus")
            Path(file).write_bytes(b"contenu de l'image")
        finally:
            st["active"] -= 1


async def test_media(tmp):
    col, dlg = make(tmp)
    col.s.download_media = True
    st = MediaMsg.stats

    # 1) réception + modification + relecture du même message en même temps : un seul téléchargement
    m = MediaMsg(1)
    col.client.store[1] = m
    await col._handle(m, dlg, {"new": 0, "updated": 0}, mode="direct", defer_media=True)   # réception
    await col._handle(m, dlg, {"new": 0, "updated": 0}, mode="direct", defer_media=True)   # modification
    rescan = asyncio.create_task(col._handle(m, dlg, {"new": 0, "updated": 0}))              # relecture
    await rescan
    await asyncio.gather(*list(col._tasks))
    assert st["calls"] == 1 and st["max_active"] == 1, st
    r = q(col, "SELECT media_path, media_sha256 FROM messages WHERE msg_id=1")[0]
    assert r[0] and r[1], tuple(r)
    folder = tmp / "media" / str(abs(PEER))
    assert (folder / "1.jpg").exists() and not list(folder.glob("*.part"))

    # 2) échec ponctuel : le média est signalé, puis récupéré à la reprise
    st.update(calls=0, fail=1)
    m2 = MediaMsg(2)
    col.client.store[2] = m2
    await col._handle(m2, dlg, {"new": 0, "updated": 0})
    r = q(col, "SELECT media_name, media_path FROM messages WHERE msg_id=2")[0]
    assert r[1] is None and "non téléchargé" in r[0], tuple(r)
    assert col.db.messages_missing_media(PEER) == [(2, r[0])]
    assert await col.retry_missing_media(dlg) == 1
    r = q(col, "SELECT media_name, media_path FROM messages WHERE msg_id=2")[0]
    assert r[1] and r[0] == ".jpg" or r[0] == "p.jpg", tuple(r)
    assert "non téléchargé" not in r[0] and col.db.messages_missing_media(PEER) == []
    print("  médias : un seul téléchargement par message, reprise après échec : OK")


async def test_rescan(tmp):
    col, dlg = make(tmp)
    for i in range(1, 6):
        col.client.store[i] = FakeMsg(i, f"msg {i}")
    st = await col.collect(dlg)
    assert st["new"] == 5, st
    # message 3 modifié, message 2 supprimé, message 6 nouveau
    col.client.store[3] = FakeMsg(3, "msg 3 MODIFIÉ", edited=T0 + timedelta(hours=1))
    del col.client.store[2]
    col.client.store[6] = FakeMsg(6, "msg 6")
    st = await col.collect(dlg)
    assert st["new"] == 1 and st["updated"] == 1, st
    assert q(col, "SELECT COUNT(*) FROM message_history")[0][0] == 1
    d = q(col, "SELECT deleted_seen_utc, deleted_source FROM messages WHERE msg_id=2")[0]
    assert d[0] and d[1] == "relecture", tuple(d)
    assert q(col, "SELECT COUNT(*) FROM messages WHERE deleted_seen_utc IS NOT NULL")[0][0] == 1
    assert col.db.missing_id_ranges(PEER) == []
    print("  relecture, modification, suppression constatée : OK")


async def test_live(tmp):
    col, dlg = make(tmp)
    col.client.store[1] = FakeMsg(1, "ancien")
    task = asyncio.create_task(col.listen([dlg], catchup_every_min=60))
    await asyncio.sleep(0.3)
    h = {type(ev).__name__: cb for cb, ev in col.client.handlers}
    assert set(h) == {"NewMessage", "MessageEdited", "MessageDeleted"}, h

    # message éphémère (24 h) reçu en direct, puis supprimé avant l'échéance
    col.client.store[2] = FakeMsg(2, "éphémère", ttl=86400, minutes=30)
    await h["NewMessage"](SimpleNamespace(chat_id=PEER, message=col.client.store[2]))
    r = q(col, "SELECT capture_mode, ttl_period, expires_utc FROM messages WHERE msg_id=2")[0]
    expected = (T0 + timedelta(minutes=30) + timedelta(days=1)).isoformat(timespec="seconds")
    assert r[0] == "direct" and r[1] == 86400 and r[2] == expected, (tuple(r), expected)

    # message modifié en direct : l'ancienne version est conservée
    col.client.store[2] = FakeMsg(2, "éphémère corrigé", ttl=86400, minutes=30, edited=T0 + timedelta(hours=2))
    await h["MessageEdited"](SimpleNamespace(chat_id=PEER, message=col.client.store[2]))
    assert q(col, "SELECT COUNT(*) FROM message_history WHERE msg_id=2")[0][0] == 1

    await h["MessageDeleted"](SimpleNamespace(chat_id=PEER, deleted_ids=[2]))
    d = q(col, "SELECT deleted_source FROM messages WHERE msg_id=2")[0]
    assert d[0] == "direct"
    # suppression venant d'un autre groupe ou sans groupe : ignorée sans erreur
    await h["MessageDeleted"](SimpleNamespace(chat_id=-100999, deleted_ids=[2]))
    await h["MessageDeleted"](SimpleNamespace(chat_id=None, deleted_ids=[1]))
    assert q(col, "SELECT deleted_seen_utc FROM messages WHERE msg_id=1")[0][0] is None

    # un message jamais vu : trou dans la numérotation
    col.client.store[5] = FakeMsg(5, "après le trou")
    await h["NewMessage"](SimpleNamespace(chat_id=PEER, message=col.client.store[5]))
    gaps = col.db.missing_id_ranges(PEER)
    assert [(g[0], g[1], g[2]) for g in gaps] == [(3, 4, 2)], gaps

    col.stop()
    await asyncio.wait_for(task, timeout=5)
    assert not col.client.handlers, "les écouteurs doivent être retirés à l'arrêt"

    out = export_channel(col.db, tmp, PEER, "op1")
    assert verify_export(out) == []
    rows = (out / "messages.csv").read_text(encoding="utf-8-sig").splitlines()
    r2 = [r for r in rows if r.startswith("2;")][0]
    assert "direct" in r2 and "supprimé AVANT l'échéance d'autodestruction" in r2, r2
    assert (out / "ids_manquants.csv").read_text(encoding="utf-8-sig").splitlines()[1].startswith("3;4;2;")
    print("  écoute directe, expiration, suppression avant échéance, trous : OK")


async def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as a:
        await test_rescan(Path(a))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as b:
        await test_live(Path(b))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as c:
        await test_media(Path(c))
    print("Tests du collecteur : OK")


if __name__ == "__main__":
    asyncio.run(main())
