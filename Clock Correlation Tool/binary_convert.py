from pathlib import Path
import struct

import numpy as np
import pandas as pd
from scipy.optimize import brentq

# Local Imports
from misc import get_constants, log_callback

# Pull Constants
CONSTANTS = get_constants()
JD_1985 = CONSTANTS["JD_1985"]
NOMINAL_RATE = CONSTANTS["NOMINAL_RATE"]

DEFAULT_DIS_HEADER_PREFIX = "CLKHST"
DEFAULT_DIS_COL_3 = "169"
DEFAULT_DIS_COL_5 = "0"
DEFAULT_DIS_COL_6 = "0"


def _build_dis_header(
    new_record_count: int,
    header_size: int,
    record_size: int,
    inputdir=None,
) -> bytes:
    """Read header tokens from inputdir if provided, otherwise build a default header."""
    new_data_byte_size = header_size + (new_record_count * record_size)

    if inputdir is not None and Path(inputdir).exists():
        with open(inputdir, "rb") as orig_file:
            orig_header_text = orig_file.read(header_size).decode("ascii", errors="ignore")
            orig_values = orig_header_text.split()
        if len(orig_values) >= 6:
            col0, col2, col4, col5 = (
                orig_values[0],
                orig_values[2],
                orig_values[4],
                orig_values[5],
            )
        else:
            col0, col2, col4, col5 = (
                DEFAULT_DIS_HEADER_PREFIX,
                DEFAULT_DIS_COL_3,
                DEFAULT_DIS_COL_5,
                DEFAULT_DIS_COL_6,
            )
    else:
        col0, col2, col4, col5 = (
            DEFAULT_DIS_HEADER_PREFIX,
            DEFAULT_DIS_COL_3,
            DEFAULT_DIS_COL_5,
            DEFAULT_DIS_COL_6,
        )

    header_str = (
        f"{col0:<8}{new_record_count:<5}{col2:<6}"
        f"{new_data_byte_size:<8}{col4:<6}{col5:<5}"
    )
    return header_str.ljust(header_size)[:header_size].encode("ascii")


