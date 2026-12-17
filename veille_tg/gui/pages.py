"""Écrans de l'application : connexion, sources, collecte, consultation des données."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QRadioButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout,
    QWidget,
)

from .. import browse
from ..config import Settings
from .worker import JobOptions


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    return lab


def _primary(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("primary")
    return b


# ===================================================================== connexion
class ConnectPage(QWidget):
    connect_clicked = Signal()
    disconnect_clicked = Signal()
    browse_only_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        root = QVBoxLayout(self)

        box = QGroupBox("Dossier d'enquête")
        lay = QVBoxLayout(box)
        row = QHBoxLayout()
        self.case_edit = QLineEdit()
        self.case_edit.setPlaceholderText("Choisissez ou créez un dossier : base, médias et exports y seront rangés")
        browse_btn = QPushButton("Parcourir…")
        browse_btn.clicked.connect(self._browse)
        row.addWidget(self.case_edit, 1)
        row.addWidget(browse_btn)
        lay.addLayout(row)
        root.addWidget(box)

        box = QGroupBox("Compte Telegram")
        form = QFormLayout(box)
        self.api_id = QLineEdit()
        self.api_hash = QLineEdit()
        self.api_hash.setEchoMode(QLineEdit.EchoMode.Password)
        self.phone = QLineEdit()
        self.phone.setPlaceholderText("+33…")
        self.operator = QLineEdit()
        self.operator.setPlaceholderText("Matricule, initiales ou nom : inscrit dans le journal et les exports")
        form.addRow("api_id", self.api_id)
        form.addRow("api_hash", self.api_hash)
        form.addRow("Téléphone du compte", self.phone)
        form.addRow("Identifiant de l'opérateur", self.operator)
        link = QLabel("Les identifiants API se créent sur <a href='https://my.telegram.org'>my.telegram.org</a> "
                      "(rubrique « API development tools »). Chaque utilisateur doit utiliser les siens.")
        link.setObjectName("hint")
        link.setWordWrap(True)
        link.setOpenExternalLinks(True)
        form.addRow(link)
        root.addWidget(box)

        box = QGroupBox("Options de collecte")
        lay = QVBoxLayout(box)
        self.collect_phones = QCheckBox("Relever les numéros de téléphone des membres lorsqu'ils sont visibles (donnée sensible)")
        self.download_media = QCheckBox("Télécharger les médias")
        lay.addWidget(self.collect_phones)
        lay.addWidget(self.download_media)
        row = QHBoxLayout()
        row.addWidget(QLabel("Taille maximale d'un média"))
        self.max_media = QSpinBox()
        self.max_media.setRange(0, 100000)
        self.max_media.setSuffix(" Mo")
        self.max_media.setSpecialValueText("illimitée")
        row.addWidget(self.max_media)
        row.addSpacing(24)
        row.addWidget(QLabel("À chaque relecture, revérifier les"))
        self.rescan = QSpinBox()
        self.rescan.setRange(0, 1000)
        self.rescan.setSuffix(" derniers messages")
        row.addWidget(self.rescan)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_hint("La revérification détecte les messages modifiés ou supprimés depuis la dernière lecture."))
        root.addWidget(box)

        row = QHBoxLayout()
        self.connect_btn = _primary("Se connecter à Telegram")
        self.connect_btn.clicked.connect(self.connect_clicked)
        self.disconnect_btn = QPushButton("Se déconnecter")
        self.disconnect_btn.clicked.connect(self.disconnect_clicked)
        self.disconnect_btn.hide()
        self.browse_btn = QPushButton("Consulter le dossier sans se connecter")
        self.browse_btn.clicked.connect(self.browse_only_clicked)
        row.addWidget(self.connect_btn)
        row.addWidget(self.disconnect_btn)
        row.addWidget(self.browse_btn)
        row.addStretch(1)
        root.addLayout(row)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        root.addStretch(1)

        self._fields = [self.case_edit, self.api_id, self.api_hash, self.phone, self.operator,
                        self.collect_phones, self.download_media, self.max_media, self.rescan]

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier d'enquête", self.case_edit.text() or str(Path.home()))
        if d:
            self.case_edit.setText(d)

    def load(self, s: Settings) -> None:
        self.case_edit.setText(s.last_case_dir)
        self.api_id.setText(str(s.api_id) if s.api_id else "")
        self.api_hash.setText(s.api_hash)
        self.phone.setText(s.phone)
        self.operator.setText(s.operator)
        self.collect_phones.setChecked(s.collect_phones)
        self.download_media.setChecked(s.download_media)
        self.max_media.setValue(s.max_media_mb)
        self.rescan.setValue(s.rescan_last)

    def apply_to(self, s: Settings) -> Optional[str]:
        """Copie les champs dans les réglages. Retourne un message d'erreur si quelque chose manque."""
        if not self.case_edit.text().strip():
            return "Choisissez un dossier d'enquête."
        if not self.api_id.text().strip().isdigit():
            return "L'api_id doit être un nombre."
        if not self.api_hash.text().strip():
            return "L'api_hash est vide."
        phone = self.phone.text().strip().replace(" ", "")
        if not phone.startswith("+") or not phone[1:].isdigit():
            return "Le téléphone doit être au format international, par exemple +33612345678."
        if not self.operator.text().strip():
            return "Indiquez un identifiant d'opérateur : il est tracé dans le journal et les exports."
        s.api_id = int(self.api_id.text().strip())
        s.api_hash = self.api_hash.text().strip()
        s.phone = phone
        s.operator = self.operator.text().strip()
        s.collect_phones = self.collect_phones.isChecked()
        s.download_media = self.download_media.isChecked()
        s.max_media_mb = self.max_media.value()
        s.rescan_last = self.rescan.value()
        s.last_case_dir = self.case_edit.text().strip()
        return None

    def case_dir(self) -> Optional[Path]:
        t = self.case_edit.text().strip()
        return Path(t) if t else None

    def set_state(self, state: str, message: str = "") -> None:
        """state : 'idle' | 'busy' | 'connected'"""
        for w in self._fields:
            w.setEnabled(state == "idle")
        self.connect_btn.setVisible(state != "connected")
        self.connect_btn.setEnabled(state == "idle")
        self.disconnect_btn.setVisible(state == "connected")
        self.browse_btn.setEnabled(state != "busy")
        self.status.setText(message)


