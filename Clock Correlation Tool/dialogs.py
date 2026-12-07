import json
import traceback
from pathlib import Path
from datetime import datetime, time, timezone, timedelta
from PyQt6.QtGui import QColor, QBrush
from PyQt6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QListWidget,
    QLabel,
    QFileDialog,
    QTextEdit,
    QMessageBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLineEdit,
    QWidget,
    QAbstractItemView,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QDateEdit,
    QRadioButton,
    QButtonGroup
)
from PyQt6.QtCore import Qt, QDate
from workers import SFTPWorker
from reports import update_maude_refdata
from svn import commit_refdata
from misc import SFTP_CONFIG_PATH, SVN_CONFIG_PATH


class SFTPConfigDialog(QDialog):
    """Dialog to configure and save SFTP credentials."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SFTP Configuration")
        self.resize(400, 250)
        self.config_path = SFTP_CONFIG_PATH

        layout = QFormLayout(self)

        self.txt_host_path = QLineEdit(str(self.config_path))
        self.txt_host_path.setReadOnly(True)
        self.txt_host = QLineEdit()
        self.txt_port = QLineEdit("22")
        self.txt_user = QLineEdit()
        self.txt_pass = QLineEdit()
        self.txt_pass.setEchoMode(QLineEdit.EchoMode.Password)

        self.txt_erp_dir = QLineEdit()
        self.txt_bin_dir = QLineEdit()

        self.load_config()

        layout.addRow("Config File Location:", self.txt_host_path)
        layout.addRow("Host/IP:", self.txt_host)
        layout.addRow("Port:", self.txt_port)
        layout.addRow("Username:", self.txt_user)
        layout.addRow("Password/Key Passphrase:", self.txt_pass)
        layout.addRow("Remote ERP Folder:", self.txt_erp_dir)
        layout.addRow("Remote Binary DB Folder:", self.txt_bin_dir)

        btn_layout = QHBoxLayout()
        self.btn_save = QPushButton("Save Settings")
        self.btn_save.setStyleSheet("background-color: #2980b9; color: white; font-weight: bold;")
        self.btn_save.clicked.connect(self.save_config)
        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_save)

        layout.addRow(btn_layout)

    def load_config(self):
        if self.config_path.exists():
            with open(self.config_path, 'r') as f:
                cfg = json.load(f)
                self.txt_host.setText(cfg.get('host', ''))
                self.txt_port.setText(str(cfg.get('port', '22')))
                self.txt_user.setText(cfg.get('user', ''))
                self.txt_pass.setText(cfg.get('password', ''))
                self.txt_erp_dir.setText(cfg.get('remote_erp_dir', ''))
                self.txt_bin_dir.setText(cfg.get('remote_bin_dir', ''))

    def save_config(self):
        cfg = {
            'host': self.txt_host.text(),
            'port': int(self.txt_port.text() or 22),
            'user': self.txt_user.text(),
            'password': self.txt_pass.text(),
            'remote_erp_dir': self.txt_erp_dir.text(),
            'remote_bin_dir': self.txt_bin_dir.text()
        }
        with open(self.config_path, 'w') as f:
            json.dump(cfg, f, indent=4)
        self.accept()


class SvnConfigDialog(QDialog):
    """Dialog to configure and save SVN credentials."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SVN Configuration")
        self.resize(400, 150)
        self.config_path = SVN_CONFIG_PATH

        layout = QFormLayout(self)

        self.txt_config_path = QLineEdit(str(self.config_path))
        self.txt_config_path.setReadOnly(True)
        self.txt_user = QLineEdit()
        self.txt_pass = QLineEdit()
        self.txt_pass.setEchoMode(QLineEdit.EchoMode.Password)

        self.load_config()

        layout.addRow("Config File Location:", self.txt_config_path)
        layout.addRow("SVN Username:", self.txt_user)
        layout.addRow("SVN Password:", self.txt_pass)

        btn_layout = QHBoxLayout()
        self.btn_save = QPushButton("Save Settings")
        self.btn_save.setStyleSheet("background-color: #2980b9; color: white; font-weight: bold;")
        self.btn_save.clicked.connect(self.save_config)
        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_save)

        layout.addRow(btn_layout)

    def load_config(self):
        if self.config_path.exists():
            with open(self.config_path, 'r') as f:
                try:
                    cfg = json.load(f)
                    self.txt_user.setText(cfg.get('username', ''))
                    self.txt_pass.setText(cfg.get('password', ''))
                except json.JSONDecodeError:
                    pass

    def save_config(self):
        cfg = {
            'username': self.txt_user.text().strip(),
            'password': self.txt_pass.text().strip()
        }

        # Ensure the directory exists before saving
        self.config_path.parent.mkdir(parents=True, exist_ok=True)

        with open(self.config_path, 'w') as f:
            json.dump(cfg, f, indent=4)

        self.accept()


