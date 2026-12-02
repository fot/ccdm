import inspect
import json
import shutil
import threading
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from PyQt6.QtCore import QObject, QThread, pyqtSignal

from binary_convert import convert_dat_file, convert_dis_file
from clock_processing import calculate_clock_drift
from data_parsing import parse_erp_file, parse_nrt_file, parse_sto_file
from maude_query import get_data
from misc import SFTP_CONFIG_PATH, get_incremented_clkhst_name
from plots import generate_clock_trending_plots, generate_residual_plot
from reports import (
    generate_correlation_report,
    generate_trending_report,
    get_correlation_report_title,
    update_html_table,
)

try:
    import paramiko

    PARAMIKO_AVAILABLE = True
except ImportError:
    PARAMIKO_AVAILABLE = False

DEV_DIR = Path("//noodle/fot/users/rhoover/Clock Tool Development Files")
PROD_DIR = Path("//noodle/FOT/engineering/ccdm/Clock_Timing/Clock Rate Trending_files")


class _ParsingCanceled(Exception):
    """Internal exception used to unwind STO parsing immediately on cancellation."""


class ConsoleStream(QObject):
    """Redirects writes to sys.stdout into a Qt signal for live GUI console display."""

    text_written = pyqtSignal(str)

    def write(self, text: str):
        """Emit text to connected console slots."""
        self.text_written.emit(str(text))

    def flush(self):
        """Satisfy the file-like stream interface."""


class SFTPWorker(QThread):
    """Background worker that locates and downloads the newest matching file over SFTP."""

    finished = pyqtSignal(str)
    error = pyqtSignal(str)
    log = pyqtSignal(str)

    def __init__(
        self,
        remote_dir: str,
        file_ext: str,
        dest_dir: str | Path | None = None,
        file_prefix: str | None = None,
    ):
        """Configure remote directory scan filters and local destination path."""
        super().__init__()
        self.remote_dir = remote_dir
        self.file_ext = file_ext
        self.dest_dir = dest_dir
        self.file_prefix = file_prefix

    def run(self):
        """Connect to SFTP, find the newest matching file, download it, and emit its path."""
        if not PARAMIKO_AVAILABLE:
            self.error.emit(
                "The 'paramiko' library is missing. Run 'pip install paramiko' to use SFTP features."
            )
            return

        if not SFTP_CONFIG_PATH.exists():
            self.error.emit(
                "SFTP Config not found. Please set credentials in Settings -> SFTP Configuration."
            )
            return

        try:
            with open(SFTP_CONFIG_PATH, "r") as f:
                cfg = json.load(f)

            self.log.emit(f"[UI] Connecting to SFTP server {cfg.get('host')}.\n")
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

            connect_kwargs = {
                "hostname": cfg.get("host"),
                "port": int(cfg.get("port", 22)),
                "username": cfg.get("user"),
                "timeout": 10,
            }
            if cfg.get("password"):
                connect_kwargs["password"] = cfg.get("password")

            ssh.connect(**connect_kwargs)
            sftp = ssh.open_sftp()

            self.log.emit(f"[UI] Scanning remote directory: {self.remote_dir}\n")
            latest_time = 0.0
            latest_file = None
            ext_lower = self.file_ext.lower()
            prefix_lower = self.file_prefix.lower() if self.file_prefix else None

            for attr in sftp.listdir_attr(self.remote_dir):
                name_lower = attr.filename.lower()
                if not name_lower.endswith(ext_lower):
                    continue
                if prefix_lower and not name_lower.startswith(prefix_lower):
                    continue
                if attr.st_mtime > latest_time:
                    latest_time = attr.st_mtime
                    latest_file = attr.filename

            if not latest_file:
                raise FileNotFoundError(
                    f"[UI] No {self.file_ext} files matching criteria found in {self.remote_dir}\n"
                )

            self.log.emit(f"[UI] Found latest file: {latest_file}. Downloading.\n")

            cache_dir = Path(self.dest_dir) if self.dest_dir else Path.home() / ".sftp_cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            local_path = cache_dir / latest_file

            sftp.get(f"{self.remote_dir}/{latest_file}", str(local_path))
            sftp.close()
            ssh.close()

            self.finished.emit(str(local_path))
        except Exception as e:
            self.error.emit(f"SFTP Error: {e}\n{traceback.format_exc()}")