def format_for_binary_export(nrt_df: pd.DataFrame) -> pd.DataFrame:
    """Transform processed nrt_df into the OP19 fixed-width binary specification."""
    op19_records = []

    c1 = nrt_df["global_predicted_time"].iloc[0]
    c2 = nrt_df["global_rate"].iloc[0]
    c3 = nrt_df["global_drift"].iloc[0] / 2.0
    c4 = 0.0

    std_dev_array = (
        float(f"{nrt_df['global_std_dev_utc0'].iloc[0]:.4e}"),
        float(f"{nrt_df['global_std_dev_rate'].iloc[0]:.4e}"),
        float(f"{nrt_df['global_std_dev_drift'].iloc[0]:.4e}"),
        0.0,
    )
    resid_var = nrt_df["global_variance"].iloc[0]

    adj_data_l = nrt_df["adjusted_ground_time"].iloc[0]
    adj_data_f = nrt_df["adjusted_ground_time"].iloc[-1]
    ref_gmt = c1 - NOMINAL_RATE

    # --- GLOBAL ERROR GROWTH CALCULATION ---
    # Target error thresholds: 0.1 ms (0.0001s), 1.0 ms (0.0010s), 10.0 ms (0.0100s)
    thresholds = [0.0001, 0.0010, 0.0100]

    # Default to ref_gmt (pass epoch in seconds from 1985) if threshold is already exceeded
    errtime_array = [float(ref_gmt), float(ref_gmt), float(ref_gmt)]

    sigma_meas = (
        np.sqrt(resid_var) if (not np.isnan(resid_var) and resid_var > 0) else 0.0
    )
    n = len(nrt_df)

    vcdu_start = nrt_df["vcdu"].iloc[0]
    vcdu_end = nrt_df["vcdu"].iloc[-1]
    d = (vcdu_end - vcdu_start) / 2.0

    if n > 0 and d > 0 and sigma_meas > 0:
        coeff_multiplier = sigma_meas / np.sqrt(n)

        for i, target_error in enumerate(thresholds):

            def objective(t):
                ratio = t / d
                expected_var = (coeff_multiplier**2) * (
                    2.25
                    + 3.0 * (ratio**2)
                    + 11.25 * (ratio**4)
                    - 7.5 * (ratio**2)
                )
                return expected_var - (target_error**2)

            # If uncertainty at reference epoch t=0 already meets/exceeds target,
            # the threshold is reached immediately at ref_gmt.
            if objective(0.0) >= 0:
                errtime_array[i] = float(ref_gmt)
                continue

            try:
                # Bounded Brent root finder over 0 to 10^8 counts (~300 days of VCDUs)
                t_counts = brentq(objective, a=0.0, b=1e8)

                # Convert count offset into absolute GMT seconds from 1985
                errtime_sec = ref_gmt + (t_counts + d) * c2
                errtime_array[i] = float(f"{errtime_sec:.4f}")
            except Exception:
                errtime_array[i] = float(ref_gmt)

    op19_records.append(
        {
            "odb_clock_adj_data_l": float(adj_data_l),
            "odb_clock_adj_data_f": float(adj_data_f),
            "odb_clock_ref_cnts": float(vcdu_start),
            "odb_clock_ref_gmt": float(ref_gmt),
            "odb_clock_std_dev": std_dev_array,
            "odb_clock_rate": float(c2),
            "odb_clock_drift": float(c3 * 2.0),
            "odb_clock_der_drift": float(c4 * 6.0),
            "odb_clock_errtime": tuple(errtime_array),
            "odb_clock_variance": float(resid_var),
            "odb_clock_majfm_cnt": 0,
            "odb_clock_majfm_utc": 0.0,
            "odb_clock_key": -round(adj_data_l),
            "odb_clock_key_char": "C**********",
            "odb_clock_base_ref": "1985:001:00:00:00.000",
        }
    )

    return pd.DataFrame(op19_records[::-1])


def dis_file_to_dataframe(filepath) -> pd.DataFrame:
    """Parse an existing little-endian .dis binary file into a DataFrame."""
    filepath = Path(filepath)
    log_callback(f"Loading base database: {filepath.name}")

    HEADER_SIZE = 38
    RECORD_SIZE = 175
    output_data = []

    with open(filepath, "rb") as file:
        header_data = file.read(HEADER_SIZE)

        try:
            header_text = header_data.decode("ascii", errors="ignore")
            header_values = header_text.split()
            total_records = int(header_values[1])
        except (ValueError, IndexError):
            print(
                "[ERROR] Could not read record count from header. Defaulting to read all."
            )
            total_records = float("inf")

        record_count = 0

        while record_count < total_records:
            chunk = file.read(RECORD_SIZE)
            if len(chunk) < RECORD_SIZE:
                break

            record_count += 1

            key_char = chunk[142:153].decode("ascii", errors="ignore").strip()
            base_ref = chunk[153:174].decode("ascii", errors="ignore").strip()

            binary_payload = chunk[6:142]
            unpacked = struct.unpack("<15d i d i", binary_payload)

            record = {
                "odb_clock_adj_data_l": unpacked[0],
                "odb_clock_adj_data_f": unpacked[1],
                "odb_clock_ref_cnts": unpacked[2],
                "odb_clock_ref_gmt": unpacked[3],
                "odb_clock_std_dev": unpacked[4:8],
                "odb_clock_rate": unpacked[8],
                "odb_clock_drift": unpacked[9],
                "odb_clock_der_drift": unpacked[10],
                "odb_clock_errtime": unpacked[11:14],
                "odb_clock_variance": unpacked[14],
                "odb_clock_majfm_cnt": unpacked[15],
                "odb_clock_majfm_utc": unpacked[16],
                "odb_clock_key": unpacked[17],
                "odb_clock_key_char": key_char,
                "odb_clock_base_ref": base_ref,
            }
            output_data.append(record)

    return pd.DataFrame(output_data)


