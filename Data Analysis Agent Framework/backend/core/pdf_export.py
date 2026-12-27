"""PDF report generator combining verified insights, KPIs, schema profile, and visualizations."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from fpdf import FPDF

from backend.core.schemas import ChartWidget, DashboardPayload


def _find_unicode_fonts() -> tuple[Path | None, Path | None]:
    candidates = [
        (Path(r"C:\Windows\Fonts\arial.ttf"), Path(r"C:\Windows\Fonts\arialbd.ttf")),
        (Path(r"C:\Windows\Fonts\segoeui.ttf"), Path(r"C:\Windows\Fonts\segoeuib.ttf")),
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
    ]
    for reg, bold in candidates:
        if reg.exists() and bold.exists():
            return reg, bold
    return None, None


def _sanitize_text(text: str, unicode_enabled: bool) -> str:
    if unicode_enabled:
        return text
    replacements = {
        "—": "-",
        "–": "-",
        "×": "x",
        "↔": "<->",
        "·": "|",
        "°": " deg ",
        "“": '"',
        "”": '"',
        "’": "'",
    }
    out = text
    for k, v in replacements.items():
        out = out.replace(k, v)
    return out.encode("latin-1", errors="replace").decode("latin-1")


def _decode_data_url(data_url: str) -> bytes | None:
    if not data_url:
        return None
    if "," in data_url and data_url.startswith("data:image"):
        _, b64 = data_url.split(",", 1)
        return base64.b64decode(b64)
    try:
        return base64.b64decode(data_url)
    except Exception:
        return None


def _render_chart_with_matplotlib(chart: ChartWidget) -> bytes | None:
    """Server-side fallback renderer when client Plotly PNGs are not supplied."""
    spec = chart.spec_json
    if not spec or not spec.get("data"):
        return None

    traces: list[dict[str, Any]] = spec["data"]
    layout: dict[str, Any] = spec.get("layout") or {}
    fig, ax = plt.subplots(figsize=(7.6, 3.6), dpi=160)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    first = traces[0]
    ttype = first.get("type", "bar")

    try:
        if ttype == "heatmap":
            z = np.array(first.get("z", []), dtype=float)
            x_labels = first.get("x", [])
            y_labels = first.get("y", [])
            im = ax.imshow(z, cmap="RdBu" if "zmin" in first else "Blues",
                           vmin=first.get("zmin"), vmax=first.get("zmax"), aspect="auto")
            ax.set_xticks(range(len(x_labels)))
            ax.set_xticklabels(x_labels, rotation=30, ha="right", fontsize=7)
            ax.set_yticks(range(len(y_labels)))
            ax.set_yticklabels(y_labels, fontsize=7)
            fig.colorbar(im, ax=ax, fraction=0.04, pad=0.03)
        elif ttype == "histogram":
            vals = [v for v in first.get("x", []) if isinstance(v, (int, float))]
            ax.hist(vals, bins=25, color="#257de0", edgecolor="#FFFFFF", alpha=0.9)
        elif ttype == "box":
            xs = first.get("x")
            ys = first.get("y", [])
            if xs and len(xs) == len(ys):
                groups: dict[str, list[float]] = {}
                for gx, gy in zip(xs, ys):
                    if isinstance(gy, (int, float)):
                        groups.setdefault(str(gx), []).append(float(gy))
                ordered = sorted(groups.keys())[:15]
                ax.boxplot([groups[k] for k in ordered], tick_labels=ordered, patch_artist=True)
                ax.tick_params(axis="x", labelsize=7, rotation=25)
            else:
                vals = [float(v) for v in ys if isinstance(v, (int, float))]
                ax.boxplot(vals, patch_artist=True)
        elif first.get("orientation") == "h":
            labels = [str(v)[:28] for v in first.get("y", [])]
            ax.barh(labels, first.get("x", []), color="#257de0")
            ax.invert_yaxis()
            ax.tick_params(axis="y", labelsize=7)
        elif ttype == "scatter" and first.get("mode") == "markers":
            ax.scatter(first.get("x", []), first.get("y", []), s=14, alpha=0.6, color="#257de0")
        else:
            palette = ["#257de0", "#f47230", "#00b894"]
            x_raw = first.get("x", [])
            is_line = ttype == "scatter"
            x_idx = np.arange(len(x_raw))
            for idx, tr in enumerate(traces[:3]):
                y_vals = [v if isinstance(v, (int, float)) else np.nan for v in tr.get("y", [])]
                name = tr.get("name", f"Series {idx + 1}")
                color = palette[idx % len(palette)]
                if is_line:
                    ax.plot(x_idx, y_vals, label=name, color=color, linewidth=1.6)
                else:
                    width = 0.72 / max(1, min(len(traces), 3))
                    offset = (idx - (min(len(traces), 3) - 1) / 2) * width
                    ax.bar(x_idx + offset, y_vals, width=width, label=name, color=color)

            if len(x_raw) > 0:
                step = max(1, len(x_raw) // 10)
                ticks = list(range(0, len(x_raw), step))
                ax.set_xticks(ticks)
                ax.set_xticklabels([f"{x_raw[i]:.4g}" if isinstance(x_raw[i], float) else str(x_raw[i])[:12] for i in ticks], rotation=25, ha="right", fontsize=7)
            if len(traces) > 1:
                ax.legend(fontsize=7, frameon=False)

        x_title = ((layout.get("xaxis") or {}).get("title") or {}).get("text", "")
        y_title = ((layout.get("yaxis") or {}).get("title") or {}).get("text", "")
        if x_title:
            ax.set_xlabel(x_title, fontsize=8, color="#334155")
        if y_title:
            ax.set_ylabel(y_title, fontsize=8, color="#334155")
        ax.grid(True, linestyle="-", linewidth=0.5, color="#E2E8F0", alpha=0.8)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        fig.tight_layout()

        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=160)
        return buf.getvalue()
    finally:
        plt.close(fig)


class _ReportPDF(FPDF):
    def __init__(self, dataset_name: str, run_id: str, font_family: str, unicode_enabled: bool):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.dataset_name = dataset_name
        self.run_id = run_id
        self.font_family_name = font_family
        self.unicode_enabled = unicode_enabled
        self.alias_nb_pages()

    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font(self.font_family_name, "", 8)
        self.set_text_color(100, 116, 139)
        txt = _sanitize_text(
            f"Data Analysis Report  |  {self.dataset_name}  |  Run {self.run_id}",
            self.unicode_enabled,
        )
        self.cell(0, 6, txt, align="L")
        self.ln(7)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font(self.font_family_name, "", 8)
        self.set_text_color(100, 116, 139)
        self.cell(0, 6, f"Page {self.page_no()} of {{nb}}", align="R")


def generate_dashboard_pdf(
    payload: DashboardPayload,
    chart_images: dict[str, str] | None = None,
) -> bytes:
    """Build a structured multi-page PDF report with KPIs, insights, visualizations, and schema summary."""
    reg_font, bold_font = _find_unicode_fonts()
    unicode_enabled = bool(reg_font and bold_font)
    font_family = "ReportFont" if unicode_enabled else "Helvetica"

    pdf = _ReportPDF(
        dataset_name=payload.dataset_name,
        run_id=payload.run_id,
        font_family=font_family,
        unicode_enabled=unicode_enabled,
    )
    if unicode_enabled and reg_font and bold_font:
        pdf.add_font(font_family, "", str(reg_font))
        pdf.add_font(font_family, "B", str(bold_font))

    def t(val: str) -> str:
        return _sanitize_text(val, unicode_enabled)

    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()

    # Masthead Banner
    pdf.set_fill_color(15, 23, 42)
    pdf.rect(10, 10, 190, 26, style="F")
    pdf.set_xy(15, 14)
    pdf.set_font(font_family, "B", 15)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(0, 7, t(f"Analytical Report: {payload.dataset_name}"), new_x="LMARGIN", new_y="NEXT")

    pdf.set_x(15)
    pdf.set_font(font_family, "", 9)
    pdf.set_text_color(203, 213, 225)
    date_span = (
        f"  |  Span: {payload.profile.date_range['min'][:10]} to {payload.profile.date_range['max'][:10]}"
        if payload.profile.date_range
        else ""
    )
    meta_line = (
        f"Run: {payload.run_id}  |  Status: {payload.global_status.upper()}  |  "
        f"{payload.profile.row_count:,} rows x {payload.profile.column_count} cols  |  "
        f"Profiler: {payload.profile.engine_used}{date_span}"
    )
    pdf.cell(0, 6, t(meta_line), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(8)

    # 1. KPI Summary Table
    pdf.set_text_color(15, 23, 42)
    pdf.set_font(font_family, "B", 11)
    pdf.cell(0, 7, t("1. Key Performance Indicators"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)

    col_w = [58, 36, 58, 22, 16]
    headers = ["Metric", "Value", "Breakdown", "Engine", "Status"]
    pdf.set_fill_color(241, 245, 249)
    pdf.set_draw_color(203, 213, 225)
    pdf.set_font(font_family, "B", 8.5)
    for w, h in zip(col_w, headers):
        pdf.cell(w, 7, h, border=1, fill=True)
    pdf.ln()

    pdf.set_font(font_family, "", 8.5)
    for kpi in payload.kpis:
        row_vals = [
            t(kpi.label)[:36],
            t(kpi.formatted_value)[:22],
            t(kpi.delta or "-")[:36],
            kpi.engine,
            kpi.verification_status,
        ]
        for w, v in zip(col_w, row_vals):
            pdf.cell(w, 6.5, v, border=1)
        pdf.ln()
    pdf.ln(5)

    # 2. Analytical Synthesis
    pdf.set_font(font_family, "B", 11)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 7, t("2. Analytical Synthesis & Key Drivers"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)

    pdf.set_font(font_family, "", 9.5)
    pdf.set_text_color(30, 41, 59)
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(pdf.epw, 5.2, t(payload.insights.executive_summary), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    pdf.set_font(font_family, "B", 9.5)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 6, t("Quantified Key Drivers"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(font_family, "", 9)
    pdf.set_text_color(51, 65, 85)
    for driver in payload.insights.key_drivers:
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(pdf.epw, 4.8, t(f"- {driver}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    if payload.insights.caveats:
        pdf.set_font(font_family, "B", 9.5)
        pdf.set_text_color(15, 23, 42)
        pdf.cell(0, 6, t("Statistical Caveats & Data Quality"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font(font_family, "", 9)
        pdf.set_text_color(71, 85, 105)
        for cav in payload.insights.caveats:
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(pdf.epw, 4.8, t(f"- {cav}"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    # 3. Visualizations
    ok_charts = [c for c in payload.charts if c.status == "ok"]
    if ok_charts:
        pdf.add_page()
        pdf.set_font(font_family, "B", 11)
        pdf.set_text_color(15, 23, 42)
        pdf.cell(0, 7, t("3. Visualizations"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

        provided = chart_images or {}
        for idx, chart in enumerate(ok_charts):
            img_bytes = _decode_data_url(provided.get(chart.id, ""))
            if img_bytes is None:
                img_bytes = _render_chart_with_matplotlib(chart)
            if img_bytes is None:
                continue

            if pdf.get_y() > 185:
                pdf.add_page()

            pdf.set_font(font_family, "B", 9.5)
            pdf.set_text_color(15, 23, 42)
            pdf.cell(
                0,
                6,
                t(f"{idx + 1}. {chart.title}  [{chart.engine} | {chart.row_count:,} rows]"),
                new_x="LMARGIN",
                new_y="NEXT",
            )
            img_stream = io.BytesIO(img_bytes)
            pdf.image(img_stream, x=12, w=186)
            pdf.ln(4)

    # 4. Schema Profile & Correlations
    pdf.add_page()
    pdf.set_font(font_family, "B", 11)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 7, t("4. Schema Profile & Correlations"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)

    s_widths = [54, 22, 16, 22, 22, 34, 20]
    s_headers = ["Column", "Type", "Null %", "Median", "Std Dev", "P05 .. P95", "Outliers"]
    pdf.set_fill_color(241, 245, 249)
    pdf.set_font(font_family, "B", 8)
    for w, h in zip(s_widths, s_headers):
        pdf.cell(w, 6.5, h, border=1, fill=True)
    pdf.ln()

    pdf.set_font(font_family, "", 7.5)
    for col in payload.profile.columns[:25]:
        p_range = (
            f"{col.p05_val} .. {col.p95_val}"
            if col.p05_val is not None
            else (
                f"{str(col.min_val)[:9]}..{str(col.max_val)[:9]}"
                if col.min_val is not None
                else "-"
            )
        )
        vals = [
            t(col.name)[:30],
            col.semantic_type,
            f"{col.null_pct:.1f}%",
            str(col.median_val) if col.median_val is not None else "-",
            str(col.std_val) if col.std_val is not None else "-",
            t(p_range)[:22],
            f"{col.outlier_count}" if col.outlier_count else "0",
        ]
        for w, v in zip(s_widths, vals):
            pdf.cell(w, 6, v, border=1)
        pdf.ln()

    if payload.profile.top_correlations:
        pdf.ln(4)
        pdf.set_font(font_family, "B", 9.5)
        pdf.cell(0, 6, t("Top Pairwise Pearson Correlations"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font(font_family, "", 8.5)
        for pair in payload.profile.top_correlations[:8]:
            pdf.cell(
                0,
                5,
                t(f"- {pair.col_a} <-> {pair.col_b}: r = {pair.pearson_r:+.4f}"),
                new_x="LMARGIN",
                new_y="NEXT",
            )

    raw = pdf.output()
    return bytes(raw)