class PipelineWorker(QThread):
    """Background worker that parses ephemeris and telemetry inputs and runs clock drift."""

    finished = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(
        self,
        erp_file: str | Path,
        nrt_files: list[str],
        erp_interpolate: str,
        legacy_mode: bool = False,
        telemetry_df: pd.DataFrame | None = None,
    ):
        """Store input paths, interpolation settings, legacy flag, and pre-sliced telemetry."""
        super().__init__()
        self.erp_file = erp_file
        self.nrt_files = nrt_files
        self.erp_interpolate = erp_interpolate
        self.legacy_mode = legacy_mode
        self.telemetry_df = telemetry_df

    def run(self):
        """Parse inputs, combine telemetry frames, calculate clock drift, and emit result."""
        try:
            erp_df = parse_erp_file(self.erp_file)

            nrt_dataframes = []
            if self.telemetry_df is not None:
                print(
                    f"[UI] Passing {len(self.telemetry_df)} sliced STO data points into the correlation engine."
                )
                nrt_dataframes.append(self.telemetry_df)

            for path in self.nrt_files:
                p = Path(path)
                if p.is_file() and p.suffix.lower() == ".nrt":
                    nrt_dataframes.append(parse_nrt_file(path))

            if not nrt_dataframes:
                raise ValueError("No telemetry data was provided to process.")

            nrt_df = pd.concat(nrt_dataframes, ignore_index=True)
            result_df = calculate_clock_drift(
                erp_df, nrt_df, self.erp_interpolate, legacy_mode=self.legacy_mode
            )
            self.finished.emit(result_df)
        except Exception as e:
            self.error.emit(f"{e}\n{traceback.format_exc()}")