class JsonViewerDialog(QDialog):
    """Read-only popup for viewing JSON configuration files with dark mode support."""
    def __init__(self, filepath, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Viewing: {filepath.name}")
        self.resize(500, 600)
        layout = QVBoxLayout(self)
        text_edit = QTextEdit()
        text_edit.setReadOnly(True)
        text_edit.setStyleSheet("font-family: Consolas, monospace; background-color: #1e1e1e; color: #d4d4d4;")
        try:
            with open(filepath, 'r') as f:
                text_edit.setText(f.read())
        except Exception as e:
            text_edit.setText(f"[ERROR] Could not read {filepath.name} {e}\n{traceback.format_exc()}")
        layout.addWidget(text_edit)


class DoyDateEdit(QDateEdit):
    """Custom QDateEdit that appends (YYYY:DOY) to the standard date display."""
    def __init__(self, parent=None):
        super().__init__(parent)
        # Set base format so the calendar dropdown and internal parsing behave normally
        self.setDisplayFormat("MM/dd/yyyy")

    def textFromDateTime(self, dt) -> str:
        """Overrides the display text to inject the Day of Year formatting."""
        if dt.isValid():
            date = dt.date()
            doy = date.dayOfYear()
            base = date.toString("MM/dd/yyyy")
            year = date.toString("yyyy")
            # Formats DOY with a 3-digit zero-pad (e.g., 10/26/2026 (2026:299))
            return f"{base} ({year}:{doy:03d})"
        return super().textFromDateTime(dt)

    def dateTimeFromText(self, text: str):
        """Strips the injected DOY text so Qt can parse user manual typing normally."""
        clean_text = text.split(" (")[0]
        return super().dateTimeFromText(clean_text)


class MaudeDialog(QDialog):
    """Dialog for MAUDE database query using full-day date ranges."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MAUDE Data Import")
        self.resize(400, 200)

        layout = QVBoxLayout(self)
        lbl = QLabel("Select the UTC date range for MAUDE telemetry extraction.\n(Time automatically spans 00:00:00.000 to 23:59:59.999)")
        layout.addWidget(lbl)

        form_layout = QFormLayout()

        # Get current UTC date and determine the day of the week (Monday = 0, Sunday = 6)
        now_date = datetime.now(timezone.utc).date()
        current_weekday = now_date.weekday()

        # Calculate Last Week's Monday
        last_monday = now_date + timedelta(days=(-current_weekday - 7))

        # Calculate This Week's Tuesday
        this_tuesday = now_date + timedelta(days=(1 - current_weekday))

        # Inject the custom DoyDateEdit widgets
        self.start_dt = DoyDateEdit(self)
        self.start_dt.setDate(QDate(last_monday.year, last_monday.month, last_monday.day))
        self.start_dt.setCalendarPopup(True)

        self.end_dt = DoyDateEdit(self)
        self.end_dt.setDate(QDate(this_tuesday.year, this_tuesday.month, this_tuesday.day))
        self.end_dt.setCalendarPopup(True)

        form_layout.addRow("Start Date (UTC):", self.start_dt)
        form_layout.addRow("End Date (UTC):", self.end_dt)
        layout.addLayout(form_layout)

        # Action Buttons
        btn_layout = QHBoxLayout()
        self.btn_fetch = QPushButton("Queue MAUDE Query")
        self.btn_fetch.setStyleSheet("background-color: #2c3e50; color: white; font-weight: bold;")
        self.btn_fetch.clicked.connect(self.accept)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)

        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_cancel)
        btn_layout.addWidget(self.btn_fetch)
        layout.addLayout(btn_layout)

    def get_date_range(self):
        """Returns explicitly boundary-locked Python datetime objects in UTC."""
        # Extracts pure Python datetime.date objects, ignoring the DOY UI text completely
        start_date = self.start_dt.date().toPyDate()
        end_date = self.end_dt.date().toPyDate()

        # Lock Start to 00:00:00.000 UTC
        start_datetime = datetime.combine(start_date, time.min).replace(tzinfo=timezone.utc)

        # Lock End to 23:59:59.999 UTC (using 999000 microseconds)
        end_datetime = datetime.combine(end_date, time(23, 59, 59, 999000)).replace(tzinfo=timezone.utc)

        return start_datetime, end_datetime


class ErpSourceDialog(QDialog):
    """Small choice dialog to pick between local ERP file or SFTP fetch."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select Ephemeris Source")
        self.resize(360, 200)
        self.selection = None  # 'local' or 'sftp'
        self.erp_interpolate = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Choose how to acquire the Ephemeris (.ERP) file:</b>"))

        # Interpolation Method Dropdown
        interp_layout = QHBoxLayout()
        interp_label = QLabel("Interpolation Method:")
        self.combo_interp = QComboBox()
        self.combo_interp.addItems(["HPOP (RK45) (Default)", "Cubic Hermite Spline (Legacy)", "Cowell"])
        interp_layout.addWidget(interp_label)
        interp_layout.addWidget(self.combo_interp)

        self.btn_local = QPushButton("Select .ERP File")
        self.btn_local.setStyleSheet("background-color: #2980b9; color: white; font-weight: bold; padding: 8px;")
        self.btn_local.clicked.connect(lambda: self.set_selection('local'))

        self.btn_sftp = QPushButton("Pull Latest from Lucky (SFTP)")
        self.btn_sftp.setStyleSheet("background-color: #8e44ad; color: white; font-weight: bold; padding: 8px;")
        self.btn_sftp.clicked.connect(lambda: self.set_selection('sftp'))

        layout.addLayout(interp_layout)
        layout.addWidget(self.btn_local)
        layout.addWidget(self.btn_sftp)

    def set_selection(self, mode):
        self.selection = mode
        self.erp_interpolate = self.combo_interp.currentText()
        self.accept()


