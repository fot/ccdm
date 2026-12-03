import json
import mimetypes
import shutil
import sys
import traceback
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

import pandas as pd
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QIcon, QTextCursor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# Local Imports
from binary_convert import convert_dat_file, convert_dis_file
from data_parsing import parse_sto_contacts
from dialogs import (
    BinaryExportDialog,
    DataSourceDialog,
    EmailPreviewDialog,
    ErpSourceDialog,
    JsonViewerDialog,
    MaudeDialog,
    MaudeRefdataDialog,
    SFTPConfigDialog,
    StoContactSelectionDialog,
    StoSourceDialog,
    SvnConfigDialog,
)
from misc import SFTP_CONFIG_PATH, get_incremented_clkhst_name
from reports import (
    draft_correlation_email,
    generate_correlation_report,
    generate_trending_report,
    get_correlation_report_title,
    update_html_table,
)
from workers import (
    BatchOutputsWorker,
    ConsoleStream,
    ExportCSVWorker,
    MaudeQueryWorker,
    PipelineWorker,
    ResidualPlotWorker,
    SFTPWorker,
    StoParserWorker,
    TrendingPlotWorker,
)

CLOCK_TIMING_ROOT = Path("//noodle/fot/engineering/ccdm/Clock_Timing")
DEV_DIR = Path("//noodle/fot/users/rhoover/Clock Tool Development Files")
# PROD_DIR = Path("//noodle/FOT/engineering/ccdm/Clock_Timing/Clock Rate Trending_files")