def dat_file_to_dataframe(filepath) -> pd.DataFrame:
    """Parse an existing big-endian .dat binary file into a DataFrame."""
    filepath = Path(filepath)
    log_callback(f"Loading base database: {filepath.name}")

    RECORD_SIZE = 170
    output_data = []

    with open(filepath, "rb") as file:
        while True:
            chunk = file.read(RECORD_SIZE)
            if len(chunk) < RECORD_SIZE:
                break

            key_char = chunk[136:147].decode("ascii", errors="ignore").strip()
            base_ref = chunk[147:168].decode("ascii", errors="ignore").strip()

            binary_payload = chunk[0:136]
            unpacked = struct.unpack(">15d i d i", binary_payload)

            record = {
                "odb_clock_adj_data_l": unpacked[0],
                "odb_clock_adj_data_f": unpacked[1],
                "odb_clock_ref_cnts": unpacked[2],
                "odb_clock_ref_gmt": unpacked[3],
                "odb_clock_std_dev": unpacked[4:8],
                "odb_clock_rate": unpacked[8],
                "odb_clock_drift": unpacked[9],
                "odb_clock_der_drift": unpacked[10],
                "odb_clock_errtime": unpacked[11:14],
                "odb_clock_variance": unpacked[14],
                "odb_clock_majfm_cnt": unpacked[15],
                "odb_clock_majfm_utc": unpacked[16],
                "odb_clock_key": unpacked[17],
                "odb_clock_key_char": key_char,
                "odb_clock_base_ref": base_ref,
            }
            output_data.append(record)

    return pd.DataFrame(output_data)


def dataframe_to_dis_file(df, init_length, inputdir, outputdir):
    """Write OP19 records and index block to a .dis file, with or without a base file."""
    HEADER_SIZE = 38
    RECORD_SIZE = 175

    new_record_count = len(df)
    header_bytes = _build_dis_header(
        new_record_count, HEADER_SIZE, RECORD_SIZE, inputdir=inputdir
    )

    with open(outputdir, "wb") as outfile:
        outfile.write(header_bytes)

        for _, row in df.iterrows():
            prefix = b"   169"
            std_dev = row["odb_clock_std_dev"]
            errtime = row["odb_clock_errtime"]

            payload = struct.pack(
                "<15d i d i",
                row["odb_clock_adj_data_l"],
                row["odb_clock_adj_data_f"],
                row["odb_clock_ref_cnts"],
                row["odb_clock_ref_gmt"],
                std_dev[0],
                std_dev[1],
                std_dev[2],
                std_dev[3],
                row["odb_clock_rate"],
                row["odb_clock_drift"],
                row["odb_clock_der_drift"],
                errtime[0],
                errtime[1],
                errtime[2],
                row["odb_clock_variance"],
                int(row["odb_clock_majfm_cnt"]),
                row["odb_clock_majfm_utc"],
                int(row["odb_clock_key"]),
            )

            key_val = row["odb_clock_key_char"]
            if pd.isna(key_val) or key_val == "nan":
                key_val = "C          "
            key_bytes = str(key_val).ljust(11)[:11].encode("ascii")
            time_bytes = str(row["odb_clock_base_ref"]).ljust(21)[:21].encode("ascii")

            full_record = prefix + payload + key_bytes + time_bytes + b"\x00"
            outfile.write(full_record)

        # --- DYNAMICALLY REBUILD THE INDEX BLOCK WITH CORRECT KEYS ---
        for i, row in df.iterrows():
            new_offset = HEADER_SIZE + (i * RECORD_SIZE)

            # Legacy System Epoch Workaround:
            # The key field is 10 bytes. Because negative seconds since 1985 now exceed 10 digits,
            # the legacy system packs it as a 6-byte ASCII prefix followed by a 4-byte binary integer.
            key_val = int(row["odb_clock_key"])
            key_bytes = b"     4" + struct.pack("<i", key_val)

            # Format the offset as a 10-character right-aligned ASCII string
            offset_bytes = f"{new_offset:>10}".encode("ascii")

            # Write exactly 20 bytes (10 byte key + 10 byte offset) to maintain alignment
            outfile.write(key_bytes + offset_bytes)

    log_callback(
        f"Update complete! {new_record_count - init_length} new record(s) written, total of "
        f"{new_record_count} records. Saved to {Path(outputdir).name}"
    )


