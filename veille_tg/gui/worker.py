"""Pont entre l'interface Qt et le noyau asynchrone.
La collecte (asyncio + Telethon) tourne dans un thread dédié ; l'interface reste fluide
et reçoit les informations par signaux."""
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal

from ..collector import Collector
from ..db import CaseDB
from ..integrity import export_channel


class Bridge(QObject):
    log = Signal(str)
    need_input = Signal(str, object)      # ("code" | "password", future à résoudre)
    task_done = Signal(object, str)       # (future terminé, étiquette : connect | job | export | disconnect)


class AsyncThread(QThread):
    """Un thread qui fait tourner une boucle asyncio en continu."""

    def __init__(self) -> None:
        super().__init__()
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready = threading.Event()

    def run(self) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.run_forever()
        self.loop.close()

    def start_and_wait(self) -> None:
        self.start()
        self._ready.wait()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def shutdown(self) -> None:
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.wait(5000)


class LogSink:
    """Reçoit les messages du noyau : les affiche dans l'interface et les ajoute à outil.log
    dans le dossier d'enquête (trace de ce que l'outil a fait)."""

    def __init__(self, bridge: Bridge, case_dir: Path) -> None:
        self.bridge = bridge
        self.path = Path(case_dir) / "outil.log"

    def __call__(self, msg: str) -> None:
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  {msg}"
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
        self.bridge.log.emit(line)


@dataclass
class JobOptions:
    mode: str = "listen"                 # "listen" (écoute en direct) ou "collect" (collecte)
    initial_limit: Optional[int] = None  # None = tout l'historique disponible
    every_min: int = 15                  # rattrapage (écoute) ou répétition (collecte, 0 = une fois)
    members: bool = False
    comments: bool = False


def export_case(case_dir, channel_id: int, operator: str) -> Path:
    """Export avec empreintes, sur une connexion indépendante (utilisable pendant une collecte)."""
    db = CaseDB(Path(case_dir) / "veille.db")
    try:
        return export_channel(db, Path(case_dir), channel_id, operator)
    finally:
        db.close()


async def connect_and_list(col: Collector, bridge: Bridge):
    loop = asyncio.get_running_loop()

    async def ask(kind: str) -> str:
        fut = loop.create_future()
        bridge.need_input.emit(kind, fut)
        return await fut

    await col.connect(lambda: ask("code"), lambda: ask("password"))
    return await col.list_dialogs()


async def run_job(col: Collector, dialogs: list, opts: JobOptions, operator: str) -> list:
    """Exécute la collecte ou l'écoute choisie, puis exporte chaque source avec ses empreintes."""
    col.reset_stop()
    try:
        if opts.members:
            for d in dialogs:
                if col.stopped:
                    break
                await col.collect_members(d)
        if opts.mode == "listen":
            await col.listen(dialogs, catchup_every_min=max(1, opts.every_min),
                             initial_limit=opts.initial_limit, with_comments=opts.comments)
        else:
            while not col.stopped:
                for d in dialogs:
                    if col.stopped:
                        break
                    await col.collect(d, limit=opts.initial_limit, _reset=False)
                    if opts.comments and d.kind == "canal" and not col.stopped:
                        await col.collect_comments(d, _reset=False)
                if opts.every_min <= 0:
                    break
                col.log(f"Prochaine collecte dans {opts.every_min} min.")
                for _ in range(opts.every_min * 60):
                    if col.stopped:
                        break
                    await asyncio.sleep(1)
    finally:
        exports = []
        for d in dialogs:
            try:
                out = await asyncio.to_thread(export_case, col.case_dir, d.peer_id, operator)
                exports.append(out)
                col.log(f"Export avec empreintes : {out}")
            except Exception as e:  # noqa: BLE001
                col.log(f"Export impossible pour {d.title} : {e}")
    return exports


async def export_async(case_dir, channel_id: int, operator: str) -> Path:
    return await asyncio.to_thread(export_case, case_dir, channel_id, operator)
