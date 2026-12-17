"""Interface en ligne de commande provisoire, pour valider le noyau avant l'interface graphique.
Lancement :  python -m veille_tg.cli
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from . import power
from .collector import Collector
from .config import Settings
from .integrity import export_channel


async def _ainput(prompt: str) -> str:
    return (await asyncio.to_thread(input, prompt)).strip()


def _setup(s: Settings) -> Settings:
    print("Première configuration (identifiants créés sur https://my.telegram.org, rubrique API development tools).")
    s.api_id = int(input("api_id : ").strip())
    s.api_hash = input("api_hash : ").strip()
    s.phone = input("Numéro de téléphone du compte (format +33...) : ").strip()
    s.operator = input("Identifiant de l'opérateur (tracé dans le journal) : ").strip()
    s.save()
    return s


async def _yes(prompt: str) -> bool:
    return (await _ainput(prompt + " (o/n) : ")).lower().startswith("o")


async def _int(prompt: str, default: int) -> int:
    raw = await _ainput(prompt)
    return int(raw) if raw.isdigit() else default


async def run() -> None:
    s = Settings.load()
    if not s.is_complete():
        s = _setup(s)

    case_dir = Path(await _ainput("Dossier d'enquête (créé s'il n'existe pas) : "))
    col = Collector(s, case_dir)

    async def ask_code() -> str:
        return await _ainput("Code reçu dans l'application Telegram : ")

    async def ask_password() -> str:
        return await _ainput("Mot de passe de vérification en deux étapes : ")

    await col.connect(ask_code, ask_password)
    chosen = []
    try:
        dialogs = await col.list_dialogs()
        if not dialogs:
            print("Aucun canal ni groupe trouvé sur ce compte.")
            return
        for i, d in enumerate(dialogs, 1):
            print(f"{i:3}. [{d.kind}] {d.title}")

        mode = ""
        while mode not in ("1", "2"):
            mode = await _ainput("\nMode : 1 = collecte (ponctuelle ou périodique), 2 = écoute en direct : ")

        if mode == "1":
            while not chosen:
                raw = await _ainput("Numéro du canal/groupe : ")
                if raw.isdigit() and 1 <= int(raw) <= len(dialogs):
                    chosen = [dialogs[int(raw) - 1]]
                else:
                    print("Choix invalide.")
            dlg = chosen[0]
            if await _yes("Relever aussi la liste des membres ?"):
                await col.collect_members(dlg)
            with_comments = dlg.kind == "canal" and await _yes("Lire aussi les commentaires sous les publications ?")
            raw = await _ainput("Nombre de messages à récupérer à la première collecte (vide = tout) : ")
            limit = int(raw) if raw.isdigit() else None
            every = await _int("Répéter toutes les N minutes (0 = une seule fois) : ", 0)
            while True:
                await col.collect(dlg, limit=limit)
                if with_comments:
                    await col.collect_comments(dlg)
                if every <= 0:
                    break
                print(f"Prochaine collecte dans {every} min (Ctrl+C pour arrêter).")
                await asyncio.sleep(every * 60)
        else:
            while not chosen:
                raw = await _ainput("Numéros des groupes/canaux à écouter, séparés par des virgules (ex. 2,5) : ")
                nums = [x.strip() for x in raw.split(",") if x.strip()]
                if nums and all(x.isdigit() and 1 <= int(x) <= len(dialogs) for x in nums):
                    chosen = [dialogs[int(x) - 1] for x in dict.fromkeys(nums)]
                else:
                    print("Choix invalide.")
            if await _yes("Relever aussi la liste des membres de chacun ?"):
                for d in chosen:
                    await col.collect_members(d)
            raw = await _ainput("Au démarrage, nombre de messages passés à récupérer (vide = tout l'historique) : ")
            initial_limit = int(raw) if raw.isdigit() else None
            catch = await _int("Relecture de rattrapage toutes les N minutes (défaut 15) : ", 15)
            if power.keep_awake():
                print("Mise en veille de Windows désactivée pendant l'écoute.")
            else:
                print("Pensez à désactiver la mise en veille du poste : l'écoute doit rester active.")
            print("Ctrl+C pour arrêter : l'export avec empreintes se fera alors automatiquement.")
            await col.listen(chosen, catchup_every_min=max(1, catch), initial_limit=initial_limit)
    finally:
        for d in chosen:
            try:
                out = export_channel(col.db, case_dir, d.peer_id, s.operator)
                print(f"Export avec empreintes : {out}")
            except Exception as e:  # noqa: BLE001
                print(f"Export impossible pour {d.title} : {e}")
        power.allow_sleep()
        await col.disconnect()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\nArrêt demandé.")


if __name__ == "__main__":
    main()