def dataframe_to_dat_file(df, init_length, inputdir, outputdir):
    """Write big-endian OP19 records to a .dat file."""
    record_count = 0

    with open(outputdir, "wb") as outfile:
        for _, row in df.iterrows():
            std_dev = row["odb_clock_std_dev"]
            errtime = row["odb_clock_errtime"]

            payload = struct.pack(
                ">15d i d i",
                row["odb_clock_adj_data_l"],
                row["odb_clock_adj_data_f"],
                row["odb_clock_ref_cnts"],
                row["odb_clock_ref_gmt"],
                std_dev[0],
                std_dev[1],
                std_dev[2],
                std_dev[3],
                row["odb_clock_rate"],
                row["odb_clock_drift"],
                row["odb_clock_der_drift"],
                errtime[0],
                errtime[1],
                errtime[2],
                row["odb_clock_variance"],
                int(row["odb_clock_majfm_cnt"]),
                row["odb_clock_majfm_utc"],
                int(row["odb_clock_key"]),
            )

            key_val = row["odb_clock_key_char"]
            if pd.isna(key_val) or key_val == "nan":
                key_val = "C**********"
            key_bytes = str(key_val).ljust(11)[:11].encode("ascii")
            time_bytes = str(row["odb_clock_base_ref"]).ljust(21)[:21].encode("ascii")

            full_record = payload + key_bytes + time_bytes + b"\x00\x00"
            outfile.write(full_record)
            record_count += 1

    log_callback(
        f"Update complete! {record_count - init_length} new record(s) written, total of "
        f"{record_count} records. Saved to {Path(outputdir).name}"
    )


def convert_dis_file(nrt_df, inputdir, outputdir):
    """Read optional .DIS, merge new records, sort descending by data_l, and write .dis."""
    outputdir = Path(outputdir).with_suffix(".dis")
    append_data = format_for_binary_export(nrt_df)

    if inputdir is not None and Path(inputdir).exists():
        dis_file_data = dis_file_to_dataframe(Path(inputdir))
        init_length = len(dis_file_data)
        combined_data = pd.concat([append_data, dis_file_data], ignore_index=True)
    else:
        init_length = 0
        combined_data = append_data

    # Strictly sort chronologically so the index block matches the physical records
    combined_data = combined_data.sort_values(
        by="odb_clock_adj_data_l", ascending=False
    ).reset_index(drop=True)
    dataframe_to_dis_file(combined_data, init_length, inputdir, outputdir)


def convert_dat_file(nrt_df, inputdir, outputdir):
    """Read optional .DAT, merge new records, sort ascending by data_l, and write .dat."""
    outputdir = Path(outputdir).with_suffix(".dat")
    append_data = format_for_binary_export(nrt_df)

    if inputdir is not None and Path(inputdir).exists():
        dat_file_data = dat_file_to_dataframe(Path(inputdir))
        init_length = len(dat_file_data)
        combined_data = pd.concat([dat_file_data, append_data], ignore_index=True)
    else:
        init_length = 0
        combined_data = append_data

    # Strictly sort chronologically
    combined_data = combined_data.sort_values(
        by="odb_clock_adj_data_l", ascending=True
    ).reset_index(drop=True)
    dataframe_to_dat_file(combined_data, init_length, inputdir, outputdir)