class ClockDriftApp(QMainWindow):
    """Main application window for clock correlation analysis, reporting, and exports."""

    def __init__(self):
        """Initialize application state, console redirection, menus, and UI."""
        super().__init__()
        self.setWindowTitle("Clock Correlation Tool")
        self.setWindowIcon(QIcon(str(Path(__file__).parent / "app_icon.ico")))
        self.resize(1200, 800)

        self.erp_file = None
        self.nrt_files = []
        self.sto_file = None
        self.current_sto_filepaths = []
        self.maude_range = None
        self.telemetry_df = None
        self.nrt_df = None
        self.erp_interpolate = None
        self.base_dis = None
        self.base_dat = None
        self.dest_dis = None
        self.dest_dat = None

        self.base_out_dir = CLOCK_TIMING_ROOT / "Clock Correlation Output"
        self.out_dir = ""
        self.output_buttons = []
        self.output_actions = []
        self.legacy_mode = False
        self._trending_plot_running = False

        self.console_stream = ConsoleStream()
        self.console_stream.text_written.connect(self.append_to_console)
        sys.stdout = self.console_stream

        self.init_menu()
        self.init_ui()

    def _sync_trending_plot_action(self):
        """Keep trending plot action enabled except while actively running."""
        if hasattr(self, "action_trending_plot"):
            self.action_trending_plot.setEnabled(not self._trending_plot_running)

    def init_menu(self):
        """Build File, Run, Settings, and View menu bars."""
        menubar = self.menuBar()
        file_menu = menubar.addMenu("File")

        action_select_nrt = QAction("Add Telemetry", self)
        action_select_nrt.triggered.connect(self.open_nrt_dialog)
        file_menu.addAction(action_select_nrt)

        action_select_erp = QAction("Select Ephemeris File (.ERP)", self)
        action_select_erp.triggered.connect(self.open_erp_dialog)
        file_menu.addAction(action_select_erp)

        file_menu.addSeparator()
        action_exit = QAction("Exit", self)
        action_exit.triggered.connect(self.close)
        file_menu.addAction(action_exit)

        runbar = menubar.addMenu("Run")

        self.action_binaries = QAction("Export Binary Files (.dis/.dat)", self)
        self.action_binaries.triggered.connect(self.export_binaries)

        self.action_trend = QAction("Trending Report (.xlsx)", self)
        self.action_trend.triggered.connect(self.generate_trending)

        self.action_corr = QAction("Correlation Report (.txt)", self)
        self.action_corr.triggered.connect(self.generate_correlation)

        self.action_residual_plot = QAction("Residual Plot (.png/.html)", self)
        self.action_residual_plot.triggered.connect(self.generate_residual_plot)

        self.action_html_table = QAction("HTML Table", self)
        self.action_html_table.triggered.connect(self.update_html_record_table)

        self.action_maude_update = QAction("Update MAUDE Refdata", self)
        self.action_maude_update.triggered.connect(self.maude_ref_update)

        self.action_csv = QAction("Data Export (.csv)", self)
        self.action_csv.triggered.connect(self.export_csv)

        self.action_trending_plot = QAction("Generate Trending Plots", self)
        self.action_trending_plot.triggered.connect(self.generate_trending_plots)

        self.output_actions = [
            self.action_binaries,
            self.action_trend,
            self.action_corr,
            self.action_residual_plot,
            self.action_html_table,
            self.action_maude_update,
            self.action_csv,
        ]

        for act in self.output_actions:
            act.setEnabled(False)
            runbar.addAction(act)

        runbar.addAction(self.action_trending_plot)
        self._sync_trending_plot_action()

        settings_menu = menubar.addMenu("Settings")
        action_sftp_settings = QAction("SFTP Configuration", self)
        action_sftp_settings.triggered.connect(self.open_sftp_settings)
        action_svn_settings = QAction("SVN Configuration", self)
        action_svn_settings.triggered.connect(self.open_svn_settings)
        settings_menu.addAction(action_sftp_settings)
        settings_menu.addAction(action_svn_settings)

        view_menu = menubar.addMenu("View")
        for f in ["constants.json", "calibration_data.json", "dsn_data.json"]:
            act = QAction(f, self)
            act.triggered.connect(lambda checked, name=f: self.view_calibration_file(name))
            view_menu.addAction(act)

    def init_ui(self):
        """Construct the main window layout, inputs, run controls, and console."""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(8, 8, 8, 8)
        main_layout.setSpacing(6)

        input_group_layout = QVBoxLayout()
        input_group_layout.setContentsMargins(0, 0, 0, 0)
        input_group_layout.setSpacing(8)
        input_group_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        erp_layout = QHBoxLayout()
        erp_layout.setContentsMargins(0, 0, 0, 0)

        self.lbl_erp_path = QLabel("No ERP file selected.")
        self.lbl_erp_path.setStyleSheet("color: gray; font-style: italic;")

        erp_layout.addWidget(QLabel("<b>Active Ephemeris:</b>"))
        erp_layout.addWidget(self.lbl_erp_path)
        erp_layout.addStretch()
        input_group_layout.addLayout(erp_layout)

        nrt_layout = QVBoxLayout()
        nrt_layout.setContentsMargins(0, 0, 0, 0)
        nrt_layout.setSpacing(2)

        nrt_layout.addWidget(QLabel("<b>Active Telemetry Queue:</b>"))

        self.list_nrt_files = QListWidget()
        self.list_nrt_files.setMinimumHeight(160)
        self.list_nrt_files.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_nrt_files.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_nrt_files.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.list_nrt_files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.list_nrt_files.setWordWrap(True)

        nrt_layout.addWidget(self.list_nrt_files)
        input_group_layout.addLayout(nrt_layout)

        main_layout.addLayout(input_group_layout)

        run_layout = QHBoxLayout()
        run_layout.setContentsMargins(0, 0, 0, 0)

        self.chk_legacy = QCheckBox("Legacy Mode")
        self.chk_legacy.stateChanged.connect(self.toggle_legacy_mode)
        run_layout.addWidget(self.chk_legacy, stretch=1)

        self.btn_run = QPushButton("Execute Clock Correlation")
        self.btn_run.setMinimumHeight(40)
        self.btn_run.setEnabled(False)
        self.btn_run.setStyleSheet(
            "font-weight: bold; font-size: 14px; background-color: #8e44ad; color: white;"
        )
        self.btn_run.clicked.connect(self.run_calculation)
        run_layout.addWidget(self.btn_run, stretch=3)

        main_layout.addLayout(run_layout)

        self.output_group = QGroupBox("Output Generation & Post-Processing")
        output_main_layout = QVBoxLayout()

        out_dir_layout = QHBoxLayout()
        self.txt_out_dir = QLineEdit()
        self.txt_out_dir.setPlaceholderText("Output directory required before generation.")
        self.txt_out_dir.setReadOnly(True)
        self.btn_out_dir = QPushButton("Browse")
        self.btn_out_dir.clicked.connect(self.select_output_directory)

        out_dir_layout.addWidget(QLabel("Output Directory:"))
        out_dir_layout.addWidget(self.txt_out_dir)
        out_dir_layout.addWidget(self.btn_out_dir)
        output_main_layout.addLayout(out_dir_layout)

        output_row2 = QHBoxLayout()
        self.btn_run_all = QPushButton("Run All Reports (Exclude CSV)")
        self.btn_run_all.setMinimumHeight(30)
        self.btn_run_all.setStyleSheet(
            "background-color: #27ae60; color: white; font-weight: bold;"
        )
        self.btn_run_all.clicked.connect(self.run_all_outputs)

        self.btn_email = QPushButton("Draft Report Email")
        self.btn_email.setMinimumHeight(30)
        self.btn_email.setStyleSheet(
            "background-color: #3498db; color: white; font-weight: bold;"
        )
        self.btn_email.clicked.connect(self.draft_email)

        output_row2.addWidget(self.btn_run_all)
        output_row2.addWidget(self.btn_email)

        output_main_layout.addLayout(output_row2)
        self.output_group.setLayout(output_main_layout)

        self.output_buttons = [self.btn_run_all, self.btn_out_dir, self.btn_email]

        for btn in self.output_buttons:
            btn.setEnabled(False)

        main_layout.addWidget(self.output_group)

        main_layout.addWidget(QLabel("<b>Console Output:</b>"))
        self.txt_output = QTextEdit()
        self.txt_output.setReadOnly(True)
        self.txt_output.setStyleSheet(
            "font-family: Consolas, monospace; background-color: #1e1e1e; color: #d4d4d4;"
        )

        main_layout.addWidget(self.txt_output, stretch=1)

    def check_ready_state(self):
        """Enable correlation execution when both ephemeris and telemetry sources are present."""
        has_erp = self.erp_file is not None
        has_data = (
            len(self.nrt_files) > 0
            or self.maude_range is not None
            or self.telemetry_df is not None
        )
        self.btn_run.setEnabled(bool(has_erp and has_data))

    def check_output_ready_state(self):
        """Update enabled state for correlation-dependent output buttons and actions."""
        has_results = self.nrt_df is not None
        has_out_dir = bool(self.out_dir)

        if has_results and not has_out_dir:
            self.btn_out_dir.setEnabled(True)
            for btn in (self.btn_run_all, self.btn_email):
                btn.setEnabled(False)
            for act in self.output_actions:
                act.setEnabled(False)
        elif has_results and has_out_dir:
            for btn in self.output_buttons:
                btn.setEnabled(True)
            for act in self.output_actions:
                act.setEnabled(True)
        else:
            for btn in self.output_buttons:
                btn.setEnabled(False)
            for act in self.output_actions:
                act.setEnabled(False)

        self._sync_trending_plot_action()

    def toggle_legacy_mode(self):
        """Sync legacy mode flag with checkbox state."""
        self.legacy_mode = self.chk_legacy.isChecked()

    def open_sftp_settings(self):
        """Open the SFTP configuration dialog."""
        SFTPConfigDialog(self).exec()

    def open_svn_settings(self):
        """Open the SVN configuration dialog."""
        SvnConfigDialog(self).exec()

    def select_output_directory(self):
        """Prompt for a base output directory and initialize the run subdirectory."""
        dir_path = QFileDialog.getExistingDirectory(self, "Select Output Directory")
        if dir_path:
            self.base_out_dir = dir_path
            self.setup_run_output_directory()

    def setup_run_output_directory(self):
        """Build the nested /YYYY/rclkout_YY_DDD_DDD directory for outputs."""
        if not self.base_out_dir:
            return

        now = datetime.now(timezone.utc)
        yy_str = now.strftime("%y")
        yyyy_str = now.strftime("%Y")
        jday_str = now.strftime("%j")
        start_str = jday_str
        end_str = jday_str

        if self.nrt_df is not None:
            try:
                time_col = next(
                    (c for c in ["time", "UTC", "DateTime", "date", "timestamp"] if c in self.nrt_df.columns),
                    None,
                )
                if time_col:
                    t_min = pd.to_datetime(self.nrt_df[time_col]).min()
                    t_max = pd.to_datetime(self.nrt_df[time_col]).max()
                elif isinstance(self.nrt_df.index, pd.DatetimeIndex):
                    t_min = self.nrt_df.index.min()
                    t_max = self.nrt_df.index.max()
                else:
                    t_min = pd.to_datetime(self.nrt_df.iloc[:, 0]).min()
                    t_max = pd.to_datetime(self.nrt_df.iloc[:, 0]).max()

                yyyy_str = t_min.strftime("%Y")
                yy_str = t_min.strftime("%y")
                start_str = t_min.strftime("%j")
                end_str = t_max.strftime("%j")
            except Exception:
                pass

        sub_dir_name = f"rclkout_{yy_str}_{start_str}_{end_str}"
        sub_path = Path(self.base_out_dir) / yyyy_str / sub_dir_name
        sub_path.mkdir(parents=True, exist_ok=True)

        self.out_dir = str(sub_path)
        self.txt_out_dir.setText(self.out_dir)
        print(f"[UI] Output Subdirectory created: {self.out_dir}")
        self.check_output_ready_state()

    def open_erp_dialog(self):
        """Prompt for ephemeris source and interpolation settings, then load the ERP file."""
        dialog = ErpSourceDialog(self)
        if dialog.exec():
            self.erp_interpolate = dialog.erp_interpolate
            print(f"[UI] Selected Ephemeris Interpolation Method: {self.erp_interpolate}")

            if dialog.selection == "local":
                self.select_erp_file_local()
            elif dialog.selection == "sftp":
                self.pull_erp_sftp()

    def select_erp_file_local(self):
        """Select a local .erp ephemeris file."""
        default_dir = CLOCK_TIMING_ROOT / "ERPFiles"
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Ephemeris File",
            str(default_dir),
            "ERP Files (*.erp);;All Files (*.*)",
        )
        if file_path:
            self.erp_file = file_path
            self.lbl_erp_path.setText(Path(self.erp_file).name)
            self.lbl_erp_path.setStyleSheet("color: white; font-weight: bold;")
            print(f"[UI] Loaded Local Ephemeris: {self.erp_file}")
            self.check_ready_state()

    def pull_erp_sftp(self):
        """Download the latest .erp ephemeris file over SFTP."""
        if not SFTP_CONFIG_PATH.exists():
            QMessageBox.warning(self, "Error", "SFTP Config not found. Please configure in Settings.")
            return

        with open(SFTP_CONFIG_PATH, "r") as f:
            cfg = json.load(f)

        self.lbl_erp_path.setText("Downloading from Lucky.")
        self.lbl_erp_path.setStyleSheet("color: #f39c12; font-weight: bold; font-style: italic;")

        erp_dest = CLOCK_TIMING_ROOT / "ERPFiles"
        self.worker_erp = SFTPWorker(cfg.get("remote_erp_dir", ""), ".erp", dest_dir=erp_dest)

        self.worker_erp.log.connect(self.append_to_console)
        self.worker_erp.finished.connect(self.on_erp_sftp_success)
        self.worker_erp.error.connect(self.on_erp_sftp_error)
        self.worker_erp.start()

    def on_erp_sftp_success(self, local_path):
        """Update UI state when SFTP ephemeris download succeeds."""
        self.erp_file = local_path
        self.lbl_erp_path.setText(f"(SFTP) {Path(self.erp_file).name}")
        self.lbl_erp_path.setStyleSheet("color: #2ecc71; font-weight: bold;")
        print(f"[UI] SFTP Loaded Ephemeris: {self.erp_file}")
        self.check_ready_state()

    def on_erp_sftp_error(self, err):
        """Report SFTP ephemeris download failure."""
        self.lbl_erp_path.setText("SFTP Download Failed.")
        self.lbl_erp_path.setStyleSheet("color: #e74c3c; font-weight: bold; font-style: italic;")
        QMessageBox.critical(self, "SFTP Error", err)

    def open_nrt_dialog(self):
        """Route telemetry selection to local NRT files, MAUDE query, or STO parser."""
        dialog = DataSourceDialog(self)
        if dialog.exec():
            if dialog.selection == "local":
                if self.telemetry_df is not None or self.maude_range is not None:
                    self.clear_telemetry_queue()
                self.select_nrt_files()
            elif dialog.selection == "maude":
                self.clear_telemetry_queue()
                self.open_maude_dialog()
            elif dialog.selection == "sto":
                self.clear_telemetry_queue()
                self.open_sto_parser()

    def select_nrt_files(self):
        """Select one or more local .nrt telemetry files and append them to the queue."""
        default_dir = CLOCK_TIMING_ROOT / "NRTFiles"
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select NRT Telemetry Files",
            str(default_dir),
            "NRT Files (*.nrt);;All Files (*.*)",
        )
        if files:
            for f in files:
                if f not in self.nrt_files:
                    self.nrt_files.append(f)
                    self.list_nrt_files.addItem(f"Local File: {f}")
            print(f"[UI] Appended {len(files)} telemetry file(s) to the queue.")
            self.check_ready_state()

    def open_maude_dialog(self):
        """Prompt for a MAUDE date range and run the query in a background thread."""
        dialog = MaudeDialog(self)
        if dialog.exec():
            start_dt, end_dt = dialog.get_date_range()

            if start_dt >= end_dt:
                QMessageBox.warning(self, "Invalid Range", "Start date must be before or equal to End date.")
                return

            self.maude_range = (start_dt, end_dt)

            maude_str = (
                f"MAUDE Query: {start_dt.strftime('%m/%d/%Y (%Y:%j)')} "
                f"to {end_dt.strftime('%m/%d/%Y (%Y:%j)')}"
            )
            print(f"[UI] Initiating background MAUDE query: {maude_str}")

            self.maude_progress = QProgressDialog("Connecting to MAUDE...", "Cancel", 0, 0, self)
            self.maude_progress.setWindowTitle("Fetching Telemetry")
            self.maude_progress.setWindowModality(Qt.WindowModality.WindowModal)
            self.maude_progress.setAutoClose(False)
            self.maude_progress.setAutoReset(False)
            self.maude_progress.show()

            self.maude_worker = MaudeQueryWorker(start_dt, end_dt)
            self.maude_worker.status.connect(self.maude_progress.setLabelText)
            self.maude_worker.finished.connect(self.on_maude_finished)
            self.maude_worker.error.connect(self.on_maude_error)
            self.maude_progress.canceled.connect(self.maude_worker.cancel)
            self.maude_worker.start()

    def on_maude_error(self, err_msg):
        """Close MAUDE progress dialog and surface query errors."""
        self.maude_progress.close()
        print(f"[ERROR] {err_msg}")
        QMessageBox.critical(self, "MAUDE Error", err_msg)

    def _queue_contact_extracts(self, df: pd.DataFrame, source_label: str, include_sto_paths: bool = False):
        """Parse support contacts, let user select windows, and queue sliced telemetry."""
        supports = parse_sto_contacts(df, time_col="datetime")
        if not supports:
            QMessageBox.information(
                self,
                "No Contacts",
                "No physical supports >= 2.0 minutes were found.",
            )
            return

        data_year = df["datetime"].min().strftime("%Y")
        history_file = Path(self.base_out_dir) / data_year / "contact_history.json"
        dialog = StoContactSelectionDialog(supports, history_file, self)

        if not dialog.exec():
            return

        combined_mask = pd.Series(False, index=df.index)
        num_extracts = len(dialog.selected_windows)
        display_strs = [f"{source_label} Extracts ({num_extracts}):"]

        for w_start, w_end in dialog.selected_windows:
            combined_mask |= (df["datetime"] >= w_start) & (df["datetime"] < w_end)
            display_strs.append(f"{w_start.strftime('%Y:%j %H:%M')} to {w_end.strftime('%H:%M')}")

        self.telemetry_df = df.loc[combined_mask].copy()
        if "time_diff" in self.telemetry_df.columns:
            self.telemetry_df = self.telemetry_df.drop(columns=["time_diff", "support_id"])

        if include_sto_paths and hasattr(self, "current_sto_filepaths"):
            for fpath in self.current_sto_filepaths:
                if fpath not in self.nrt_files:
                    self.nrt_files.append(fpath)

        summary_str = "\n".join(display_strs)
        self.list_nrt_files.addItem(summary_str)
        print(f"[UI] {num_extracts} {source_label} support(s) queued for processing.")
        self.check_ready_state()

    def on_maude_finished(self, maude_df):
        """Handle completed MAUDE DataFrame and prompt for contact window selection."""
        self.maude_progress.close()
        if maude_df.empty:
            QMessageBox.information(self, "No Data", "No data returned from MAUDE.")
            return
        self._queue_contact_extracts(maude_df, "MAUDE", include_sto_paths=False)

    def open_sto_parser(self):
        """Select STO files and parse them in a background worker thread."""
        dialog = StoSourceDialog(self)
        if not dialog.exec() or not dialog.selected_files:
            return

        selected_files = dialog.selected_files
        self.current_sto_filepaths = selected_files
        file_names_str = ", ".join([Path(f).name for f in selected_files])
        print(f"[UI] Initiating background parse for {len(selected_files)} STO file(s): {file_names_str}")

        initial_msg = f"Loading file 1 of {len(selected_files)}: {Path(selected_files[0]).name}"
        self.progress_dialog = QProgressDialog(initial_msg, "Cancel", 0, 100, self)
        self.progress_dialog.setWindowTitle("Parsing Master File(s)")
        self.progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.progress_dialog.setAutoClose(False)
        self.progress_dialog.setAutoReset(False)
        self.progress_dialog.setMinimumDuration(0)
        self.progress_dialog.setValue(0)

        self.sto_worker = StoParserWorker(selected_files)
        self.sto_worker.progress.connect(self.progress_dialog.setValue)
        self.sto_worker.status.connect(self.progress_dialog.setLabelText)
        self.sto_worker.finished.connect(self.on_sto_parsed)
        self.sto_worker.error.connect(self.on_sto_error)
        self.progress_dialog.canceled.connect(self.sto_worker.cancel)
        self.sto_worker.start()

    def on_sto_error(self, err_msg):
        """Close STO progress dialog and report parsing errors."""
        self.progress_dialog.close()
        QMessageBox.critical(self, "Load Error", f"Failed to read file:\n{err_msg}")

    def on_sto_parsed(self, sto_df):
        """Handle completed STO DataFrame and prompt for contact window selection."""
        self.progress_dialog.close()
        if sto_df.empty:
            return
        self._queue_contact_extracts(sto_df, "STO", include_sto_paths=True)

    def view_calibration_file(self, filename):
        """Open a calibration JSON file in the JSON viewer dialog."""
        target_path = Path(__file__).parent.resolve() / filename
        if not target_path.exists():
            QMessageBox.warning(self, "File Not Found", f"Could not locate {filename}.")
            return
        JsonViewerDialog(target_path, self).exec()

    def append_to_console(self, text):
        """Append text to the console widget and scroll to the bottom."""
        cursor = self.txt_output.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self.txt_output.setTextCursor(cursor)
        self.txt_output.ensureCursorVisible()

    def run_calculation(self):
        """Reset previous outputs and start the clock correlation worker."""
        self.btn_run.setEnabled(False)

        self.nrt_df = None
        self.base_dis = None
        self.base_dat = None
        self.dest_dis = None
        self.dest_dat = None

        self.txt_output.clear()

        for btn in self.output_buttons:
            btn.setEnabled(False)
        for act in self.output_actions:
            act.setEnabled(False)
        self._sync_trending_plot_action()

        print("[UI] Initializing Clock Correlation.")
        if self.legacy_mode:
            print("[UI] Execution configured for Legacy Mode overrides.")

        self.worker = PipelineWorker(
            self.erp_file,
            self.nrt_files,
            self.erp_interpolate,
            self.legacy_mode,
            telemetry_df=self.telemetry_df,
        )
        self.worker.finished.connect(self.on_calculation_finished)
        self.worker.error.connect(self.on_calculation_error)
        self.worker.start()

    def on_calculation_finished(self, nrt_df):
        """Store correlation results, refresh output state, and prepare output directory."""
        self.nrt_df = nrt_df
        print("\n[UI] Clock Correlation completed successfully.")
        self.btn_run.setEnabled(True)

        self.check_output_ready_state()

        if self.base_out_dir:
            self.setup_run_output_directory()
        else:
            print("[UI] Waiting for Output Directory to be selected to enable generation buttons.")

    def on_calculation_error(self, err_msg):
        """Report correlation failure and re-enable the run button."""
        print(f"\n[ERROR] Clock Correlation halted due to exception:\n{err_msg}")
        self.btn_run.setEnabled(True)

    def export_binaries(self):
        """Prompt for binary export options and export or update .dis/.dat files."""
        print("[UI] Prompting for Binary DB options.")
        dialog = BinaryExportDialog(self)
        if not dialog.exec():
            return

        print("[UI] Initiating Binary Database Export.")
        out_path = Path(self.out_dir)
        filetitle = get_correlation_report_title(self.nrt_df)

        try:
            if dialog.create_new:
                self.base_dis = None
                self.base_dat = None

                self.dest_dis = out_path / f"{filetitle}.dis"
                convert_dis_file(self.nrt_df, inputdir=None, outputdir=str(self.dest_dis))
                print(f"[UI] New Binary DB .DIS created at {self.dest_dis}")

                self.dest_dat = out_path / f"{filetitle}.dat"
                convert_dat_file(self.nrt_df, inputdir=None, outputdir=str(self.dest_dat))
                print(f"[UI] New Binary DB .DAT created at {self.dest_dat}")
                return

            binary_targets = [
                (dialog.base_dis, "dest_dis", ".dis", convert_dis_file),
                (dialog.base_dat, "dest_dat", ".dat", convert_dat_file),
            ]

            for src_file, dest_attr, ext, converter_fn in binary_targets:
                if not src_file:
                    continue
                setattr(self, f"base_{ext[1:]}", src_file)
                dest_file = (out_path / get_incremented_clkhst_name(src_file)).with_suffix(ext)
                setattr(self, dest_attr, dest_file)

                shutil.copy(src_file, dest_file)
                converter_fn(self.nrt_df, inputdir=str(src_file), outputdir=str(dest_file))
                print(f"[UI] Binary DB {ext.upper()} successfully exported to {dest_file}")

                src_path = Path(src_file)
                if ".sftp_cache" in src_path.parts:
                    src_path.unlink(missing_ok=True)
                    print(f"[UI] Cleaned up temporary SFTP file: {src_path.name}")

        except Exception as e:
            print(f"[ERROR] Binary export failed: {e}\n{traceback.format_exc()}")

    def generate_trending_plots(self):
        """Prompt for plot options on the UI thread and run trending plot generation in a QThread."""
        if self._trending_plot_running:
            return

        self._trending_plot_running = True
        self._sync_trending_plot_action()

        try:
            should_generate = self._confirm_action(
                "Confirm Trending Plot Generation",
                "Generate trending plots for the current dataset?",
                confirm_label="Generate",
                cancel_label="Cancel",
            )
            if not should_generate:
                print("[UI] Trending plot generation canceled.")
                self._trending_plot_running = False
                self._sync_trending_plot_action()
                return

            open_in_browser = self._confirm_action(
                "Open in Browser",
                "Open the generated plot in a web browser?",
                confirm_label="Open",
                cancel_label="Skip",
            )

            biannual_range: tuple[str, str] | None = None
            want_biannual = self._confirm_action(
                "Biannual Plot",
                "Generate a biannual plot as well?",
                confirm_label="Generate",
                cancel_label="Skip",
            )
            if want_biannual:
                biannual_range = self._prompt_biannual_range()
                if biannual_range is None:
                    print("[UI] Biannual plot skipped or invalid range entered.")

            biannual_start = biannual_range[0] if biannual_range else None
            biannual_end = biannual_range[1] if biannual_range else None

            print("[UI] Starting background trending plot generation...")

            self.trending_plot_worker = TrendingPlotWorker(
                biannual_start=biannual_start,
                biannual_end=biannual_end,
                open_in_browser=open_in_browser,
                out_dir=self.out_dir,
                parent=self,
            )
            self.trending_plot_worker.status.connect(lambda msg: print(f"[PLOT] {msg}"))
            self.trending_plot_worker.finished.connect(self.on_trending_plots_finished)
            self.trending_plot_worker.error.connect(self.on_trending_plots_error)
            self.trending_plot_worker.start()

        except Exception as e:
            self._trending_plot_running = False
            self._sync_trending_plot_action()
            print(f"[ERROR] Trending Plot setup failed: {e}\n{traceback.format_exc()}")

    def on_trending_plots_finished(self):
        """Re-enable trending plot action upon completion and notify the user."""
        self._trending_plot_running = False
        self._sync_trending_plot_action()
        QMessageBox.information(
            self,
            "Trending Plots Complete",
            "Trending plots were generated successfully.",
        )

    def on_trending_plots_error(self, err_msg: str):
        """Re-enable trending plot action upon error or cancellation."""
        self._trending_plot_running = False
        self._sync_trending_plot_action()
        if "canceled by user" in err_msg:
            print("[UI] Trending plot generation canceled.")
        else:
            print(f"[ERROR] Trending Plot update failed:\n{err_msg}")
            QMessageBox.critical(self, "Trending Plot Error", err_msg)

    def _confirm_action(
        self, title: str, text: str, confirm_label: str = "Yes", cancel_label: str = "No"
    ) -> bool:
        """Show a two-option confirmation dialog returning True if confirm_label was clicked."""
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(text)
        confirm_btn = box.addButton(confirm_label, QMessageBox.ButtonRole.AcceptRole)
        cancel_btn = box.addButton(cancel_label, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() == confirm_btn

    def _prompt_biannual_range(self) -> tuple[str, str] | None:
        """Prompt for and validate start and end yyyy:ddd dates for a biannual plot."""
        start_str, ok_start = QInputDialog.getText(
            self,
            "Biannual Plot Start",
            "Enter biannual period start (yyyy:ddd):",
        )
        if not ok_start or not start_str.strip():
            return None

        end_str, ok_end = QInputDialog.getText(
            self,
            "Biannual Plot End",
            "Enter biannual period end (yyyy:ddd):",
        )
        if not ok_end or not end_str.strip():
            return None

        start_clean = start_str.strip()
        end_clean = end_str.strip()
        try:
            datetime.strptime(start_clean, "%Y:%j")
            datetime.strptime(end_clean, "%Y:%j")
        except ValueError:
            QMessageBox.warning(
                self,
                "Invalid Date Format",
                "Dates must be in 'yyyy:ddd' format (for example, '2026:001').",
            )
            return None

        return start_clean, end_clean

    def draft_email(self):
        """Generate correlation email content, attach residual plot if present, and save .eml."""
        try:
            filetitle = get_correlation_report_title(self.nrt_df)
            expected_plot_path = Path(self.out_dir) / f"{filetitle}_residuals.png"

            if not expected_plot_path.exists():
                QMessageBox.warning(
                    self,
                    "Attachment Warning",
                    "The residual plot has not been generated yet. Please generate the plot before drafting the email.",
                )
                actual_plot_path = None
            else:
                actual_plot_path = expected_plot_path

            subject, body = draft_correlation_email(self)
            dialog = EmailPreviewDialog(subject, body, actual_plot_path, self)

            if dialog.exec():
                email_data = dialog.get_email_data()
                draft_path = Path(self.out_dir) / f"{filetitle}.eml"

                try:
                    msg = EmailMessage()
                    msg["Subject"] = email_data["subject"]
                    msg["From"] = email_data["from"]
                    msg["To"] = email_data["to"]
                    msg.set_content(email_data["plain_body"], cte="8bit")
                    msg.add_alternative(email_data["html_body"], subtype="html", cte="8bit")

                    if email_data["attachment"] and Path(email_data["attachment"]).exists():
                        att_path = Path(email_data["attachment"])
                        ctype, _ = mimetypes.guess_type(att_path)
                        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)

                        with open(att_path, "rb") as f:
                            msg.add_attachment(
                                f.read(),
                                maintype=maintype,
                                subtype=subtype,
                                filename=att_path.name,
                            )

                    with open(draft_path, "wb") as f:
                        f.write(bytes(msg))

                    print(f"[UI] Email draft saved to {draft_path}")

                except Exception as e:
                    QMessageBox.warning(
                        self,
                        "Save Error",
                        f"Failed to generate email file: {e}\n{traceback.format_exc()}",
                    )

        except Exception as e:
            print(f"[ERROR] Failed to draft email: {e}\n{traceback.format_exc()}")

    def generate_trending(self, autorun=False):
        """Generate or append to the trending Excel workbook."""
        trend_dir = DEV_DIR

        try:
            if autorun:
                file_path = trend_dir / "Clock Rate Trending (Test).xlsx"
            else:
                box = QMessageBox(self)
                box.setWindowTitle("Trending Report Destination")
                box.setText(
                    "Would you like to append to an existing master trending spreadsheet or create a new one?"
                )
                btn_append = box.addButton("Append to Existing", QMessageBox.ButtonRole.AcceptRole)
                btn_new = box.addButton("Create New File", QMessageBox.ButtonRole.ActionRole)
                box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
                box.exec()

                clicked_btn = box.clickedButton()
                file_path = None

                if clicked_btn == btn_append:
                    file_path, _ = QFileDialog.getOpenFileName(
                        self,
                        "Select Existing Master Excel File",
                        str(trend_dir),
                        "Excel Files (*.xlsx)",
                    )
                elif clicked_btn == btn_new:
                    file_path, _ = QFileDialog.getSaveFileName(
                        self,
                        "Create New Master Excel File",
                        str(Path(trend_dir) / "Master_Trending.xlsx"),
                        "Excel Files (*.xlsx)",
                    )

            if file_path:
                generate_trending_report(self.nrt_df, Path(file_path))
                print(f"[UI] Trending report successfully processed at {file_path}")
        except Exception as e:
            print(f"[ERROR] Trending report generation failed: {e}\n{traceback.format_exc()}")

    def generate_correlation(self, autorun=False):
        """Generate the correlation text report."""
        try:
            filetitle = get_correlation_report_title(self.nrt_df)

            if autorun:
                file_path = Path(self.out_dir) / f"{filetitle}.txt"
            else:
                file_path, _ = QFileDialog.getSaveFileName(
                    self,
                    "Save Correlation Report",
                    str(Path(self.out_dir) / f"{filetitle}.txt"),
                    "Text Files (*.txt)",
                )

            if file_path:
                generate_correlation_report(
                    self.nrt_df,
                    self.nrt_files,
                    self.erp_file,
                    self.sto_file,
                    Path(file_path).parent,
                )
            print("[UI] Correlation report successfully generated.")
        except Exception as e:
            print(f"[ERROR] Correlation report generation failed: {e}\n{traceback.format_exc()}")

    def generate_residual_plot(self, autorun: bool = False):
        """Prompt if needed and render the residual plot in a background QThread."""
        try:
            if not autorun:
                should_generate = self._confirm_action(
                    "Confirm Residual Plot Generation",
                    "Generate residual plot for the current dataset?",
                    confirm_label="Generate",
                    cancel_label="Cancel",
                )
                if not should_generate:
                    print("[UI] Residual plot generation canceled.")
                    return

            self.action_residual_plot.setEnabled(False)
            print("[UI] Starting background residual plot generation...")

            self.residual_plot_worker = ResidualPlotWorker(
                nrt_df=self.nrt_df,
                out_dir=self.out_dir,
                parent=self,
            )
            self.residual_plot_worker.status.connect(lambda msg: print(f"[PLOT] {msg}"))
            self.residual_plot_worker.finished.connect(self.on_residual_plot_finished)
            self.residual_plot_worker.error.connect(self.on_residual_plot_error)
            self.residual_plot_worker.start()

        except Exception as e:
            self.check_output_ready_state()
            print(f"[ERROR] Residual Plot setup failed: {e}\n{traceback.format_exc()}")

    def on_residual_plot_finished(self, plot_path: str):
        """Restore action states and show residual plot completion dialog."""
        self.check_output_ready_state()
        print(f"[UI] Residual plot successfully saved to {plot_path}")
        location_text = f"\n\nSaved to:\n{plot_path}" if plot_path else ""
        QMessageBox.information(
            self,
            "Residual Plot Complete",
            f"Residual plot was generated successfully.{location_text}",
        )

    def on_residual_plot_error(self, err_msg: str):
        """Restore action states and handle residual plot error or cancellation."""
        self.check_output_ready_state()
        if "canceled by user" in err_msg:
            print("[UI] Residual plot generation canceled.")
        else:
            print(f"[ERROR] Residual Plot update failed:\n{err_msg}")
            QMessageBox.critical(self, "Residual Plot Error", err_msg)

    def update_html_record_table(self):
        """Update the yearly HTML correlation record table."""
        try:
            now = datetime.now(timezone.utc)
            target_file = DEV_DIR / f"Clock_Correlation{now.strftime('%Y')}.htm"

            reply = QMessageBox.question(
                self,
                "Confirm HTML Table Update",
                f"Update the HTML record table with current correlation results?\n\nTarget file: \n{target_file}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if reply != QMessageBox.StandardButton.Yes:
                return

            update_html_table(self.nrt_df, target_file)
            print("[UI] HTML Table successfully updated.")
        except Exception as e:
            print(f"[ERROR] HTML table update failed: {e}\n{traceback.format_exc()}")

    def maude_ref_update(self):
        """Open the MAUDE reference data update and SVN commit dialog."""
        try:
            print("[UI] Opening MAUDE Refdata Update and SVN Commit dialog.")
            MaudeRefdataDialog(getattr(self, "dest_dis", None), self.nrt_df, parent=self).exec()
        except Exception as e:
            print(f"[ERROR] Failed to open MAUDE update dialog: {e}\n{traceback.format_exc()}")

    def run_all_outputs(self):
        """Launch batch output generation in a background QThread."""
        if self.nrt_df is None or not self.out_dir:
            QMessageBox.warning(
                self,
                "Warning",
                "Please calculate correlation and select an output directory first.",
            )
            return

        dialog = BinaryExportDialog(self)
        create_new = False
        if dialog.exec():
            create_new = getattr(dialog, "create_new", False)
            self.base_dis = None if create_new else dialog.base_dis
            self.base_dat = None if create_new else dialog.base_dat

        for btn in self.output_buttons:
            btn.setEnabled(False)
        for act in self.output_actions:
            act.setEnabled(False)

        print(f"[UI] Initiating background batch output generation to {Path(self.out_dir)}.")

        self.batch_worker = BatchOutputsWorker(
            nrt_df=self.nrt_df,
            nrt_files=self.nrt_files,
            erp_file=self.erp_file,
            sto_file=self.sto_file,
            out_dir=self.out_dir,
            base_dis=self.base_dis,
            base_dat=self.base_dat,
            create_new=create_new,
        )

        self.batch_worker.log.connect(self.append_to_console)
        self.batch_worker.finished.connect(self.on_batch_finished)
        self.batch_worker.error.connect(self.on_batch_error)
        self.batch_worker.start()

    def on_batch_finished(self, results):
        """Store exported binary paths, refresh output state, and launch follow-up dialogs."""
        if results.get("dest_dis"):
            self.dest_dis = results["dest_dis"]
        if results.get("dest_dat"):
            self.dest_dat = results["dest_dat"]

        self.check_output_ready_state()
        self.draft_email()
        self.maude_ref_update()
        print("[UI] Batch file generation completed successfully.")
        QMessageBox.information(
            self,
            "Batch Generation Complete",
            "Batch files were generated successfully.",
        )

    def on_batch_error(self, err_msg):
        """Report batch generation errors and refresh output state."""
        print(f"[ERROR] Batch output execution failed:\n{err_msg}")
        self.check_output_ready_state()

    def export_csv(self):
        """Prompt for a CSV destination and export the DataFrame in a background thread."""
        filetitle = get_correlation_report_title(self.nrt_df)
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Raw DataFrame",
            str(Path(self.out_dir) / f"{filetitle}.csv"),
            "CSV Files (*.csv)",
        )

        if not file_path:
            return

        self.csv_progress_dialog = QProgressDialog(
            f"Exporting {Path(file_path).name}...", "Cancel", 0, 100, self
        )
        self.csv_progress_dialog.setWindowTitle("CSV Export")
        self.csv_progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.csv_progress_dialog.setAutoClose(True)
        self.csv_progress_dialog.setAutoReset(True)
        self.csv_progress_dialog.setMinimumDuration(0)
        self.csv_progress_dialog.setValue(0)

        self.csv_worker = ExportCSVWorker(self.nrt_df, file_path)
        self.csv_worker.progress.connect(self.csv_progress_dialog.setValue)
        self.csv_worker.finished.connect(self.on_csv_success)
        self.csv_worker.error.connect(self.on_csv_error)
        self.csv_progress_dialog.canceled.connect(self.csv_worker.cancel)
        self.csv_worker.start()

    def on_csv_success(self, file_path):
        """Log successful CSV export."""
        print(f"[UI] Raw Data successfully exported to {file_path}")

    def on_csv_error(self, err_msg):
        """Close CSV progress dialog and report export error or cancellation."""
        if hasattr(self, "csv_progress_dialog"):
            self.csv_progress_dialog.close()

        if "canceled by user" in err_msg:
            print("[UI] CSV Export canceled.")
        else:
            print(f"[ERROR] CSV Export failed:\n{err_msg}")
            QMessageBox.critical(self, "Export Error", f"CSV Export failed:\n{err_msg}")

    def clear_telemetry_queue(self):
        """Clear queued telemetry paths, DataFrames, and list widget entries."""
        self.nrt_files.clear()
        self.telemetry_df = None
        self.maude_range = None
        self.current_sto_filepaths = []
        self.list_nrt_files.clear()
        print("[UI] Telemetry queue cleared.")

    def closeEvent(self, event):
        """Confirm exit and restore stdout before closing the window."""
        reply = QMessageBox.question(
            self,
            "Confirm Exit",
            "Are you sure you want to exit the Clock Correlation Tool?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            sys.stdout = sys.__stdout__
            event.accept()
        else:
            event.ignore()