class DataSourceDialog(QDialog):
    """Small choice dialog to pick between local NRT files, MAUDE query, or Master STO file extraction."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select Telemetry Source")
        self.resize(360, 200)
        self.selection = None  # 'local', 'maude', or 'sto'

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Choose how to add telemetry data:</b>"))

        self.btn_local = QPushButton("Select .NRT File(s)")
        self.btn_local.setStyleSheet("background-color: #2980b9; color: white; font-weight: bold; padding: 8px;")
        self.btn_local.clicked.connect(lambda: self.set_selection('local'))

        self.btn_maude = QPushButton("MAUDE Database Query")
        self.btn_maude.setStyleSheet("background-color: #2c3e50; color: white; font-weight: bold; padding: 8px;")
        self.btn_maude.clicked.connect(lambda: self.set_selection('maude'))

        self.btn_sto = QPushButton("Extract from .STO File(s)")
        self.btn_sto.setStyleSheet("background-color: #16a085; color: white; font-weight: bold; padding: 8px;")
        self.btn_sto.clicked.connect(lambda: self.set_selection('sto'))

        layout.addWidget(self.btn_local)
        layout.addWidget(self.btn_maude)
        layout.addWidget(self.btn_sto)

    def set_selection(self, mode):
        self.selection = mode
        self.accept()


class StoSourceDialog(QDialog):
    """Dialog to select multiple .STO files via a single bulk file selection."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select Master Telemetry (.STO)")
        self.resize(500, 250)
        self.selected_files = []

        layout = QVBoxLayout(self)

        # Header and Selection Button Row
        top_layout = QHBoxLayout()
        self.lbl_info = QLabel("<b>Selected Telemetry Files:</b>")
        self.btn_browse = QPushButton("Browse File(s)...")
        self.btn_browse.setStyleSheet("background-color: #2980b9; color: white; font-weight: bold; padding: 5px 12px;")
        self.btn_browse.clicked.connect(self.browse_files)

        top_layout.addWidget(self.lbl_info)
        top_layout.addStretch()
        top_layout.addWidget(self.btn_browse)
        layout.addLayout(top_layout)

        # List Widget to display selected files
        self.file_list_widget = QListWidget()
        self.file_list_widget.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        layout.addWidget(self.file_list_widget)

        # Action Buttons
        btn_layout = QHBoxLayout()
        self.btn_confirm = QPushButton("Load STO Data")
        self.btn_confirm.setStyleSheet("background-color: #27ae60; color: white; font-weight: bold; padding: 6px;")
        self.btn_confirm.clicked.connect(self.on_confirm)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)

        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_cancel)
        btn_layout.addWidget(self.btn_confirm)
        layout.addLayout(btn_layout)

    def browse_files(self):
        default_dir = Path("//noodle/fot/engineering/ccdm/Clock_Timing/STOFiles")
        files, _ = QFileDialog.getOpenFileNames(self, "Select Master Telemetry File(s)", str(default_dir),
                                                "Telemetry Files (*.sto *.nrt *.csv *.txt);;All Files (*.*)")
        if files:
            self.selected_files = files
            self.file_list_widget.clear()
            for f in files:
                self.file_list_widget.addItem(f)

    def on_confirm(self):
        if not self.selected_files:
            QMessageBox.warning(self, "Input Required", "You must select at least one telemetry file.")
            return
        self.accept()


