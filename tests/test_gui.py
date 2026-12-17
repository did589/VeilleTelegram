"""Test de l'interface hors écran (QT_QPA_PLATFORM=offscreen) avec un faux client Telegram."""
import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

os.environ["QT_QPA_PLATFORM"] = "offscreen"
TMP = tempfile.mkdtemp()
os.environ["XDG_DATA_HOME"] = TMP          # réglages isolés
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from test_collector import FakeClient, FakeMsg, PEER
from veille_tg.collector import Collector, DialogInfo
from veille_tg.config import Settings
from veille_tg.gui import app as appmod
from veille_tg.gui.worker import LogSink
from veille_tg.integrity import verify_export

SHOTS = Path(os.environ.get("SHOTS", TMP))
QMessageBox.exec = lambda self: 0          # aucune boîte modale pendant le test


def pump(app, ms):
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def main():
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(appmod.QSS)
    win = appmod.MainWindow()
    win.show()

    # --- validation des champs de connexion
    cp = win.connect_page
    s = Settings()
    assert "dossier" in cp.apply_to(s)
    cp.case_edit.setText(str(Path(TMP) / "enquete"))
    assert "api_id" in cp.apply_to(s)
    cp.api_id.setText("123456"); cp.api_hash.setText("abc"); cp.phone.setText("0612345678")
    assert "international" in cp.apply_to(s)
    cp.phone.setText("+33612345678")
    assert "opérateur" in cp.apply_to(s)
    cp.operator.setText("op1")
    assert cp.apply_to(s) is None and s.api_id == 123456 and s.phone == "+33612345678"

    # --- connexion simulée : collecteur branché sur un faux client
    case = Path(TMP) / "enquete"
    case.mkdir()
    win.settings = Settings(api_id=1, api_hash="x", phone="+330000", operator="op1",
                            download_media=False, rescan_last=10)
    win.col = Collector(win.settings, case, log=LogSink(win.bridge, case))
    win.col.client = FakeClient()
    st = win.col.client.store
    for i in range(1, 4):
        st[i] = FakeMsg(i, f"message {i}")
    st[3].reply_to_msg_id = 1
    st[2] = FakeMsg(2, "<script>alert(1)</script> <b>gras</b> & co")
    dlg = DialogInfo(PEER, 1000000001, "Groupe test", "groupe_test", "groupe", object())
    win.dialogs = [dlg]
    win.sources_page.set_dialogs([dlg])
    win._set_connected(True)
    win.results_page.case = case
    assert win.sources_page.table.rowCount() == 1
    win.sources_page.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    pump(app, 100)
    assert len(win.sources_page.selected()) == 1
    assert "1 source" in win.run_page.sources_label.text()

    # --- écoute : démarrage, message en direct, suppression, arrêt
    win.run_page.listen_radio.setChecked(True)
    win.on_start()
    pump(app, 800)
    assert win.job is not None and not win.run_page.start_btn.isEnabled() and win.run_page.stop_btn.isEnabled()
    h = {type(ev).__name__: cb for cb, ev in win.col.client.handlers}
    st[4] = FakeMsg(4, "reçu en direct")
    asyncio.run_coroutine_threadsafe(
        h["NewMessage"](SimpleNamespace(chat_id=PEER, message=st[4])), win.thread.loop).result(5)
    asyncio.run_coroutine_threadsafe(
        h["MessageDeleted"](SimpleNamespace(chat_id=PEER, deleted_ids=[1])), win.thread.loop).result(5)
    pump(app, 1200)
    assert "1 reçus" in win.run_page.counts.text() and "1 supprimés" in win.run_page.counts.text(), win.run_page.counts.text()
    assert "Écoute en direct active" in win.run_page.log.toPlainText()
    win.tabs.setCurrentIndex(win.TAB_RUN); pump(app, 150)
    win.grab().save(str(SHOTS / "gui_collecte.png"))
    win.on_stop()
    t0 = time.time()
    while win.job is not None and time.time() - t0 < 15:
        pump(app, 100)
    assert win.job is None, "la collecte aurait dû s'arrêter"
    assert win.run_page.start_btn.isEnabled() and not win.run_page.stop_btn.isEnabled()
    exports = sorted((case / "exports").glob("export_*"))
    assert exports and verify_export(exports[-1]) == [], exports
    assert (case / "outil.log").exists()

    # --- consultation des données
    rp = win.results_page
    assert rp.open_case(case) and rp.source.count() == 1
    assert rp.table.rowCount() == 4, rp.table.rowCount()
    rp.text.setText("direct"); rp.refresh()
    assert rp.table.rowCount() == 1
    rp.text.setText(""); rp.user.setText("@alpha"); rp.refresh()
    assert rp.table.rowCount() == 4
    rp.user.setText("inconnu"); rp.refresh()
    assert rp.table.rowCount() == 0
    rp.user.setText(""); rp.deleted.setChecked(True); rp.refresh()
    assert rp.table.rowCount() == 1 and rp.table.item(0, 6).text() == "oui"
    rp.deleted.setChecked(False); rp.refresh()
    # message 3 répond au 1 (supprimé) : le fil montre le parent et la suppression
    row = next(r for r in range(rp.table.rowCount()) if rp.table.item(r, 1).text() == "3")
    rp.table.selectRow(row); pump(app, 100)
    html = rp.detail.toHtml()
    assert "message 1" in html and "Supprimé du groupe" in html, "fil de réponses incomplet"
    # message 2 : le HTML malveillant doit être affiché comme du texte, jamais interprété
    row = next(r for r in range(rp.table.rowCount()) if rp.table.item(r, 1).text() == "2")
    rp.table.selectRow(row); pump(app, 100)
    plain = rp.detail.toPlainText()
    assert "<script>alert(1)</script>" in plain and "<b>gras</b>" in plain, plain
    win.tabs.setCurrentIndex(win.TAB_DATA); pump(app, 100)
    win.grab().save(str(SHOTS / "gui_donnees.png"))

    # --- export depuis l'interface
    n = len(list((case / "exports").glob("export_*")))
    win.on_export_one(PEER); pump(app, 1500)
    assert len(list((case / "exports").glob("export_*"))) == n + 1

    win.tabs.setCurrentIndex(win.TAB_SOURCES); pump(app, 100)
    win.grab().save(str(SHOTS / "gui_sources.png"))
    win.tabs.setCurrentIndex(win.TAB_CONNECT); pump(app, 100)
    win.grab().save(str(SHOTS / "gui_connexion.png"))

    win.close(); pump(app, 200)
    print("Tests de l'interface : OK")


if __name__ == "__main__":
    main()
