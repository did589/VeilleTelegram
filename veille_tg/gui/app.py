"""Fenêtre principale : relie les écrans au noyau de collecte."""
from __future__ import annotations

import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QInputDialog, QLineEdit, QMainWindow, QMessageBox, QTabWidget,
)

from .. import __version__, power
from ..collector import Collector
from ..config import Settings, app_dir
from ..integrity import verify_export
from .pages import ConnectPage, ResultsPage, RunPage, SourcesPage
from .worker import (
    AsyncThread, Bridge, LogSink, connect_and_list, export_async, run_job,
)

QSS = """
QPushButton#primary { background:#1f6f6b; color:white; border:none; padding:7px 18px; border-radius:4px; }
QPushButton#primary:hover { background:#25827d; }
QPushButton#primary:disabled { background:#7d9a98; color:#e6eeee; }
QLabel#hint { color:#7b8794; }
QLabel#status { padding:2px 0; }
QGroupBox { margin-top:10px; }
QGroupBox::title { subcontrol-origin: margin; left:8px; padding:0 4px; }
"""


class MainWindow(QMainWindow):
    TAB_CONNECT, TAB_SOURCES, TAB_RUN, TAB_DATA = range(4)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Veille Telegram {__version__}")
        self.resize(1120, 800)
        self.settings = Settings.load()
        self.thread = AsyncThread()
        self.thread.start_and_wait()
        self.bridge = Bridge()
        self.bridge.log.connect(lambda line: self.run_page.append_log(line))
        self.bridge.need_input.connect(self._ask_input)
        self.bridge.task_done.connect(self._task_done)
        self.col: Optional[Collector] = None
        self.dialogs: list = []
        self.job = None
        self.closing = False

        self.connect_page = ConnectPage()
        self.sources_page = SourcesPage()
        self.run_page = RunPage()
        self.results_page = ResultsPage()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.connect_page, "Connexion")
        self.tabs.addTab(self.sources_page, "Sources")
        self.tabs.addTab(self.run_page, "Collecte")
        self.tabs.addTab(self.results_page, "Données")
        self.setCentralWidget(self.tabs)
        self._set_connected(False)
        self.connect_page.load(self.settings)

        self.connect_page.connect_clicked.connect(self.on_connect)
        self.connect_page.disconnect_clicked.connect(self.on_disconnect)
        self.connect_page.browse_only_clicked.connect(self.on_browse_only)
        self.sources_page.changed.connect(self._sources_changed)
        self.run_page.start_clicked.connect(self.on_start)
        self.run_page.stop_clicked.connect(self.on_stop)
        self.run_page.export_clicked.connect(self.on_export_selected)
        self.run_page.folder_clicked.connect(self.open_case_folder)
        self.results_page.export_requested.connect(self.on_export_one)
        self.results_page.verify_requested.connect(self.on_verify)
        self.results_page.folder_requested.connect(self.open_case_folder)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)

    # ------------------------------------------------------------------ état
    def _set_connected(self, on: bool) -> None:
        self.tabs.setTabEnabled(self.TAB_SOURCES, on)
        self.tabs.setTabEnabled(self.TAB_RUN, on)

    def _sources_changed(self) -> None:
        self.sources_page.refresh_count()
        self.run_page.set_source_count(len(self.sources_page.selected()))

    def _tick(self) -> None:
        if self.job is not None and self.col is not None:
            self.run_page.set_counts(self.col.live_counts)

    def _task(self, coro, label: str):
        fut = self.thread.submit(coro)
        fut.add_done_callback(lambda f, lab=label: self.bridge.task_done.emit(f, lab))
        return fut

    def _case(self) -> Optional[Path]:
        return self.results_page.case or self.connect_page.case_dir()

    def _operator(self) -> str:
        return self.settings.operator or self.connect_page.operator.text().strip()

    # ------------------------------------------------------------ connexion
    def on_connect(self) -> None:
        err = self.connect_page.apply_to(self.settings)
        if err:
            QMessageBox.warning(self, "Connexion", err)
            return
        case = self.connect_page.case_dir()
        try:
            case.mkdir(parents=True, exist_ok=True)
            self.settings.save()
            self.col = Collector(self.settings, case, log=LogSink(self.bridge, case))
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Connexion", f"Impossible de préparer le dossier d'enquête :\n{e}")
            return
        self.connect_page.set_state("busy", "Connexion en cours… Telegram va vous envoyer un code.")
        self._task(connect_and_list(self.col, self.bridge), "connect")

    def on_disconnect(self) -> None:
        if self.job is not None:
            QMessageBox.information(self, "Déconnexion", "Arrêtez d'abord la collecte en cours.")
            return
        col, self.col = self.col, None
        self._set_connected(False)
        self.sources_page.set_dialogs([])
        self.connect_page.set_state("idle", "Déconnecté.")
        if col is not None:
            self._task(col.disconnect(), "disconnect")

    def on_browse_only(self) -> None:
        case = self.connect_page.case_dir()
        if case is None:
            QMessageBox.information(self, "Dossier d'enquête", "Choisissez d'abord un dossier d'enquête.")
            return
        if self.results_page.open_case(case):
            self.tabs.setCurrentIndex(self.TAB_DATA)

    def _ask_input(self, kind: str, fut) -> None:
        if kind == "code":
            title, label, mode = "Code de connexion", "Saisissez le code reçu dans votre application Telegram :", QLineEdit.EchoMode.Normal
        else:
            title, label, mode = "Vérification en deux étapes", "Saisissez le mot de passe de votre compte Telegram :", QLineEdit.EchoMode.Password
        text, ok = QInputDialog.getText(self, title, label, mode)
        loop = fut.get_loop()
        if ok and text.strip():
            loop.call_soon_threadsafe(fut.set_result, text.strip())
        else:
            loop.call_soon_threadsafe(fut.set_exception, RuntimeError("Connexion annulée."))

    # --------------------------------------------------------- tâches terminées
    def _task_done(self, fut, label: str) -> None:
        exc = fut.exception()
        if label == "connect":
            if exc is not None:
                if self.col is not None:
                    self.col.db.close()
                    self.col = None
                self.connect_page.set_state("idle", f"Échec de la connexion : {exc}")
                return
            self.dialogs = fut.result()
            self.sources_page.set_dialogs(self.dialogs)
            self.results_page.open_case(self.connect_page.case_dir())
            self._set_connected(True)
            self.connect_page.set_state("connected", f"Connecté. {len(self.dialogs)} canal(aux) et groupe(s) trouvé(s).")
            self.run_page.set_source_count(0)
            self.tabs.setCurrentIndex(self.TAB_SOURCES)
        elif label == "job":
            power.allow_sleep()
            self.job = None
            if exc is not None:
                self.run_page.set_running(False, f"Arrêtée sur erreur : {exc}")
                QMessageBox.critical(self, "Collecte", f"La collecte s'est arrêtée sur une erreur :\n{exc}")
            else:
                self.run_page.set_running(False, "Terminée. Les exports sont dans le dossier « exports ».")
            if self.results_page.case:
                self.results_page.open_case(self.results_page.case)
            if self.closing:
                self.close()
        elif label == "export":
            if exc is not None:
                QMessageBox.critical(self, "Export", f"L'export a échoué :\n{exc}")
                return
            out = fut.result()
            box = QMessageBox(self)
            box.setWindowTitle("Export terminé")
            box.setText(f"Export créé avec manifeste et empreintes :\n{out}")
            open_btn = box.addButton("Ouvrir le dossier", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Fermer", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is open_btn:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))

    # --------------------------------------------------------------- collecte
    def on_start(self) -> None:
        sel = self.sources_page.selected()
        if self.col is None or not sel:
            QMessageBox.information(self, "Collecte", "Cochez au moins une source dans l'onglet Sources.")
            return
        opts = self.run_page.options()
        if opts.mode == "listen":
            power.keep_awake()
        self.run_page.set_running(True, "Écoute en cours…" if opts.mode == "listen" else "Collecte en cours…")
        self.run_page.append_log(f"— Démarrage : {len(sel)} source(s), {'écoute en direct' if opts.mode == 'listen' else 'collecte'} —")
        self.job = self._task(run_job(self.col, sel, opts, self.settings.operator), "job")

    def on_stop(self) -> None:
        if self.col is not None and self.job is not None:
            self.col.stop()
            self.run_page.stop_btn.setEnabled(False)
            self.run_page.state.setText("Arrêt en cours : fin des téléchargements puis export…")

    # ---------------------------------------------------------------- exports
    def on_export_selected(self) -> None:
        sel = self.sources_page.selected()
        case = self._case()
        if not sel or case is None:
            QMessageBox.information(self, "Export", "Cochez au moins une source.")
            return
        for d in sel:
            self._task(export_async(case, d.peer_id, self._operator()), "export")

    def on_export_one(self, channel_id: int) -> None:
        case = self.results_page.case
        if case is None:
            return
        self._task(export_async(case, channel_id, self._operator()), "export")

    def on_verify(self) -> None:
        start = str((self.results_page.case or Path.home()) / "exports")
        d = QFileDialog.getExistingDirectory(self, "Choisir le dossier d'un export à vérifier", start)
        if not d:
            return
        try:
            problems = verify_export(Path(d))
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Vérification", f"Vérification impossible :\n{e}")
            return
        if problems:
            QMessageBox.warning(self, "Vérification", "Anomalies détectées :\n- " + "\n- ".join(problems))
        else:
            QMessageBox.information(self, "Vérification", "Tous les fichiers correspondent aux empreintes du manifeste.")

    def open_case_folder(self) -> None:
        case = self._case()
        if case is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(case)))

    # --------------------------------------------------------------- fermeture
    def closeEvent(self, event) -> None:  # noqa: N802
        if self.job is not None and not self.job.done():
            answer = QMessageBox.question(
                self, "Collecte en cours",
                "Une collecte est en cours. L'arrêter, exporter les données puis fermer ?")
            if answer == QMessageBox.StandardButton.Yes:
                self.closing = True
                self.on_stop()
            event.ignore()
            return
        self.timer.stop()
        self.results_page.close_db()
        if self.col is not None:
            try:
                self.thread.submit(self.col.disconnect()).result(timeout=15)
            except Exception:  # noqa: BLE001
                pass
        self.thread.shutdown()
        event.accept()


