#!/usr/bin/env python3
"""Render a 5-year Zero-Privacy stock trajectory plot from a GlassStreet Markdown report."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any


def extract_trajectory(markdown: str) -> dict[str, Any] | None:
    """Extract the `glass-street-trajectory` JSON block from a Markdown report."""
    patterns = [
        r"```json\s+glass-street-trajectory\s*\n(.*?)```",
        r"```glass-street-trajectory\s*\n(.*?)```",
        r"```json\s*\n(\{.*?\"points\".*?\})\s*```",
    ]
    for pattern in patterns:
        match = re.search(pattern, markdown, re.DOTALL | re.IGNORECASE)
        if not match:
            continue
        raw = match.group(1).strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and isinstance(data.get("points"), list) and len(data["points"]) >= 2:
            return data
    return None


def _verdict_color(verdict: str) -> tuple[str, str]:
    v = verdict.upper()
    if "LONG" in v:
        return "#10b981", "#064e3b"
    if "SHORT" in v:
        return "#f43f5e", "#4c0519"
    return "#f59e0b", "#451a03"


def _fmt_delta(value: float) -> str:
    pct = round(value - 100.0)
    sign = "+" if pct > 0 else ""
    return f"{sign}{pct}%"


def _deconflict_y(positions: list[tuple[str, float, str]], min_gap: float) -> list[tuple[str, float, float, str]]:
    """Push right-edge endpoint labels apart vertically so they never overlap."""
    ordered = sorted(positions, key=lambda item: item[1])
    placed: list[tuple[str, float, float, str]] = []
    for label, y_true, color in ordered:
        y_draw = y_true
        if placed and (y_draw - placed[-1][2]) < min_gap:
            y_draw = placed[-1][2] + min_gap
        placed.append((label, y_true, y_draw, color))
    return placed


def label_to_years(label: str, explicit_years: Any = None) -> float | None:
    """Convert a horizon label ('Today', 'Day 1', 'M3', 'Y2', ...) to numeric years."""
    if explicit_years is not None:
        try:
            return float(explicit_years)
        except (TypeError, ValueError):
            pass
    s = label.strip().lower()
    if s in ("today", "now", "t0", "t+0", "0"):
        return 0.0
    m = re.match(r"^(?:day|d)[\s+]*(\d+(?:\.\d+)?)$", s)
    if m:
        return float(m.group(1)) / 365.0
    m = re.match(r"^(?:week|wk|w)[\s+]*(\d+(?:\.\d+)?)$", s)
    if m:
        return float(m.group(1)) / 52.0
    m = re.match(r"^(?:month|mo|m)[\s+]*(\d+(?:\.\d+)?)$", s)
    if m:
        return float(m.group(1)) / 12.0
    m = re.match(r"^(?:year|yr|y)[\s+]*(\d+(?:\.\d+)?)$", s)
    if m:
        return float(m.group(1))
    return None


def render_plot(data: dict[str, Any], output_path: Path) -> Path:
    """Render the 5-year trajectory to PNG (via matplotlib) on a uniform linear time axis."""
    points = data["points"]
    labels = [str(p["label"]) for p in points]
    parsed_x = [label_to_years(str(p["label"]), p.get("years")) for p in points]
    if all(v is not None for v in parsed_x):
        x = [float(v) for v in parsed_x]  # type: ignore[arg-type]
        linear_time = True
    else:
        x = [float(i) for i in range(len(points))]
        linear_time = False

    zp = [float(p["zero_privacy"]) for p in points]
    low = [float(p.get("low", p["zero_privacy"])) for p in points]
    high = [float(p.get("high", p["zero_privacy"])) for p in points]
    zk = [float(p["zk_patch"]) for p in points] if all("zk_patch" in p and p["zk_patch"] is not None for p in points) else None
    base = [float(p["baseline"]) for p in points] if all("baseline" in p and p["baseline"] is not None for p in points) else None

    ticker = str(data.get("ticker", "STOCK")).upper()
    company = str(data.get("company", ticker))
    verdict = str(data.get("verdict", "NEUTRAL")).upper()
    main_color, badge_bg = _verdict_color(verdict)

    output_path.parent.mkdir(parents=True, exist_ok=True)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    bg_fig = "#0b0f17"
    bg_ax = "#111827"
    grid_color = "#1f2937"
    text_primary = "#f8fafc"
    text_muted = "#94a3b8"
    zk_color = "#38bdf8"
    base_color = "#64748b"

    fig, ax = plt.subplots(figsize=(11.2, 6.4), dpi=180)
    fig.patch.set_facecolor(bg_fig)
    ax.set_facecolor(bg_ax)

    # Compute y-axis bounds with breathing room for annotations.
    all_vals = zp + low + high + [100.0]
    if zk:
        all_vals += zk
    if base:
        all_vals += base
    y_min_raw = min(all_vals)
    y_max_raw = max(all_vals)
    span = max(y_max_raw - y_min_raw, 40.0)
    y_min = max(0.0, y_min_raw - span * 0.16)
    y_max = y_max_raw + span * 0.20

    # Grid & reference line.
    ax.grid(True, axis="y", color=grid_color, linewidth=0.8, linestyle="-", zorder=0)
    ax.grid(True, axis="x", color=grid_color, linewidth=0.5, linestyle=":", alpha=0.65, zorder=0)
    ax.axhline(100.0, color="#475569", linewidth=1.1, linestyle="--", alpha=0.85, zorder=1)
    x_span = max(x[-1] - x[0], 1.0)

    # Shaded uncertainty band for 0-privacy scenario.
    ax.fill_between(
        x,
        low,
        high,
        color=main_color,
        alpha=0.15,
        linewidth=0,
        label="0-Privacy Range (Low–High)",
        zorder=2,
    )

    # Status-quo baseline.
    if base:
        ax.plot(
            x,
            base,
            color=base_color,
            linewidth=1.6,
            linestyle=":",
            marker="o",
            markersize=3.2,
            label="Status-Quo Baseline",
            zorder=3,
        )

    # ZK-Patch counterfactual.
    if zk:
        ax.plot(
            x,
            zk,
            color=zk_color,
            linewidth=2.2,
            linestyle="--",
            marker="s",
            markersize=4.2,
            label="With Selective ZK Proofs",
            zorder=4,
        )

    # Main 0-privacy curve (subtle glow + sharp foreground).
    ax.plot(x, zp, color=main_color, linewidth=6.0, alpha=0.16, zorder=4)
    ax.plot(
        x,
        zp,
        color=main_color,
        linewidth=2.8,
        marker="o",
        markersize=5.6,
        markerfacecolor=bg_ax,
        markeredgewidth=2.1,
        markeredgecolor=main_color,
        label="Zero-Privacy Base Case",
        zorder=5,
    )

    # Inflection event annotations (up to 3, avoiding collisions with ZK/baseline curves).
    events = [(i, str(p["event"]).strip()) for i, p in enumerate(points) if p.get("event")]
    for idx_e, (pi, ev_text) in enumerate(events[:3]):
        xi = x[pi]
        yi = zp[pi]
        above = (idx_e % 2 == 0)
        # Prefer the side away from the ZK curve if it sits right above/below this point.
        if zk is not None:
            gap_above = zk[pi] - yi
            if 0 < gap_above < span * 0.25:
                above = False
            elif -span * 0.25 < gap_above < 0:
                above = True
        if yi > (y_min + (y_max - y_min) * 0.78):
            above = False
        elif yi < (y_min + (y_max - y_min) * 0.22):
            above = True
        offset_y = 26 if above else -30
        ha = "center"
        offset_x = 0
        if xi <= x[0] + x_span * 0.12:
            ha = "left"
            offset_x = 18
        elif xi >= x[-1] - x_span * 0.12:
            ha = "right"
            offset_x = -14
        ax.annotate(
            ev_text,
            xy=(xi, yi),
            xytext=(offset_x, offset_y),
            textcoords="offset points",
            ha=ha,
            va="bottom" if above else "top",
            fontsize=8.5,
            fontweight="semibold",
            color="#e2e8f0",
            bbox=dict(
                boxstyle="round,pad=0.32",
                facecolor="#1e293b",
                edgecolor=main_color,
                linewidth=0.9,
                alpha=0.95,
            ),
            arrowprops=dict(
                arrowstyle="-",
                color=main_color,
                linewidth=1.0,
                alpha=0.8,
            ),
            zorder=6,
        )

    # Right-margin Year-5 callouts (deconflicted vertically).
    end_x = x[-1]
    endpoints: list[tuple[str, float, str]] = [
        (f"0-Privacy  {zp[-1]:.0f} ({_fmt_delta(zp[-1])})", zp[-1], main_color)
    ]
    if zk:
        endpoints.append((f"ZK Patch  {zk[-1]:.0f} ({_fmt_delta(zk[-1])})", zk[-1], zk_color))
    if base:
        endpoints.append((f"Baseline  {base[-1]:.0f} ({_fmt_delta(base[-1])})", base[-1], "#94a3b8"))

    placed = _deconflict_y(endpoints, min_gap=(y_max - y_min) * 0.068)
    for label_text, y_true, y_draw, col in placed:
        ax.text(
            end_x + x_span * 0.032,
            y_draw,
            label_text,
            color=col,
            fontsize=9.2,
            fontweight="bold",
            va="center",
            ha="left",
            clip_on=False,
            zorder=7,
        )
        if abs(y_draw - y_true) > (y_max - y_min) * 0.01:
            ax.plot(
                [end_x + x_span * 0.008, end_x + x_span * 0.025],
                [y_true, y_draw],
                color=col,
                linewidth=0.8,
                alpha=0.65,
                clip_on=False,
            )

    # Axes styling (uniform linear time axis in years when horizons are parseable).
    ax.set_xlim(x[0] - x_span * 0.03, end_x + x_span * 0.025)
    ax.set_ylim(y_min, y_max)
    if linear_time:
        max_yr = max(1, int(round(end_x)))
        ticks = [float(yr) for yr in range(0, max_yr + 1)]
        tick_labels = ["Today" if yr == 0 else f"Year {yr}" for yr in range(0, max_yr + 1)]
        ax.set_xticks(ticks)
        ax.set_xticklabels(tick_labels, color=text_primary, fontsize=9.5, fontweight="medium")
    else:
        ax.set_xticks(x)
        ax.set_xticklabels(labels, color=text_primary, fontsize=9.5, fontweight="medium")
    ax.tick_params(axis="y", colors=text_muted, labelsize=9.2)
    ax.tick_params(axis="x", length=0, pad=8)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda val, _: f"{val:.0f}"))
    ax.set_ylabel("Indexed Equity Value  (Today = 100)", color=text_muted, fontsize=9.5, labelpad=10)

    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color("#334155")
        ax.spines[spine].set_linewidth(0.9)

    # Legend.
    leg = ax.legend(
        loc="upper left",
        frameon=True,
        facecolor="#0f172a",
        edgecolor="#334155",
        fontsize=8.5,
        labelcolor=text_primary,
        ncol=2,
    )
    leg.get_frame().set_alpha(0.92)

    # Title strip & verdict badge.
    fig.text(
        0.065,
        0.935,
        f"{company} ({ticker})",
        color=text_primary,
        fontsize=15.5,
        fontweight="bold",
        va="top",
    )
    fig.text(
        0.065,
        0.888,
        "5-Year Simulated Stock Trajectory Under the Zero-Privacy Scenario",
        color=text_muted,
        fontsize=10.0,
        va="top",
    )
    fig.text(
        0.955,
        0.928,
        f"  {verdict}  ",
        color=main_color,
        fontsize=10.5,
        fontweight="bold",
        va="top",
        ha="right",
        bbox=dict(
            boxstyle="round,pad=0.38",
            facecolor=badge_bg,
            edgecolor=main_color,
            linewidth=1.3,
        ),
    )

    fig.text(
        0.065,
        0.025,
        "GlassStreet · Zero-Privacy Mechanism-Design Simulation (Thought experiment — not financial advice)",
        color="#64748b",
        fontsize=8.0,
        va="bottom",
    )

    fig.subplots_adjust(left=0.075, right=0.77, top=0.825, bottom=0.115)
    fig.savefig(output_path, dpi=180, facecolor=bg_fig)
    plt.close(fig)
    return output_path


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) < 1:
        print("usage: plot_trajectory.py <report.md> [output.png]", file=sys.stderr)
        return 1
    report_path = Path(args[0]).expanduser().resolve()
    out_path = (
        Path(args[1]).expanduser().resolve()
        if len(args) >= 2
        else report_path.with_suffix(".png")
    )
    data = extract_trajectory(report_path.read_text(encoding="utf-8"))
    if not data:
        print(f"error: no glass-street-trajectory JSON block found in {report_path}", file=sys.stderr)
        return 1
    render_plot(data, out_path)
    print(out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
