"""Collecte Telegram (Telethon). Indépendant de toute interface : l'interface graphique
et la ligne de commande appellent les mêmes méthodes."""
from __future__ import annotations

import asyncio
import base64
import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable, Optional

from telethon import TelegramClient, events, utils
from telethon.errors import ChatAdminRequiredError, SessionPasswordNeededError
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.messages import GetFullChatRequest
from telethon.tl.types import Channel, Chat, User

from . import __version__
from .config import Settings
from .db import CaseDB, utcnow
from .integrity import sha256_file


@dataclass
class DialogInfo:
    peer_id: int          # identifiant « marqué » de Telethon (ex. -100123...), clé interne
    tg_id: int            # identifiant Telegram réel du canal/groupe
    title: str
    username: Optional[str]
    kind: str             # 'canal' ou 'groupe'
    entity: object


def _json_default(o):
    if isinstance(o, datetime):
        return o.isoformat()
    if isinstance(o, (bytes, bytearray)):
        return base64.b64encode(bytes(o)).decode("ascii")
    return str(o)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


class Collector:
    def __init__(self, settings: Settings, case_dir: Path, log: Callable[[str], None] = print):
        self.s = settings
        self.case_dir = Path(case_dir)
        self.case_dir.mkdir(parents=True, exist_ok=True)
        self.db = CaseDB(self.case_dir / "veille.db")
        self.log = log
        self.client: Optional[TelegramClient] = None
        self._stop = False
        self._tasks: set = set()      # téléchargements de médias en arrière-plan
        self._inflight: set = set()   # (canal, message) en cours de téléchargement
        self.live_counts: dict = {"new": 0, "edited": 0, "deleted": 0, "unattributed": 0}
        self._dl_locks: dict = {}     # un seul téléchargement à la fois par message

    # ----------------------------------------------------------------- session
    async def connect(self, ask_code: Callable[[], Awaitable[str]],
                      ask_password: Optional[Callable[[], Awaitable[str]]] = None) -> None:
        # flood_sleep_threshold élevé : Telethon attend lui-même la fin d'un FloodWait
        self.client = TelegramClient(self.s.session_path, int(self.s.api_id), self.s.api_hash,
                                     flood_sleep_threshold=24 * 3600,
                                     connection_retries=-1, retry_delay=5,   # reconnexion sans limite
                                     catch_up=True)                          # rejoue les mises à jour manquées
        await self.client.connect()
        if not await self.client.is_user_authorized():
            await self.client.send_code_request(self.s.phone)
            code = await ask_code()
            try:
                await self.client.sign_in(self.s.phone, code)
            except SessionPasswordNeededError:
                if ask_password is None:
                    raise
                await self.client.sign_in(password=await ask_password())
        me = await self.client.get_me()
        self.log(f"Connecté en tant que {me.first_name or ''} (id {me.id}).")

    async def disconnect(self) -> None:
        if self.client:
            await self.client.disconnect()
        self.db.close()

    def stop(self) -> None:
        """Demande l'arrêt propre de la collecte en cours."""
        self._stop = True

    def reset_stop(self) -> None:
        self._stop = False

    @property
    def stopped(self) -> bool:
        return self._stop

    # ----------------------------------------------------------------- dialogues
    async def list_dialogs(self) -> list[DialogInfo]:
        result = []
        async for d in self.client.iter_dialogs():
            if d.is_group:
                kind = "groupe"
            elif d.is_channel:
                kind = "canal"
            else:
                continue  # conversations privées et bots : hors périmètre
            ent = d.entity
            result.append(DialogInfo(d.id, ent.id, d.name or "", getattr(ent, "username", None), kind, ent))
        return result

    async def _participants_count(self, entity) -> Optional[int]:
        try:
            if isinstance(entity, Channel):
                full = await self.client(GetFullChannelRequest(entity))
                return full.full_chat.participants_count
            if isinstance(entity, Chat):
                full = await self.client(GetFullChatRequest(entity.id))
                return len(full.full_chat.participants.participants)
        except Exception as e:  # noqa: BLE001
            self.log(f"Nombre de membres indisponible : {e}")
        return None

    # ------------------------------------------------------------------- membres
    async def collect_members(self, dlg: DialogInfo) -> int:
        started = utcnow()
        count = await self._participants_count(dlg.entity)
        self.db.upsert_channel(dlg.peer_id, dlg.tg_id, dlg.title, dlg.username, dlg.kind, count)
        ids, note = [], ""
        try:
            async for u in self.client.iter_participants(dlg.entity):
                if self._stop:
                    note = "interrompu"
                    break
                self._store_user(u)
                ids.append(u.id)
        except ChatAdminRequiredError:
            note = "liste des membres non accessible (droits administrateur requis)"
            self.log(note)
        except Exception as e:  # noqa: BLE001
            note = f"erreur : {e}"
            self.log(note)
        self.db.set_members(dlg.peer_id, ids, utcnow())
        self.db.log_collection(started, utcnow(), self.s.operator, __version__, dlg.peer_id,
                               "membres", len(ids), 0, note)
        self.log(f"{len(ids)} membres enregistrés (annoncés : {count if count is not None else 'inconnu'}).")
        return len(ids)

    def _store_user(self, u: User) -> None:
        self.db.upsert_user({
            "user_id": u.id,
            "username": u.username,
            "first_name": u.first_name,
            "last_name": u.last_name,
            "phone": (u.phone if self.s.collect_phones else None),
            "is_bot": int(bool(u.bot)),
            "is_verified": int(bool(u.verified)),
            "is_deleted": int(bool(u.deleted)),
            "is_min": bool(getattr(u, "min", False)),
        })

    # --------------------------------------------------------------- écoute en direct
    async def listen(self, dialogs: list, catchup_every_min: int = 15, initial_limit: Optional[int] = None,
                     status_every_min: int = 60, with_comments: bool = False) -> None:
        """Enregistre chaque message à sa réception (texte immédiatement, médias en arrière-plan),
        ainsi que les modifications et les suppressions. Une relecture de rattrapage tourne au démarrage
        puis toutes les `catchup_every_min` minutes, pour combler toute coupure.
        S'arrête avec stop() ou Ctrl+C."""
        self._stop = False
        by_peer = {d.peer_id: d for d in dialogs}
        entities = [d.entity for d in dialogs]
        counts = self.live_counts
        for k in counts:
            counts[k] = 0
        started = utcnow()

        async def on_new(event):
            try:
                dlg = by_peer.get(event.chat_id)
                if dlg is None:
                    return
                await self._handle(event.message, dlg, {"new": 0, "updated": 0}, mode="direct", defer_media=True)
                self.db.commit()
                counts["new"] += 1
            except Exception as e:  # noqa: BLE001
                self.log(f"Erreur à la réception d'un message : {e}")

        async def on_edit(event):
            try:
                dlg = by_peer.get(event.chat_id)
                if dlg is None:
                    return
                await self._handle(event.message, dlg, {"new": 0, "updated": 0}, mode="direct", defer_media=True)
                self.db.commit()
                counts["edited"] += 1
            except Exception as e:  # noqa: BLE001
                self.log(f"Erreur sur une modification : {e}")

        async def on_delete(event):
            try:
                if event.chat_id is None:
                    # groupe classique : Telegram n'indique pas le groupe ; la relecture le constatera
                    counts["unattributed"] += len(event.deleted_ids or [])
                    return
                dlg = by_peer.get(event.chat_id)
                if dlg is None:
                    return
                done = self.db.mark_deleted(dlg.peer_id, event.deleted_ids or [], utcnow(), "direct")
                self.db.commit()
                counts["deleted"] += len(done)
                for mid, exp in done:
                    self.log(f"Message {mid} supprimé dans {dlg.title} (déjà capturé).")
            except Exception as e:  # noqa: BLE001
                self.log(f"Erreur sur une suppression : {e}")

        handlers = [
            (on_new, events.NewMessage(chats=entities)),
            (on_edit, events.MessageEdited(chats=entities)),
            (on_delete, events.MessageDeleted()),
        ]
        for cb, ev in handlers:          # enregistrés AVANT le rattrapage : aucun trou entre les deux
            self.client.add_event_handler(cb, ev)
        try:
            self.log("Rattrapage initial…")
            for d in dialogs:
                await self.collect(d, limit=initial_limit, _reset=False)
                if with_comments and d.kind == "canal" and not self._stop:
                    await self.collect_comments(d, _reset=False)
            self.log(f"Écoute en direct active sur {len(dialogs)} groupe(s)/canal(aux).")

            now = time.monotonic()
            next_catch = now + catchup_every_min * 60
            next_status = now + status_every_min * 60
            next_reconnect = 0.0
            while not self._stop:
                await asyncio.sleep(1)
                now = time.monotonic()
                if not self.client.is_connected() and now >= next_reconnect:
                    self.log("Connexion perdue, tentative de reconnexion…")
                    next_reconnect = now + 30
                    try:
                        await self.client.connect()
                    except Exception as e:  # noqa: BLE001
                        self.log(f"Reconnexion impossible pour l'instant : {e}")
                if now >= next_catch:
                    for d in dialogs:
                        if self._stop:
                            break
                        await self.collect(d, limit=None, _reset=False)
                        if with_comments and d.kind == "canal" and not self._stop:
                            await self.collect_comments(d, _reset=False)
                    next_catch = time.monotonic() + catchup_every_min * 60
                if now >= next_status:
                    self.log(f"[état] direct : {counts['new']} reçus, {counts['edited']} modifiés, "
                             f"{counts['deleted']} supprimés ; {len(self._tasks)} média(s) en cours.")
                    next_status = now + status_every_min * 60
        finally:
            for cb, ev in handlers:
                self.client.remove_event_handler(cb, ev)
            if self._tasks:
                self.log(f"Fin de {len(self._tasks)} téléchargement(s) de médias en cours…")
                await asyncio.gather(*list(self._tasks), return_exceptions=True)
            self.db.commit()
            for d in dialogs:
                self.db.log_collection(started, utcnow(), self.s.operator, __version__, d.peer_id, "écoute directe",
                                       counts["new"], counts["edited"],
                                       f"supprimés constatés en direct : {counts['deleted']} ; "
                                       f"suppressions non attribuables : {counts['unattributed']}")

    # ------------------------------------------------------------------ messages
    async def collect(self, dlg: DialogInfo, limit: Optional[int] = None, _reset: bool = True) -> dict:
        """Première collecte : les `limit` derniers messages (tout l'historique si None).
        Collectes suivantes : uniquement les messages plus récents que le dernier enregistré."""
        if _reset:
            self._stop = False
        started = utcnow()
        stats = {"new": 0, "updated": 0}
        self.db.upsert_channel(dlg.peer_id, dlg.tg_id, dlg.title, dlg.username, dlg.kind,
                               await self._participants_count(dlg.entity))
        last_id = self.db.max_msg_id(dlg.peer_id)
        n = 0
        if last_id:
            # 1) relecture des derniers messages : détecte les modifications de messages déjà connus
            if self.s.rescan_last > 0:
                returned, complete = set(), True
                async for m in self.client.iter_messages(dlg.entity, limit=self.s.rescan_last):
                    if self._stop:
                        complete = False
                        break
                    returned.add(m.id)
                    await self._handle(m, dlg, stats)
                if complete:
                    gone = self.db.mark_missing_from_rescan(dlg.peer_id, returned, self.s.rescan_last, utcnow())
                    for mid, exp in gone:
                        self.log(f"Message {mid} disparu de {dlg.title} (constaté à la relecture).")
            # 2) nouveaux messages, du plus ancien au plus récent
            it = self.client.iter_messages(dlg.entity, min_id=last_id, reverse=True)
        else:
            it = self.client.iter_messages(dlg.entity, limit=limit)

        async for m in it:
            if self._stop:
                break
            await self._handle(m, dlg, stats)
            n += 1
            if n % 200 == 0:
                self.db.commit()
                self.log(f"{n} messages traités…")
        if not self._stop:
            await self.retry_missing_media(dlg)
        await self._fetch_missing_parents(dlg, stats)
        self.db.commit()
        note = "interrompu par l'utilisateur" if self._stop else ""
        self.db.log_collection(started, utcnow(), self.s.operator, __version__, dlg.peer_id,
                               "messages", stats["new"], stats["updated"], note)
        self.log(f"Terminé : {stats['new']} nouveaux, {stats['updated']} modifiés.")
        return stats

    async def collect_comments(self, dlg: DialogInfo, max_posts: Optional[int] = None, _reset: bool = True) -> dict:
        """Lit (sans jamais écrire) les commentaires sous les publications d'un canal de diffusion.
        Ils sont stockés avec l'identifiant du groupe de discussion, et rattachés à leur publication.
        Seules les publications dont le nombre de commentaires a augmenté sont relues."""
        if _reset:
            self._stop = False
        started = utcnow()
        stats = {"new": 0, "updated": 0}
        todo = self.db.posts_needing_comments(dlg.peer_id, max_posts)
        if not todo:
            self.log("Aucune publication avec de nouveaux commentaires.")
            return stats
        self.log(f"{len(todo)} publication(s) avec commentaires à lire…")
        errors, note, done = 0, "", 0
        for post_id, last_comment in todo:
            if self._stop:
                note = "interrompu par l'utilisateur"
                break
            disc = None
            try:
                kwargs = {"reply_to": post_id}
                if last_comment:
                    kwargs["min_id"] = last_comment
                async for c in self.client.iter_messages(dlg.entity, **kwargs):
                    if disc is None:
                        chat = c.chat
                        disc = DialogInfo(c.chat_id, abs(c.chat_id), getattr(chat, "title", "") or "",
                                          getattr(chat, "username", None), "groupe de discussion", chat)
                        self.db.upsert_channel(disc.peer_id, disc.tg_id, disc.title, disc.username,
                                               disc.kind, None)
                    await self._handle(c, disc, stats)
                    self.db.link_comment(dlg.peer_id, post_id, disc.peer_id, c.id)
                errors = 0
            except Exception as e:  # noqa: BLE001
                errors += 1
                self.log(f"Commentaires de la publication {post_id} inaccessibles : {e}")
                if errors >= 3:
                    note = f"abandon après 3 échecs consécutifs : {e}"
                    self.log("Commentaires inaccessibles sur ce canal (3 échecs de suite) : arrêt de cette étape.")
                    break
            done += 1
            if done % 25 == 0:
                self.db.commit()
                self.log(f"{done}/{len(todo)} publications traitées…")
        self.db.commit()
        self.db.log_collection(started, utcnow(), self.s.operator, __version__, dlg.peer_id,
                               "commentaires", stats["new"], stats["updated"], note)
        self.log(f"Commentaires : {stats['new']} nouveaux.")
        return stats

    async def _fetch_missing_parents(self, dlg: DialogInfo, stats: dict) -> None:
        """Récupère les messages auxquels les réponses font référence (contexte des échanges)."""
        ids = self.db.missing_parent_ids(dlg.peer_id)
        for i in range(0, len(ids), 100):
            if self._stop:
                return
            batch = ids[i:i + 100]
            try:
                msgs = await self.client.get_messages(dlg.entity, ids=batch)
            except Exception as e:  # noqa: BLE001
                self.log(f"Messages parents indisponibles : {e}")
                return
            for m in msgs:
                if m:
                    await self._handle(m, dlg, stats)

    async def _handle(self, m, dlg: DialogInfo, stats: dict, mode: str = "relecture",
                      defer_media: bool = False) -> None:
        sender = m.sender
        if sender is None and m.sender_id and not m.post:
            try:
                sender = await m.get_sender()
            except Exception:  # noqa: BLE001
                sender = None

        sender_id = m.sender_id
        sender_type = None
        if isinstance(sender, User):
            self._store_user(sender)
            sender_type = "bot" if sender.bot else "utilisateur"
        elif sender is not None:
            # canal ou groupe qui écrit (administrateur anonyme, message envoyé « au nom d'un canal »)
            sid = utils.get_peer_id(sender)
            sender_id = sid
            if sid == dlg.peer_id:
                sender_type = "administrateur anonyme (au nom du groupe)"
            else:
                sender_type = "canal ou groupe"
                self.db.upsert_channel(sid, sender.id, getattr(sender, "title", "") or "",
                                       getattr(sender, "username", None), "expéditeur (canal/groupe)", None)
        if sender_id is None and m.post:
            sender_id = dlg.peer_id           # publication d'un canal de diffusion : l'auteur est le canal
            sender_type = "publication du canal"
        elif sender_type is None:
            sender_type = "inconnu" if sender_id is None else "utilisateur (profil non résolu)"

        media_name = media_path = media_sha = None
        if m.file:
            media_name = m.file.name or (m.file.ext or "média")
            if self.s.download_media:
                known = self.db.get_media(dlg.peer_id, m.id)
                if known and (self.case_dir / known[0]).exists():
                    media_path, media_sha = known          # déjà téléchargé : pas de nouveau calcul
                elif not defer_media:
                    media_path, media_sha, skipped = await self._download(m, dlg)
                    if skipped:
                        media_name = f"{media_name} [non téléchargé : {skipped}]"

        row = {
            "channel_id": dlg.peer_id,
            "msg_id": m.id,
            "date_utc": _iso(m.date),
            "sender_id": sender_id,
            "text": m.text or "",
            "reply_to_msg_id": m.reply_to_msg_id,
            "fwd_json": (json.dumps(m.fwd_from.to_dict(), default=_json_default, ensure_ascii=False)
                         if m.fwd_from else None),
            "edit_date_utc": _iso(m.edit_date),
            "views": m.views,
            "forwards": m.forwards,
            "media_name": media_name,
            "media_path": media_path,
            "media_sha256": media_sha,
            "raw_json": json.dumps(m.to_dict(), default=_json_default, ensure_ascii=False),
            "collected_at": utcnow(),
            "sender_type": sender_type,
            "post_author": m.post_author,
            "replies_count": (m.replies.replies if m.replies else None),
            "ttl_period": m.ttl_period,
            "expires_utc": (_iso(m.date + timedelta(seconds=m.ttl_period))
                            if m.ttl_period and m.date else None),
            "capture_mode": mode,
        }
        status = self.db.upsert_message(row)
        if status in ("new", "updated"):
            stats[status] += 1
        if defer_media and m.file and self.s.download_media and not media_path:
            # le texte est déjà enregistré : le média se télécharge en arrière-plan, sans bloquer l'écoute
            key = (dlg.peer_id, m.id)
            if key not in self._inflight:        # évite les téléchargements doublons (réception + modification)
                self._inflight.add(key)
                task = asyncio.create_task(self._media_task(m, dlg, media_name))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    async def _media_task(self, m, dlg: DialogInfo, media_name: str) -> None:
        try:
            path, sha, skipped = await self._download(m, dlg)
            if skipped:
                media_name = f"{media_name} [non téléchargé : {skipped}]"
            self.db.set_media(dlg.peer_id, m.id, media_name, path, sha)
            self.db.commit()
        except Exception as e:  # noqa: BLE001
            self.log(f"Média du message {m.id} : {e}")
        finally:
            self._inflight.discard((dlg.peer_id, m.id))

    @staticmethod
    async def _fs_retry(fn, tries: int = 6):
        """Windows (antivirus, indexation) peut verrouiller un fichier quelques instants : on réessaie."""
        for i in range(tries):
            try:
                return fn()
            except OSError:
                if i == tries - 1:
                    raise
                await asyncio.sleep(0.5 * (i + 1))

    async def _download(self, m, dlg: DialogInfo):
        """Retourne (chemin relatif, sha256, motif_si_non_telecharge).
        - un seul téléchargement à la fois par message (les autres attendent, puis réutilisent le fichier) ;
        - écriture dans un « .part » renommé une fois complet : une coupure ne laisse jamais un fichier
          incomplet passer pour un média valide."""
        max_mb = self.s.max_media_mb
        if max_mb > 0 and m.file.size and m.file.size > max_mb * 1024 * 1024:
            return None, None, f"taille > {max_mb} Mo"
        folder = self.case_dir / "media" / str(abs(dlg.peer_id))
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"{m.id}{m.file.ext or ''}"   # nommé par ID de message : pas de collision
        part = folder / f"{m.id}{m.file.ext or ''}.part"
        lock = self._dl_locks.setdefault((dlg.peer_id, m.id), asyncio.Lock())
        async with lock:
            try:
                if not dest.exists():
                    await self._fs_retry(lambda: part.unlink(missing_ok=True))
                    big = bool(m.file.size and m.file.size > 50 * 1024 * 1024)
                    if big:
                        self.log(f"Téléchargement du message {m.id} ({m.file.size // (1024 * 1024)} Mo)…")
                    last = {"pct": -1}

                    def progress(done, total):
                        if big and total:
                            pct = int(done * 100 / total) // 25 * 25
                            if pct != last["pct"]:
                                last["pct"] = pct
                                self.log(f"   message {m.id} : {pct} %")

                    await m.download_media(file=str(part), progress_callback=progress)
                    if not part.exists():
                        return None, None, "téléchargement impossible"
                    await self._fs_retry(lambda: part.replace(dest))
                return str(dest.relative_to(self.case_dir)), sha256_file(dest), None
            except Exception as e:  # noqa: BLE001
                self.log(f"Média du message {m.id} non téléchargé : {e}")
                return None, None, "erreur"

    async def retry_missing_media(self, dlg: DialogInfo) -> int:
        """Retente les médias restés non téléchargés (échec ponctuel, coupure). Les messages
        supprimés entre-temps ne sont plus récupérables."""
        if not self.s.download_media:
            return 0
        todo = self.db.messages_missing_media(dlg.peer_id)
        if not todo:
            return 0
        names = dict(todo)
        ok = 0
        ids = [mid for mid, _ in todo]
        for i in range(0, len(ids), 100):
            if self._stop:
                break
            try:
                msgs = await self.client.get_messages(dlg.entity, ids=ids[i:i + 100])
            except Exception as e:  # noqa: BLE001
                self.log(f"Reprise des médias impossible : {e}")
                return ok
            for m in msgs:
                if not m or not m.file:
                    continue
                path, sha, skipped = await self._download(m, dlg)
                base = names.get(m.id, "").split(" [non téléchargé")[0] or (m.file.name or m.file.ext or "média")
                if path:
                    self.db.set_media(dlg.peer_id, m.id, base, path, sha)
                    ok += 1
        self.db.commit()
        if ok:
            self.log(f"{ok} média(s) récupéré(s) à la reprise.")
        return ok