class StoContactSelectionDialog(QDialog):
    """Interactive table dialog enforcing a 15-contact limit based on exact STO intersection."""

    def __init__(self, supports, history_file, parent=None):
        """Initialize contact selection state, load contact history, and build the UI."""
        super().__init__(parent)
        self.setWindowTitle("Select Support Contacts")
        self.setSizeGripEnabled(True)
        self.resize(850, 750)

        self.supports = supports
        self.history_file = Path(history_file)

        self.history_items = []  # Raw historical records read from contact_history.json
        self.history_dict = {}  # Lookup dictionary of known contacts: key=(start, end)
        self.locked_windows = set()  # Set of keys (start, end) for forced historical selections
        self.selected_windows = []  # Final output payload
        self.is_rerun = False  # Determines if we lock 15 or 8

        self.load_history()
        self.init_ui()

    def load_history(self):
        """Read the JSON contact ledger if present and index entries by support key."""
        if not self.history_file.exists():
            return

        try:
            with open(self.history_file, "r") as f:
                data = json.load(f)
                if isinstance(data, list):
                    self.history_items = list(data)
                    for item in data:
                        key = (item["support_start"], item["support_end"])
                        self.history_dict[key] = item
        except Exception as e:
            print(f"[WARNING] Could not read contact history: {e}\n{traceback.format_exc()}")

    def init_ui(self):
        """Build the contact table, apply historical lock rules, fit columns, and wire actions."""
        layout = QVBoxLayout(self)

        self.table = QTableWidget(len(self.supports), 5)
        self.table.setHorizontalHeaderLabels([
            "Support Start",
            "Support End",
            "Duration (min)",
            "Extraction Window",
            "Status",
        ])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

        # 1. Intersect STO with History to find valid overlaps and new supports
        sto_hist_selected_keys = []
        new_valid_keys = []

        for sup in self.supports:
            key = (sup["start"].strftime("%Y:%j:%H:%M:%S"), sup["end"].strftime("%Y:%j:%H:%M:%S"))

            if key in self.history_dict:
                hist_item = self.history_dict[key]
                if hist_item.get("select_start") is not None and hist_item.get("select_end") is not None:
                    sto_hist_selected_keys.append(key)
            elif sup["is_valid"]:
                new_valid_keys.append(key)

        # 2. If no new valid supports exist, treat as a rerun (lock 15); otherwise lock 8.
        self.is_rerun = len(new_valid_keys) == 0
        lock_target = 15 if self.is_rerun else 8

        # 3. Sort chronologically and lock the targeted amount from the STO overlap
        sto_hist_selected_keys.sort()
        self.locked_windows = set(sto_hist_selected_keys[-lock_target:])

        # 4. Populate Table (historical statuses preserved, new supports selectable)
        for row, sup in enumerate(self.supports):
            item_start = QTableWidgetItem(sup["start"].strftime("(%b/%d/%Y) %Y:%j:%H:%M:%S"))
            item_end = QTableWidgetItem(sup["end"].strftime("(%b/%d/%Y) %Y:%j:%H:%M:%S"))
            item_dur = QTableWidgetItem(f"{sup['duration_min']:.1f}")

            key = (sup["start"].strftime("%Y:%j:%H:%M:%S"), sup["end"].strftime("%Y:%j:%H:%M:%S"))

            is_valid = bool(sup["is_valid"])
            is_locked = key in self.locked_windows
            is_historical = key in self.history_dict

            has_window = (
                is_valid
                and sup.get("window_start") is not None
                and sup.get("window_end") is not None
            )
            window_range_str = (
                f"{sup['window_start'].strftime('%H:%M')} - {sup['window_end'].strftime('%H:%M')}"
                if has_window
                else "Insufficient Duration"
            )

            if is_locked:
                status_str = "Historical (Locked)"
                window_str = window_range_str
            elif is_historical:
                status_str = "Historical (Ignored)"
                window_str = window_range_str
            elif is_valid:
                status_str = "New"
                window_str = window_range_str
            else:
                status_str = "Invalid"
                window_str = "Insufficient Duration"

            item_win = QTableWidgetItem(window_str)
            item_status = QTableWidgetItem(status_str)

            if is_locked:
                hist_bg = QBrush(QColor("#2c3e50"))
                hist_fg = QBrush(QColor("#ecf0f1"))
                for item in (item_start, item_end, item_dur, item_win, item_status):
                    item.setBackground(hist_bg)
                    item.setForeground(hist_fg)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            elif not is_valid or is_historical:
                gray_brush = QBrush(QColor("gray"))
                for item in (item_start, item_end, item_dur, item_win, item_status):
                    item.setForeground(gray_brush)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)

            self.table.setItem(row, 0, item_start)
            self.table.setItem(row, 1, item_end)
            self.table.setItem(row, 2, item_dur)
            self.table.setItem(row, 3, item_win)
            self.table.setItem(row, 4, item_status)

        self.fit_table_columns(padding=16, min_widths={3: 180})
        layout.addWidget(self.table)
        self.table.itemSelectionChanged.connect(self.check_selection_limit)

        self.btn_select = QPushButton("Extract Contacts")
        self.btn_select.setStyleSheet("background-color: #27ae60; color: white; font-weight: bold; padding: 8px;")
        self.btn_select.clicked.connect(self.on_select)
        layout.addWidget(self.btn_select)

        self.check_selection_limit()

    def fit_table_columns(self, padding: int = 16, min_widths: dict[int, int] | None = None):
        """Auto-fit column widths to cell contents with padding while keeping manual resizing."""
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.table.resizeColumnsToContents()

        min_widths = min_widths or {}
        for col in range(self.table.columnCount()):
            fitted_width = self.table.columnWidth(col) + padding
            floor_width = min_widths.get(col, 0)
            self.table.setColumnWidth(col, max(fitted_width, floor_width))

    def check_selection_limit(self):
        """Validate total selected contacts against the 15-contact cap and update the button."""
        selected_rows = {item.row() for item in self.table.selectedItems()}
        new_count = len(selected_rows)

        locked_count = len(self.locked_windows)
        allowed_new = 15 - locked_count

        if new_count > allowed_new:
            self.btn_select.setEnabled(False)
            self.btn_select.setText(f"Selection Limit Exceeded ({new_count}/{allowed_new} New Contacts)")
            self.btn_select.setStyleSheet("background-color: #e74c3c; color: white; font-weight: bold; padding: 8px;")
        else:
            self.btn_select.setEnabled(True)
            self.btn_select.setText(f"Extract Contacts ({new_count} New, {locked_count} Historical)")
            self.btn_select.setStyleSheet("background-color: #27ae60; color: white; font-weight: bold; padding: 8px;")

    def on_select(self):
        """Collect selected extraction windows, append new history entries, and accept."""
        user_selected_rows = {item.row() for item in self.table.selectedItems()}

        if not user_selected_rows and not self.locked_windows:
            QMessageBox.warning(self, "Selection Error", "No contacts are selected for extraction.")
            return

        self.selected_windows = []
        new_entries = []

        for row, sup in enumerate(self.supports):
            sup_start_doy = sup["start"].strftime("%Y:%j:%H:%M:%S")
            sup_end_doy = sup["end"].strftime("%Y:%j:%H:%M:%S")
            key = (sup_start_doy, sup_end_doy)

            is_selected = (key in self.locked_windows) or (row in user_selected_rows)

            if is_selected and sup["is_valid"]:
                win_start = sup["window_start"]
                win_end = sup["window_end"]
                self.selected_windows.append((win_start, win_end))

            # Only build a record for supports not already present in the read-in history
            if key not in self.history_dict:
                if is_selected and sup["is_valid"]:
                    sel_start_str = sup["window_start"].strftime("%Y:%j:%H:%M:%S")
                    sel_end_str = sup["window_end"].strftime("%Y:%j:%H:%M:%S")
                else:
                    sel_start_str = None
                    sel_end_str = None

                new_entries.append({
                    "support_start": sup_start_doy,
                    "support_end": sup_end_doy,
                    "select_start": sel_start_str,
                    "select_end": sel_end_str,
                })

        should_write = (not self.history_file.exists()) or bool(new_entries)
        if should_write:
            updated_history = list(self.history_items) + new_entries
            updated_history.sort(key=lambda x: x["support_start"])

            try:
                self.history_file.parent.mkdir(parents=True, exist_ok=True)
                with open(self.history_file, "w") as f:
                    json.dump(updated_history, f, indent=4)
            except Exception as e:
                QMessageBox.warning(
                    self,
                    "Save Error",
                    f"Could not save contact history:\n {e}\n{traceback.format_exc()}",
                )
                return

        self.accept()