# ======================================================================= sources
class SourcesPage(QWidget):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._dialogs: list = []
        root = QVBoxLayout(self)
        root.addWidget(_hint("Cochez les canaux et groupes à surveiller. Seuls ceux que ce compte a rejoints "
                             "ou peut lire apparaissent ici."))
        row = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtrer par nom…")
        self.filter.textChanged.connect(self._apply_filter)
        all_btn = QPushButton("Tout cocher")
        none_btn = QPushButton("Tout décocher")
        all_btn.clicked.connect(lambda: self._set_all(True))
        none_btn.clicked.connect(lambda: self._set_all(False))
        row.addWidget(self.filter, 1)
        row.addWidget(all_btn)
        row.addWidget(none_btn)
        root.addLayout(row)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "Type", "Nom", "Pseudo public"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemChanged.connect(lambda _i: self.changed.emit())
        root.addWidget(self.table, 1)
        self.count = QLabel("")
        root.addWidget(self.count)

    def set_dialogs(self, dialogs: list) -> None:
        self._dialogs = list(dialogs)
        self.table.blockSignals(True)
        self.table.setRowCount(len(dialogs))
        for r, d in enumerate(dialogs):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(r, 0, chk)
            self.table.setItem(r, 1, QTableWidgetItem(d.kind))
            self.table.setItem(r, 2, QTableWidgetItem(d.title))
            self.table.setItem(r, 3, QTableWidgetItem(("@" + d.username) if d.username else ""))
        self.table.blockSignals(False)
        self._update_count()
        self.changed.emit()

    def selected(self) -> list:
        out = []
        for r, d in enumerate(self._dialogs):
            item = self.table.item(r, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                out.append(d)
        return out

    def _set_all(self, on: bool) -> None:
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            if not self.table.isRowHidden(r):
                self.table.item(r, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.table.blockSignals(False)
        self._update_count()
        self.changed.emit()

    def _apply_filter(self, text: str) -> None:
        t = text.strip().lower()
        for r, d in enumerate(self._dialogs):
            self.table.setRowHidden(r, bool(t) and t not in d.title.lower() and t not in (d.username or "").lower())

    def _update_count(self) -> None:
        self.count.setText(f"{len(self.selected())} sélectionné(s) sur {len(self._dialogs)}")

    def refresh_count(self) -> None:
        self._update_count()


# ======================================================================= collecte
class RunPage(QWidget):
    start_clicked = Signal()
    stop_clicked = Signal()
    export_clicked = Signal()
    folder_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        root = QVBoxLayout(self)
        self.sources_label = QLabel("Aucune source sélectionnée.")
        root.addWidget(self.sources_label)

        box = QGroupBox("Mode")
        lay = QVBoxLayout(box)
        self.listen_radio = QRadioButton("Écoute en direct : enregistre chaque message dès son arrivée")
        self.collect_radio = QRadioButton("Collecte : relève l'historique, une fois ou à intervalle régulier")
        self.listen_radio.setChecked(True)
        lay.addWidget(self.listen_radio)
        lay.addWidget(_hint("À préférer pour les groupes où les messages disparaissent. L'ordinateur doit rester "
                            "allumé et connecté ; la mise en veille de Windows est désactivée pendant l'écoute."))
        lay.addWidget(self.collect_radio)
        root.addWidget(box)

        box = QGroupBox("Réglages")
        lay = QVBoxLayout(box)
        row = QHBoxLayout()
        self.all_radio = QRadioButton("Tout l'historique disponible")
        self.limit_radio = QRadioButton("Seulement les")
        self.all_radio.setChecked(True)
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(1, 10_000_000)
        self.limit_spin.setValue(200)
        self.limit_spin.setSuffix(" derniers messages")
        self.limit_spin.setEnabled(False)
        self.limit_radio.toggled.connect(self.limit_spin.setEnabled)
        grp = QButtonGroup(self)
        grp.addButton(self.all_radio)
        grp.addButton(self.limit_radio)
        row.addWidget(QLabel("Au départ :"))
        row.addWidget(self.all_radio)
        row.addWidget(self.limit_radio)
        row.addWidget(self.limit_spin)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.every_label = QLabel()
        self.every = QSpinBox()
        self.every.setSuffix(" min")
        row.addWidget(self.every_label)
        row.addWidget(self.every)
        row.addStretch(1)
        lay.addLayout(row)
        self.members = QCheckBox("Relever aussi la liste des membres (peut exiger des droits d'administrateur)")
        self.comments = QCheckBox("Lire aussi les commentaires sous les publications des canaux")
        lay.addWidget(self.members)
        lay.addWidget(self.comments)
        root.addWidget(box)
        self.listen_radio.toggled.connect(self._mode_changed)
        self._mode_changed(True)

        row = QHBoxLayout()
        self.start_btn = _primary("Démarrer")
        self.stop_btn = QPushButton("Arrêter et exporter")
        self.stop_btn.setEnabled(False)
        self.export_btn = QPushButton("Exporter maintenant")
        self.folder_btn = QPushButton("Ouvrir le dossier d'enquête")
        self.start_btn.clicked.connect(self.start_clicked)
        self.stop_btn.clicked.connect(self.stop_clicked)
        self.export_btn.clicked.connect(self.export_clicked)
        self.folder_btn.clicked.connect(self.folder_clicked)
        for b in (self.start_btn, self.stop_btn, self.export_btn, self.folder_btn):
            row.addWidget(b)
        row.addStretch(1)
        root.addLayout(row)

        self.state = QLabel("En attente.")
        self.state.setObjectName("status")
        self.counts = QLabel("")
        root.addWidget(self.state)
        root.addWidget(self.counts)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        root.addWidget(self.log, 1)

    def _mode_changed(self, listen: bool) -> None:
        if listen:
            self.every_label.setText("Relecture de rattrapage toutes les")
            self.every.setSpecialValueText("")
            self.every.setRange(1, 1440)
            self.every.setValue(15)
        else:
            self.every_label.setText("Répéter la collecte toutes les")
            self.every.setRange(0, 1440)
            self.every.setSpecialValueText("une seule fois")
            self.every.setValue(0)

    def options(self) -> JobOptions:
        return JobOptions(
            mode="listen" if self.listen_radio.isChecked() else "collect",
            initial_limit=self.limit_spin.value() if self.limit_radio.isChecked() else None,
            every_min=self.every.value(),
            members=self.members.isChecked(),
            comments=self.comments.isChecked(),
        )

    def set_source_count(self, n: int) -> None:
        self.sources_label.setText(f"{n} source(s) sélectionnée(s)." if n else
                                   "Aucune source sélectionnée : cochez-en dans l'onglet Sources.")

    def set_running(self, running: bool, text: str = "") -> None:
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        for w in (self.listen_radio, self.collect_radio, self.all_radio, self.limit_radio,
                  self.every, self.members, self.comments):
            w.setEnabled(not running)
        self.limit_spin.setEnabled(not running and self.limit_radio.isChecked())
        self.state.setText(text or ("En cours…" if running else "En attente."))

    def set_counts(self, c: dict) -> None:
        self.counts.setText(f"En direct : {c.get('new', 0)} reçus · {c.get('edited', 0)} modifiés · "
                            f"{c.get('deleted', 0)} supprimés")

    def append_log(self, line: str) -> None:
        self.log.appendPlainText(line)


# ===================================================================== données
class ResultsPage(QWidget):
    export_requested = Signal(int)
    verify_requested = Signal()
    folder_requested = Signal()

    COLS = ["Date (UTC)", "N°", "Expéditeur", "Id exp.", "Texte", "Réponse à", "Supprimé", "Média"]

    def __init__(self) -> None:
        super().__init__()
        self.conn = None
        self.case: Optional[Path] = None
        root = QVBoxLayout(self)
        self.case_label = QLabel("Aucun dossier ouvert.")
        self.summary = QLabel("")
        self.summary.setObjectName("hint")
        top = QHBoxLayout()
        top.addWidget(self.case_label, 1)
        open_btn = QPushButton("Ouvrir un autre dossier…")
        open_btn.clicked.connect(self._pick)
        top.addWidget(open_btn)
        root.addLayout(top)
        root.addWidget(self.summary)

        row = QHBoxLayout()
        self.source = QComboBox()
        self.source.setMinimumWidth(220)
        self.text = QLineEdit()
        self.text.setPlaceholderText("Texte contenu dans le message")
        self.user = QLineEdit()
        self.user.setPlaceholderText("Pseudo, nom ou identifiant de l'expéditeur")
        self.deleted = QCheckBox("Supprimés seulement")
        go = _primary("Rechercher")
        for w in (self.text, self.user):
            w.returnPressed.connect(self.refresh)
        go.clicked.connect(self.refresh)
        self.source.currentIndexChanged.connect(lambda _i: self.refresh())
        row.addWidget(self.source)
        row.addWidget(self.text, 1)
        row.addWidget(self.user, 1)
        row.addWidget(self.deleted)
        row.addWidget(go)
        root.addLayout(row)

        split = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = self.table.horizontalHeader()
        for i in range(len(self.COLS)):
            h.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._show_thread)
        self.detail = QTextBrowser()
        self.detail.setOpenLinks(False)
        self.detail.setOpenExternalLinks(False)
        self.detail.setHtml(browse.render_thread_html(None))
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        root.addWidget(split, 1)

        row = QHBoxLayout()
        self.count = QLabel("")
        exp = QPushButton("Exporter cette source (avec empreintes)")
        ver = QPushButton("Vérifier un export…")
        fol = QPushButton("Ouvrir le dossier d'enquête")
        exp.clicked.connect(self._export)
        ver.clicked.connect(self.verify_requested)
        fol.clicked.connect(self.folder_requested)
        row.addWidget(self.count, 1)
        for b in (exp, ver, fol):
            row.addWidget(b)
        root.addLayout(row)
        self._rows: list = []

    # -- ouverture
    def _pick(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Ouvrir un dossier d'enquête", str(self.case or Path.home()))
        if d:
            self.open_case(Path(d))

    def open_case(self, case: Path) -> bool:
        try:
            conn = browse.open_ro(case)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Dossier d'enquête", f"Impossible d'ouvrir ce dossier :\n{e}")
            return False
        if self.conn is not None:
            self.conn.close()
        self.conn, self.case = conn, Path(case)
        self.case_label.setText(f"Dossier : {self.case}")
        s = browse.summary(conn)
        self.summary.setText(f"{s['messages']} messages · {s['utilisateurs']} comptes · {s['supprimes']} suppressions "
                             f"constatées · {s['sources']} source(s)")
        self.source.blockSignals(True)
        current = self.source.currentData()
        self.source.clear()
        for src in browse.list_sources(conn):
            label = f"{src['title']} ({src['n']})" if src["kind"] != "groupe de discussion" else \
                f"{src['title']} — commentaires ({src['n']})"
            self.source.addItem(label, src["peer_id"])
        idx = self.source.findData(current)
        self.source.setCurrentIndex(idx if idx >= 0 else 0)
        self.source.blockSignals(False)
        self.refresh()
        return True

    def current_channel(self) -> Optional[int]:
        return self.source.currentData()

    # -- recherche
    def refresh(self) -> None:
        self.table.setRowCount(0)
        self.detail.setHtml(browse.render_thread_html(None))
        ch = self.current_channel()
        if self.conn is None or ch is None:
            self.count.setText("")
            return
        try:
            rows = browse.search_messages(self.conn, ch, self.text.text(), self.user.text(), self.deleted.isChecked())
        except Exception as e:  # noqa: BLE001
            self.count.setText(f"Recherche impossible : {e}")
            return
        self._rows = rows
        self.table.setRowCount(len(rows))
        for r, m in enumerate(rows):
            who = ("@" + m["username"]) if m["username"] else (m["name"] or "")
            text = (m["text"] or "").replace("\n", " ")
            cells = [
                browse.short_date(m["date_utc"]), str(m["msg_id"]), who,
                "" if m["sender_id"] is None else str(m["sender_id"]),
                text[:300], "" if not m["reply_to_msg_id"] else str(m["reply_to_msg_id"]),
                "oui" if m["deleted_seen_utc"] else "", m["media_name"] or "",
            ]
            for c, v in enumerate(cells):
                item = QTableWidgetItem(v)
                if c == 4:
                    item.setToolTip(m["text"] or "")
                self.table.setItem(r, c, item)
        more = " (affichage limité aux 2000 plus récents : affinez la recherche)" if len(rows) >= 2000 else ""
        self.count.setText(f"{len(rows)} message(s){more}")

    def _show_thread(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        ch = self.current_channel()
        if not rows or self.conn is None or ch is None:
            return
        m = self._rows[rows[0].row()]
        self.detail.setHtml(browse.render_thread_html(browse.get_thread(self.conn, ch, m["msg_id"])))

    def _export(self) -> None:
        ch = self.current_channel()
        if ch is None:
            QMessageBox.information(self, "Export", "Aucune source à exporter.")
            return
        self.export_requested.emit(int(ch))

    def close_db(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None