def _prepare_frozen_streams() -> None:
    """Dans l'exécutable sans console, stdout/stderr n'existent pas : on les redirige vers un fichier."""
    if getattr(sys, "frozen", False):
        try:
            log = open(app_dir() / "erreurs.log", "a", encoding="utf-8")
        except OSError:
            return
        sys.stderr = log
        if sys.stdout is None:
            sys.stdout = log


def _install_crash_handler() -> None:
    """Une erreur imprévue s'affiche dans une fenêtre et est écrite dans erreur_fatale.log :
    sans cela, elle serait invisible dans l'exécutable."""
    def hook(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        path = app_dir() / "erreur_fatale.log"
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"\n--- {datetime.now():%Y-%m-%d %H:%M:%S} ---\n{text}")
        except OSError:
            pass
        try:
            QMessageBox.critical(None, "Erreur inattendue",
                                 f"Une erreur inattendue s'est produite :\n{exc}\n\nDétails enregistrés dans :\n{path}")
        except Exception:  # noqa: BLE001
            pass
    sys.excepthook = hook


def main() -> None:
    _prepare_frozen_streams()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    _install_crash_handler()
    win = MainWindow()
    win.show()
    if "--autotest" in sys.argv:          # démarre, affiche la fenêtre, puis quitte : vérifie une installation
        QTimer.singleShot(1500, win.close)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