class BinaryExportDialog(QDialog):
    """Dialog configuring binary exports either by appending to base files or creating new ones."""

    def __init__(self, parent=None):
        """Initialize export mode options, base file paths, and SFTP controls."""
        super().__init__(parent)
        self.setWindowTitle("Export Binary Databases")
        self.resize(520, 340)

        self.create_new = False
        self.base_dis = None
        self.base_dat = None

        layout = QVBoxLayout(self)

        # Export Mode Selection
        mode_group = QGroupBox("Export Mode")
        mode_layout = QVBoxLayout()
        self.radio_append = QRadioButton("Append to Existing Legacy Databases (.DIS / .DAT)")
        self.radio_new = QRadioButton("Generate New Binary Files (No Base File Required)")
        self.radio_append.setChecked(True)

        self.mode_group_btns = QButtonGroup(self)
        self.mode_group_btns.addButton(self.radio_append)
        self.mode_group_btns.addButton(self.radio_new)

        self.radio_append.toggled.connect(self._on_mode_changed)
        mode_layout.addWidget(self.radio_append)
        mode_layout.addWidget(self.radio_new)
        mode_group.setLayout(mode_layout)
        layout.addWidget(mode_group)

        # Base Files Group
        self.file_group = QGroupBox("Base Legacy Databases (To Append)")
        file_layout = QFormLayout()

        # DIS Row
        dis_widget = QWidget()
        dis_layout = QHBoxLayout(dis_widget)
        dis_layout.setContentsMargins(0, 0, 0, 0)
        self.btn_dis = QPushButton("Select Local .DIS")
        self.btn_dis.clicked.connect(self.select_dis)
        self.btn_sftp_dis = QPushButton("Pull Latest DIS File (SFTP)")
        self.btn_sftp_dis.clicked.connect(self.pull_sftp_dis)
        dis_layout.addWidget(self.btn_dis)
        dis_layout.addWidget(self.btn_sftp_dis)
        self.lbl_dis = QLabel("None")

        # DAT Row
        dat_widget = QWidget()
        dat_layout = QHBoxLayout(dat_widget)
        dat_layout.setContentsMargins(0, 0, 0, 0)
        self.btn_dat = QPushButton("Select Local .DAT")
        self.btn_dat.clicked.connect(self.select_dat)
        self.btn_sftp_dat = QPushButton("Pull Latest DAT File (SFTP)")
        self.btn_sftp_dat.clicked.connect(self.pull_sftp_dat)
        dat_layout.addWidget(self.btn_dat)
        dat_layout.addWidget(self.btn_sftp_dat)
        self.lbl_dat = QLabel("None")

        file_layout.addRow(dis_widget, self.lbl_dis)
        file_layout.addRow(dat_widget, self.lbl_dat)
        self.file_group.setLayout(file_layout)
        layout.addWidget(self.file_group)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color: #f39c12; font-style: italic;")
        layout.addWidget(self.lbl_status)

        btn_layout = QHBoxLayout()
        self.btn_export = QPushButton("Confirm")
        self.btn_export.setStyleSheet("background-color: #27ae60; color: white; font-weight: bold;")
        self.btn_export.clicked.connect(self.accept)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)

        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_cancel)
        btn_layout.addWidget(self.btn_export)
        layout.addLayout(btn_layout)

    def _on_mode_changed(self, checked: bool):
        """Toggle base file controls when switching between append and new-file modes."""
        is_append = self.radio_append.isChecked()
        self.create_new = not is_append
        self.file_group.setEnabled(is_append)

        if self.create_new:
            self.base_dis = None
            self.base_dat = None
            self.lbl_dis.setText("New file mode")
            self.lbl_dat.setText("New file mode")
            self.lbl_status.setText("Will generate new .DIS/.DAT files without base files.")
        else:
            self.lbl_dis.setText("None")
            self.lbl_dat.setText("None")
            self.lbl_status.setText("")

    def select_dis(self):
        """Prompt for a local base .DIS file."""
        f, _ = QFileDialog.getOpenFileName(self, "Select Base .DIS", "", "DIS Files (*.DIS *.dis)")
        if f:
            self.base_dis = f
            self.lbl_dis.setText(Path(f).name)

    def select_dat(self):
        """Prompt for a local base .DAT file."""
        f, _ = QFileDialog.getOpenFileName(self, "Select Base .DAT", "", "DAT Files (*.DAT *.dat)")
        if f:
            self.base_dat = f
            self.lbl_dat.setText(Path(f).name)

    def _get_sftp_config(self) -> dict | None:
        """Load SFTP configuration JSON or warn if missing."""
        if not SFTP_CONFIG_PATH.exists():
            QMessageBox.warning(self, "Error", "SFTP Config not found. Set it in Settings.")
            return None
        with open(SFTP_CONFIG_PATH, "r") as f:
            return json.load(f)

    def pull_sftp_dis(self):
        """Download the latest CLKHST .DIS file over SFTP."""
        cfg = self._get_sftp_config()
        if not cfg:
            return
        self.btn_sftp_dis.setEnabled(False)
        self.btn_sftp_dis.setText("Downloading...")
        self.lbl_status.setText("Connecting to SFTP for .DIS...")

        self.worker_dis = SFTPWorker(cfg.get("remote_bin_dir", ""), ".DIS", file_prefix="CLKHST_")
        self.worker_dis.finished.connect(self.on_sftp_dis_success)
        self.worker_dis.error.connect(self.on_sftp_dis_error)
        self.worker_dis.start()

    def on_sftp_dis_success(self, local_path: str):
        """Store downloaded .DIS path and reset button state."""
        self.base_dis = local_path
        self.lbl_dis.setText(f"(SFTP) {Path(local_path).name}")
        self.btn_sftp_dis.setText("Pull Latest DIS File (SFTP)")
        self.btn_sftp_dis.setEnabled(True)
        self.lbl_status.setText("Successfully pulled .DIS file.")

    def on_sftp_dis_error(self, err: str):
        """Report .DIS SFTP failure and re-enable button."""
        self.lbl_status.setText(f"Error: {err}")
        self.btn_sftp_dis.setText("Pull Latest DIS File (SFTP)")
        self.btn_sftp_dis.setEnabled(True)

    def pull_sftp_dat(self):
        """Download the latest CLKHST .DAT file over SFTP."""
        cfg = self._get_sftp_config()
        if not cfg:
            return
        self.btn_sftp_dat.setEnabled(False)
        self.btn_sftp_dat.setText("Downloading...")
        self.lbl_status.setText("Connecting to SFTP for .DAT...")

        self.worker_dat = SFTPWorker(cfg.get("remote_bin_dir", ""), ".DAT", file_prefix="CLKHST_")
        self.worker_dat.finished.connect(self.on_sftp_dat_success)
        self.worker_dat.error.connect(self.on_sftp_dat_error)
        self.worker_dat.start()

    def on_sftp_dat_success(self, local_path: str):
        """Store downloaded .DAT path and reset button state."""
        self.base_dat = local_path
        self.lbl_dat.setText(f"(SFTP) {Path(local_path).name}")
        self.btn_sftp_dat.setText("Pull Latest DAT File (SFTP)")
        self.btn_sftp_dat.setEnabled(True)
        self.lbl_status.setText("Successfully pulled .DAT file.")

    def on_sftp_dat_error(self, err: str):
        """Report .DAT SFTP failure and re-enable button."""
        self.lbl_status.setText(f"Error: {err}")
        self.btn_sftp_dat.setText("Pull Latest DAT File (SFTP)")
        self.btn_sftp_dat.setEnabled(True)


