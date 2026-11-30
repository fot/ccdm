"""
This module contains functions for generating plots related to clock replacement analysis.
"""

import numpy as np
import plotly.graph_objects as go
from datetime import date, datetime, timedelta
from pathlib import Path
from openpyxl import load_workbook
from openpyxl.chartsheet.publish import WebPublishItem
from openpyxl.worksheet.worksheet import Worksheet
import plotly.io as pio

# Local Imports
from misc import log_callback

WebPublishItem.sourceRef.expected_type = (str, type(None))
pio.renderers.default = "browser"


def generate_residual_plot(results_df, output_path):
    """
    Generates an interactive Plotly graph matching the classic MATLAB figure aesthetic.
    """
    resid_musec= results_df['global_resid_musec'].values
    vcdu= results_df['vcdu'].values
    frames= np.arange(1, len(vcdu) + 1)

    # MATLAB Statistics
    rms_val= np.sqrt(np.mean(resid_musec**2))
    max_val, min_val= np.max(resid_musec), np.min(resid_musec)
    max_abs_resid= max(abs(max_val), abs(min_val))

    # Dynamic Titles
    start_dt, end_dt= results_df['datetime'].iloc[0], results_df['datetime'].iloc[-1]
    year, day1, day2= start_dt.strftime('%Y'), start_dt.strftime('%j'), end_dt.strftime('%j')

    title_line1= f"Chandra Clock Correlation Residuals for {year}:{day1} to {year}:{day2}"
    title_line2= f"RMS = {rms_val:.2f} μsec, max = {max_abs_resid:.2f} μsec"

    plot_min_y, plot_max_y= min(-10, np.floor(min_val)), max(10, np.ceil(max_val))

    fig= go.Figure()

    fig.add_trace(go.Scatter(
        x= frames,
        y= resid_musec,
        mode= 'markers',
        name= 'Raw Residuals',
        marker= dict(color='#0000FF', size=4)
    ))

    fig.update_layout(
        title= {
            'text': f"<b>{title_line1}</b><br><span style='font-size: 14px;'>{title_line2}</span>",
            'x': 0.5, 
            'xanchor': 'center', 
            'font': dict(family="Arial, sans-serif", color="black")
        },
        xaxis_title= 'Telemetry Frame Number (VCDU)',
        yaxis_title= 'Timing Error (μsec)',
        plot_bgcolor= 'white',
        paper_bgcolor= '#f0f0f0',
        showlegend= False,
        margin= dict(l= 60, r= 40, t= 80, b= 60)
    )

    fig.update_xaxes(
        range=[0, len(frames)], showgrid=False, zeroline=False,
        showline=True, linewidth=1.5, linecolor='black', mirror=True,
        ticks='inside', tickwidth=1.5, tickcolor='black', ticklen=6
    )

    fig.update_yaxes(
        range=[plot_min_y, plot_max_y], showgrid=False, zeroline=False,
        showline=True, linewidth=1.5, linecolor='black', mirror=True,
        ticks='inside', tickwidth=1.5, tickcolor='black', ticklen=6
    )

    # Write output based on file extension
    if output_path.suffix.lower() == '.html':
        fig.write_html(output_path, include_plotlyjs='cdn', full_html=True)

    elif output_path.suffix.lower() == '.png':
        fig.write_image(output_path, scale=2)

    else:
        raise ValueError("Unsupported file format. Please use .html or .png.")

    log_callback(f"Residual plot saved to {output_path.name}")