class StoParserWorker(QThread):
    """Background worker that parses STO files, deduplicates VCDUs, and trims to 08:00 bounds."""

    progress = pyqtSignal(int)
    status = pyqtSignal(str)
    finished = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(self, file_paths: list[str | Path] | str | Path, parent=None):
        """Initialize the STO parser worker with one or more file paths."""
        super().__init__(parent)
        if isinstance(file_paths, (str, Path)):
            self.file_paths = [file_paths]
        else:
            self.file_paths = list(file_paths)
        self._cancel_event = threading.Event()

    def cancel(self):
        """Request cancellation of the active STO parse."""
        self._cancel_event.set()

    def is_canceled(self) -> bool:
        """Return True if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _check_canceled(self):
        """Raise _ParsingCanceled if the worker has been canceled."""
        if self._cancel_event.is_set():
            raise _ParsingCanceled("STO parsing canceled by user.")

    def _scaled_progress(self, file_idx: int, file_pct: float) -> int:
        """Compute overall percentage across all queued STO files."""
        num_files = max(1, len(self.file_paths))
        return int(((file_idx + (file_pct / 100.0)) / num_files) * 100)

    def _parse_single_file(self, fpath: str | Path, file_idx: int) -> pd.DataFrame | None:
        """Parse a single STO file while forwarding progress and cancellation checks."""

        def file_progress_cb(file_pct: float):
            self._check_canceled()
            self.progress.emit(self._scaled_progress(file_idx, file_pct))

        sig = inspect.signature(parse_sto_file)
        kwargs = {}
        if "progress_callback" in sig.parameters:
            kwargs["progress_callback"] = file_progress_cb
        if "is_canceled" in sig.parameters:
            kwargs["is_canceled"] = self.is_canceled

        return parse_sto_file(fpath, **kwargs)

    def filter_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        """Truncate data to at most the most current 15-day window bounded from 08:00 to 08:00."""
        self._check_canceled()
        if df.empty or "datetime" not in df.columns:
            return df

        min_dt = df["datetime"].min()
        max_dt = df["datetime"].max()

        end_base = max_dt.replace(hour=8, minute=0, second=0, microsecond=0)
        filter_end = end_base - timedelta(days=1) if max_dt < end_base else end_base

        target_start = filter_end - timedelta(days=16)

        earliest_base = min_dt.replace(hour=8, minute=0, second=0, microsecond=0)
        earliest_08 = earliest_base + timedelta(days=1) if min_dt > earliest_base else earliest_base

        filter_start = max(target_start, earliest_08)

        if filter_start >= filter_end:
            msg = f"[WARNING] No valid 08:00-to-08:00 window available between {min_dt} and {max_dt}."
            self.status.emit(msg)
            print(msg)
            return pd.DataFrame(columns=df.columns)

        self._check_canceled()

        df_filtered = df[(df["datetime"] >= filter_start) & (df["datetime"] <= filter_end)].copy()
        df_filtered = df_filtered.reset_index(drop=True)

        days_spanned = (filter_end - filter_start).days
        msg = (
            f"Truncated STO data to the most current {days_spanned}-day window "
            f"({filter_start.strftime('%Y:%j:%H:%M')} to {filter_end.strftime('%Y:%j:%H:%M')}). "
            f"{len(df_filtered)} entries remain."
        )
        self.status.emit(msg)
        print(f"[UI] {msg}")
        return df_filtered

    def run(self):
        """Parse all STO files, deduplicate by VCDU, filter time bounds, and emit combined DataFrame."""
        try:
            parsed_dfs = []
            num_files = len(self.file_paths)

            for idx, fpath in enumerate(self.file_paths):
                self._check_canceled()
                self.status.emit(f"Loading file {idx + 1} of {num_files}: {Path(fpath).name}")
                self.progress.emit(self._scaled_progress(idx, 0.0))

                df = self._parse_single_file(fpath, idx)
                self._check_canceled()

                if df is not None and not df.empty:
                    parsed_dfs.append(df)

                self.progress.emit(self._scaled_progress(idx, 100.0))

            self._check_canceled()
            if not parsed_dfs:
                self.finished.emit(pd.DataFrame())
                return

            combined_df = pd.concat(parsed_dfs, ignore_index=True)
            self._check_canceled()

            if "vcdu" in combined_df.columns:
                combined_df = (
                    combined_df.sort_values(by="vcdu")
                    .drop_duplicates(subset=["vcdu"])
                    .reset_index(drop=True)
                )

            self._check_canceled()
            if len(combined_df) > 0:
                combined_df = self.filter_dataframe(combined_df)

            self._check_canceled()
            self.finished.emit(combined_df)

        except _ParsingCanceled:
            self.error.emit("STO parsing canceled by user.")
        except Exception as e:
            self.error.emit(f"{e}\n{traceback.format_exc()}")


class BatchOutputsWorker(QThread):
    """Background worker that exports binaries, reports, residual plot, and HTML table in sequence."""

    log = pyqtSignal(str)
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(
        self,
        nrt_df: pd.DataFrame,
        nrt_files: list[str],
        erp_file: str | Path | None,
        sto_file: str | Path | None,
        out_dir: str | Path,
        base_dis: str | Path | None = None,
        base_dat: str | Path | None = None,
        create_new: bool = False,
        parent=None,
    ):
        """Store correlation inputs, output directory, base files, and new-file mode flag."""
        super().__init__(parent)
        self.nrt_df = nrt_df
        self.nrt_files = nrt_files
        self.erp_file = erp_file
        self.sto_file = sto_file
        self.out_dir = out_dir
        self.base_dis = base_dis
        self.base_dat = base_dat
        self.create_new = create_new

    def _export_binary(
        self, src_file: str | Path | None, ext: str, converter_fn, filetitle: str
    ) -> Path | None:
        """Append to an existing base binary or create a new binary file in out_dir."""
        out_path = Path(self.out_dir)
        if self.create_new:
            dest_file = out_path / f"{filetitle}{ext}"
            converter_fn(self.nrt_df, inputdir=None, outputdir=str(dest_file))
            return dest_file

        if not src_file:
            return None

        dest_file = (out_path / get_incremented_clkhst_name(src_file)).with_suffix(ext)
        shutil.copy(src_file, dest_file)
        converter_fn(self.nrt_df, inputdir=str(src_file), outputdir=str(dest_file))

        src_path = Path(src_file)
        if ".sftp_cache" in src_path.parts:
            src_path.unlink(missing_ok=True)
        return dest_file

    def run(self):
        """Execute batch output steps and emit a dictionary of generated binary paths."""
        results = {"dest_dis": None, "dest_dat": None}
        out_path = Path(self.out_dir)

        try:
            filetitle = get_correlation_report_title(self.nrt_df)

            binary_specs = [
                (self.base_dis, "dest_dis", ".dis", convert_dis_file),
                (self.base_dat, "dest_dat", ".dat", convert_dat_file),
            ]
            for src_file, key, ext, converter_fn in binary_specs:
                if self.create_new or src_file:
                    self.log.emit(f"[Batch] Converting {ext.upper()} binary database.")
                    dest_file = self._export_binary(src_file, ext, converter_fn, filetitle)
                    results[key] = dest_file
                    if dest_file:
                        self.log.emit(f"[Batch] {ext.upper()} exported: {dest_file.name}\n")

            self.log.emit("[Batch] Generating Trending Report (.xlsx).")
            generate_trending_report(self.nrt_df, DEV_DIR / "Clock Rate Trending (Test).xlsx")
            self.log.emit("[Batch] Trending Report generated.\n")

            self.log.emit("[Batch] Generating Correlation Report (.txt).")
            corr_file = out_path / f"{filetitle}.txt"
            generate_correlation_report(
                self.nrt_df, self.nrt_files, self.erp_file, self.sto_file, corr_file.parent
            )
            self.log.emit(f"[Batch] Correlation Report generated: {corr_file.name}\n")

            self.log.emit("[Batch] Rendering Residual Plot (.png).")
            plot_file = out_path / f"{filetitle}_residuals.png"
            generate_residual_plot(self.nrt_df, plot_file)
            self.log.emit(f"[Batch] Residual Plot saved: {plot_file.name}\n")

            self.log.emit("[Batch] Updating Master HTML Record Table.")
            now = datetime.now(timezone.utc)
            html_file = DEV_DIR / f"Clock_Correlation{now.strftime('%Y')}.htm"
            update_html_table(self.nrt_df, html_file)
            self.log.emit("[Batch] Master HTML Table updated.\n")

            self.finished.emit(results)
        except Exception as e:
            self.error.emit(f"{e}\n{traceback.format_exc()}")


class ExportCSVWorker(QThread):
    """Background worker that writes a DataFrame to CSV in chunks while reporting progress."""

    progress = pyqtSignal(int)
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, df: pd.DataFrame, file_path: str | Path, parent=None):
        """Store the DataFrame to export and target CSV file path."""
        super().__init__(parent)
        self.df = df
        self.file_path = str(file_path)
        self._is_canceled = False

    def cancel(self):
        """Request cancellation of the CSV export."""
        self._is_canceled = True

    def run(self):
        """Write the DataFrame to CSV in ~100 row chunks, emitting progress percentages."""
        try:
            total_rows = len(self.df)
            if total_rows == 0:
                self.df.to_csv(self.file_path, index=False)
                self.progress.emit(100)
                self.finished.emit(self.file_path)
                return

            chunk_size = max(1, total_rows // 100)

            for i in range(0, total_rows, chunk_size):
                if self._is_canceled:
                    self.error.emit("Export canceled by user.")
                    return

                chunk = self.df.iloc[i : i + chunk_size]
                is_first = i == 0
                chunk.to_csv(
                    self.file_path,
                    mode="w" if is_first else "a",
                    header=is_first,
                    index=False,
                )
                pct = int(((i + len(chunk)) / total_rows) * 100)
                self.progress.emit(pct)

            self.finished.emit(self.file_path)
        except Exception as e:
            self.error.emit(f"{e}\n{traceback.format_exc()}")


class MaudeQueryWorker(QThread):
    """Background worker that fetches MAUDE telemetry over HTTP without blocking the UI."""

    status = pyqtSignal(str)
    finished = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(self, start_dt: datetime, end_dt: datetime, parent=None):
        """Initialize the MAUDE query window and target MSIDs."""
        super().__init__(parent)
        self.start_dt = start_dt
        self.end_dt = end_dt
        self.msids = [
            "CCSDSVCD",
            "SFDU_BYTE043X",
            "SFDU_BYTE045X",
            "SFDU_BYTE049X",
            "SDFU_BYTE087X",
            "CIUMBITR",
            "SFDU_BYTE067",
        ]
        self._is_canceled = False

    def cancel(self):
        """Request cancellation of the MAUDE query."""
        self._is_canceled = True

    def run(self):
        """Fetch MAUDE telemetry for the configured MSIDs and emit the merged DataFrame."""
        try:
            self.status.emit(f"Initiating MAUDE fetch for {len(self.msids)} MSIDs...")
            merged_df = get_data(self.start_dt, self.end_dt, self.msids)

            if self._is_canceled:
                self.error.emit("MAUDE query canceled by user.")
                return

            self.status.emit("MAUDE Data successfully retrieved.")
            self.finished.emit(merged_df)
        except Exception as e:
            self.error.emit(f"Failed to fetch MAUDE data:\n{e}\n{traceback.format_exc()}")


class ResidualPlotWorker(QThread):
    """Background worker that renders the clock correlation residual plot."""

    status = pyqtSignal(str)
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, nrt_df: pd.DataFrame, out_dir: str | Path, parent=None):
        """Store correlation DataFrame and output directory for residual plot generation."""
        super().__init__(parent)
        self.nrt_df = nrt_df
        self.out_dir = out_dir
        self._is_canceled = False

    def cancel(self):
        """Request cancellation of residual plot generation."""
        self._is_canceled = True

    def run(self):
        """Render the residual plot to out_dir and emit the saved file path."""
        try:
            if self._is_canceled:
                self.error.emit("Residual plot generation canceled by user.")
                return

            self.status.emit("Generating residual plot...")
            filetitle = get_correlation_report_title(self.nrt_df)
            plot_file = Path(self.out_dir) / f"{filetitle}_residuals.png"
            generate_residual_plot(self.nrt_df, plot_file)

            if self._is_canceled:
                self.error.emit("Residual plot generation canceled by user.")
                return

            self.status.emit("Residual plot generated successfully.")
            self.finished.emit(str(plot_file))
        except Exception as e:
            self.error.emit(f"Failed to generate residual plot:\n{e}\n{traceback.format_exc()}")


class TrendingPlotWorker(QThread):
    """Background worker that generates mission/year and optional biannual trending plots."""

    status = pyqtSignal(str)
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(
        self,
        biannual_start: str | None = None,
        biannual_end: str | None = None,
        open_in_browser: bool = False,
        out_dir: str = "",
        parent=None,
    ):
        """Store biannual date bounds, browser display preference, and output directory."""
        super().__init__(parent)
        self.biannual_start = biannual_start
        self.biannual_end = biannual_end
        self.open_in_browser = open_in_browser
        self.out_dir = out_dir
        self._is_canceled = False

    def cancel(self):
        """Request cancellation of trending plot generation."""
        self._is_canceled = True

    def run(self):
        """Generate trending plots in the background and emit the output directory path."""
        try:
            if self._is_canceled:
                self.error.emit("Trending plot generation canceled by user.")
                return

            self.status.emit("Generating clock trending plots...")
            generate_clock_trending_plots(
                self.biannual_start, self.biannual_end, self.open_in_browser
            )

            if self._is_canceled:
                self.error.emit("Trending plot generation canceled by user.")
                return

            self.status.emit("Trending plots generated successfully.")
            self.finished.emit(self.out_dir)
        except Exception as e:
            self.error.emit(f"Failed to generate trending plots:\n{e}\n{traceback.format_exc()}")