class EmailPreviewDialog(QDialog):
    """Dialog to preview and save a draft email with plot attachments."""
    def __init__(self, subject, body, attachment_path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Email Draft Preview")
        self.resize(800, 600)

        # Address Variables
        self.sender_email = "rhoover@ipa.cfa.harvard.edu"
        self.recipient_email = "chandra_clock@head.cfa.harvard.edu"

        layout = QVBoxLayout(self)
        form_layout = QFormLayout()

        self.txt_from = QLineEdit(self.sender_email)
        self.txt_to = QLineEdit(self.recipient_email)
        self.txt_subject = QLineEdit(subject)

        self.txt_attach = QLineEdit(str(attachment_path) if attachment_path else "None Found")
        self.txt_attach.setReadOnly(True)
        if not attachment_path:
            self.txt_attach.setStyleSheet("color: #e74c3c; font-style: italic;")

        form_layout.addRow("From:", self.txt_from)
        form_layout.addRow("To:", self.txt_to)
        form_layout.addRow("Subject:", self.txt_subject)
        form_layout.addRow("Attachment:", self.txt_attach)
        layout.addLayout(form_layout)

        self.txt_body = QTextEdit()
        self.txt_body.setStyleSheet("background-color: white; color: black;")
        self.txt_body.setHtml(body)
        layout.addWidget(QLabel("<b>Body:</b>"))
        layout.addWidget(self.txt_body)

        btn_layout = QHBoxLayout()
        self.btn_save = QPushButton("Save Draft (Send Later)")
        self.btn_save.setStyleSheet("background-color: #27ae60; color: white; font-weight: bold;")
        self.btn_save.clicked.connect(self.accept)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)

        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_cancel)
        btn_layout.addWidget(self.btn_save)
        layout.addLayout(btn_layout)

    def get_email_data(self):
        # Safely extract the attachment path, ignoring the fallback UI text
        attach_text = self.txt_attach.text()
        valid_attach = attach_text if attach_text != "None Found" else None

        return {
            'subject': self.txt_subject.text(),
            'from': self.txt_from.text(),
            'to': self.txt_to.text(),
            'html_body': self.txt_body.toHtml(),           # Captures the styled HTML
            'plain_body': self.txt_body.toPlainText(),     # Captures a clean fallback string
            'attachment': valid_attach
        }