def generate_clock_trending_plots(
    biannual_start: str | None = None,
    biannual_end: str | None = None,
    open_in_browser: bool = False) -> go.Figure:
    """Parse clock trending Excel data and generate mission, yearly, and optional biannual plots."""

    excel_path = Path("N:/engineering/ccdm/Clock_Timing/Clock Rate Trending_files/Clock Rate Trending (Data Only).xlsx")
    timing_dir = Path("//noodle/FOT/engineering/ccdm/Clock_Timing/Clock Rate Trending_files")
    vweb_dir = Path("//noodle/vweb/fot_web/eng/subsystems/ccdm/Clock_Rate/images")
    sheet_name = "dailyrate"

    def _parse_excel(path: str | Path, target_sheet: str | None) -> dict[str, list]:
            wb = load_workbook(path, data_only=True)
            real_sheets = {
                ws.title: ws for ws in wb.worksheets if isinstance(ws, Worksheet)
            }
            if not real_sheets:
                raise ValueError("Workbook contains no real worksheets (only chartsheets).")

            if target_sheet:
                if target_sheet not in real_sheets:
                    raise ValueError(
                        f"'{target_sheet}' is not a real worksheet. "
                        f"Available worksheets: {list(real_sheets.keys())}"
                    )
                ws = real_sheets[target_sheet]
            else:
                ws = next(iter(real_sheets.values()))

            headers = [cell.value for cell in ws[1]]
            data: dict[str, list] = {h: [] for h in headers}
            for row in ws.iter_rows(min_row=2, values_only=True):
                for header, value in zip(headers, row):
                    data[header].append(value)
            return data

    def _correct_data(raw_dates: list, raw_values: list) -> tuple[list, list]:
        corrected_dates, corrected_values = [], []
        for dt_val, val in zip(raw_dates, raw_values):
            try:
                new_date = datetime.strptime(dt_val, "%Y:%j:%H:%M:%S.%f")
                new_value = val
            except (ValueError, TypeError):
                new_date = None
                new_value = None
            corrected_dates.append(new_date)
            corrected_values.append(new_value)
        return corrected_dates, corrected_values

    def _clean_floats(raw_values: list) -> list[float | None]:
        cleaned: list[float | None] = []
        for val in raw_values:
            try:
                cleaned.append(float(val))
            except (TypeError, ValueError):
                cleaned.append(None)
        return cleaned

    def _moving_average(raw_values: list[float | None], window: int) -> list[float | None]:
        arr = np.array(raw_values, dtype=float)
        ma = np.convolve(arr, np.ones(window) / window, mode="valid")
        return ([None] * (window - 1)) + ma.tolist()

    def _y_range(
        dates_list: list,
        values_list: list,
        start_range: date,
        end_range: date,
        duration: str | None = None,
        period_start_str: str | None = None) -> list[float]:

        low_value, high_value = 1.0, -1.0
        if duration == "mission":
            low_bound = date(1999, 7, 1)
            offset = 5e-10
        elif duration == "biannual" and period_start_str is not None:
            low_bound = datetime.strptime(period_start_str, "%Y:%j").date()
            offset = 2e-11
        else:
            low_bound = start_range
            offset = 2e-11

        for dt_obj, val in zip(dates_list, values_list):
            try:
                if low_bound <= dt_obj.date() <= end_range:
                    if val <= low_value:
                        low_value = val
                    if val >= high_value:
                        high_value = val
            except (AttributeError, TypeError):
                pass

        return [low_value - offset, high_value + offset]

    parsed = _parse_excel(excel_path, sheet_name)
    start_range = date(date.today().year, 1, 1)
    end_range = datetime.now().date()

    dates, values = _correct_data(parsed["RefTime(UTC)"], parsed["1-day rate"])
    ma07 = _moving_average(_clean_floats(values), window=7)

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=dates, y=values, mode="markers", name="Daily Clock Rate"))
    fig.add_trace(
        go.Scatter(
            x=dates,
            y=ma07,
            mode="lines",
            name="7-Day Moving Average",
            line=dict(width=3, dash="solid", color="red"),
        )
    )
    fig.add_annotation(
        x=0.5,
        y=1.04,
        xref="paper",
        yref="paper",
        text=f"(Generated On {datetime.now().date()})",
        showarrow=False,
        font=dict(size=18, color="black"),
        xanchor="center",
    )
    fig.update_layout(
        hovermode="x unified",
        paper_bgcolor="rgb(255,255,255)",
        plot_bgcolor="rgb(255,255,255)",
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=-0.15,
            xanchor="center",
            x=0.5,
            bordercolor="Black",
            borderwidth=1,
        ),
    )

    # 1. Mission plot
    fig.update_layout(
        title=dict(
            text="Mission VCDU Clock Rate",
            xanchor="center",
            yanchor="top",
            y=0.95,
            x=0.5,
            font=dict(size=30),
        ),
        xaxis=dict(
            showline=True,
            linewidth=1,
            linecolor="black",
            mirror=True,
            title=dict(text="Date", font=dict(size=30)),
            range=[date(1999, 7, 1), end_range + timedelta(days=30)],
        ),
        yaxis=dict(
            gridcolor="black",
            mirror=True,
            linewidth=1,
            linecolor="black",
            title=dict(text="Rate (seconds/seconds)", font=dict(size=30)),
            range=_y_range(dates, values, start_range, end_range, duration="mission"),
        ),
    )
    fig.write_html(str(timing_dir / "Mission_VCDU_Clock_Rate_Plotly.html"))
    fig.write_image(str(timing_dir / "Mission_VCDU_Clock_Rate.png"), height=1000, width=1600, scale=2)
    fig.write_image(str(vweb_dir / "Mission_VCDU_Clock_Rate.png"), height=1000, width=1600, scale=2)
    print(f"[PLOT] Mission_VCDU_Clock_Rate_Plotly.html & .png written to {timing_dir}")
    print(f"[PLOT] Mission_VCDU_Clock_Rate.png written to {vweb_dir}")

    # 2. Current year plot
    current_year = datetime.now().year
    fig.update_layout(
        title=dict(
            text=f"{current_year} VCDU Clock Rate",
            xanchor="center",
            yanchor="top",
            y=0.95,
            x=0.5,
            font=dict(size=30),
        ),
        xaxis=dict(
            showline=True,
            linewidth=1,
            linecolor="black",
            mirror=True,
            title=dict(text="Date", font=dict(size=30)),
            range=[start_range - timedelta(days=5), end_range + timedelta(days=10)],
        ),
        yaxis=dict(
            gridcolor="black",
            mirror=True,
            linewidth=1,
            linecolor="black",
            title=dict(text="Rate (seconds/seconds)", font=dict(size=30)),
            range=_y_range(dates, values, start_range, end_range),
        ),
    )

    fig.write_image(str(timing_dir / f"{current_year}_Daily_Clock_Rate.png"), height=1000, width=1600, scale=2)
    fig.write_image(str(vweb_dir / f"{current_year}_Daily_Clock_Rate.png"), height=1000, width=1600, scale=2)
    print(f"[PLOT] {current_year}_Daily_Clock_Rate.png written to {timing_dir}")
    print(f"[PLOT] {current_year}_Daily_Clock_Rate.png written to {vweb_dir}")

    # 3. Optional biannual plot (in 'yyyy:ddd' format)
    if biannual_start and biannual_end:
        start_dt = datetime.strptime(biannual_start, "%Y:%j")
        end_dt = datetime.strptime(biannual_end, "%Y:%j")
        fig.update_layout(
            title=dict(
                text=f"{start_dt.strftime('%b %Y')} - {end_dt.strftime('%b %Y')} Daily Clock Rate",
                xanchor="center",
                yanchor="top",
                y=0.95,
                x=0.5,
                font=dict(size=30),
            ),
            xaxis=dict(
                showline=True,
                linewidth=1,
                linecolor="black",
                mirror=True,
                title=dict(text="Date", font=dict(size=30)),
                range=[start_dt.date() - timedelta(days=5), end_dt.date() + timedelta(days=5)],
            ),
            yaxis=dict(
                gridcolor="black",
                mirror=True,
                linewidth=1,
                linecolor="black",
                title=dict(text="Rate (seconds/seconds)", font=dict(size=30)),
                range=_y_range(
                    dates,
                    values,
                    start_range,
                    end_range,
                    duration="biannual",
                    period_start_str=start_dt.strftime("%Y:%j"),
                ),
            ),
        )
        fig.write_image(str(timing_dir / "Biannual_Daily_Clock_Rate.png"), height=1000, width=1600, scale=2)
        print(f"[PLOT] Biannual_Daily_Clock_Rate.png written to {timing_dir}")

    if open_in_browser:
        fig.show()

    return fig