class MaudeRefdataDialog(QDialog):
    def __init__(self, dest_dis_path=None, nrt_df=None, parent=None):
        super().__init__(parent)
        self.dest_dis_path = dest_dis_path
        self.nrt_df = nrt_df

        self.setWindowTitle("Update MAUDE Refdata & SVN Commit")
        self.resize(450, 300)
        self.setup_ui()
        self.check_auto_populate()

    def setup_ui(self):
        layout = QVBoxLayout(self)

        # Input for the CLKHST filename
        input_layout = QHBoxLayout()
        self.file_label = QLabel("Source CLKHST File:")
        self.file_input = QLineEdit()
        self.file_input.setPlaceholderText("e.g., CLKHST_nnnn.dis")
        input_layout.addWidget(self.file_label)
        input_layout.addWidget(self.file_input)
        layout.addLayout(input_layout)

        # Status log
        self.log_output = QTextEdit()
        self.log_output.setReadOnly(True)
        layout.addWidget(self.log_output)

        # Buttons
        button_layout = QHBoxLayout()
        self.btn_update = QPushButton("Update refdata.txt")
        self.btn_commit = QPushButton("SVN Commit")
        self.btn_cancel = QPushButton("Close")

        self.btn_update.clicked.connect(self.update_refdata)
        self.btn_commit.clicked.connect(self.svn_commit)
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_commit.setEnabled(False)

        button_layout.addWidget(self.btn_update)
        button_layout.addWidget(self.btn_commit)
        button_layout.addWidget(self.btn_cancel)
        layout.addLayout(button_layout)

    def check_auto_populate(self):
        """Evaluate the provided binary path and update the UI accordingly."""
        if self.dest_dis_path and Path(self.dest_dis_path).name:
            # Extract filename without the .dis extension
            filename = Path(self.dest_dis_path).stem 
            self.file_input.setText(filename)
            self.log_message(f"Auto-detected CLKHST filename: {filename}\n")
        else:
            self.log_message("No recent binary export detected.\n"
                             "Please manually enter the CLKHST filename for the SVN commit message.\n")

    def log_message(self, message):
        """Append messages to the status text area."""
        self.log_output.append(message)

    def update_refdata(self):
        try:
            self.make_commit = update_maude_refdata(self.nrt_df)

            if self.make_commit:
                self.btn_commit.setEnabled(True)
                self.log_message("refdata.txt updated successfully. Ready for SVN commit.")
            else:
                self.log_message("No new data to update in refdata.txt. SVN commit is disabled.")

        except Exception as e:
            self.log_message(f"Error updating refdata: {e}\n{traceback.format_exc()}")
            self.make_commit = False
            self.btn_commit.setEnabled(False)

    def svn_commit(self):
        clkhst_name = self.file_input.text().strip()

        if not clkhst_name:
            QMessageBox.warning(self, "Input Error", "Please enter the CLKHST filename.")
            return

        try:
            self.log_message(f"Updating MAUDE refdata from {clkhst_name}...")

            if self.make_commit:
                self.log_message("Committing refdata.txt to SVN...")
                commit_message = f"Added data from {clkhst_name}.dis"
                self.log_message(f"Commit message: {commit_message}")
                commit_refdata(commit_message)

                self.log_message("Success: File updated and committed to SVN.")
            else:
                self.log_message("No new data to commit. refdata.txt remains unchanged.")

        except Exception as e:
            self.log_message(f"Error during process: {e}\n{traceback.format_exc()}")
