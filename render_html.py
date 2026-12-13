#!/usr/bin/env python3
"""Render a self-contained, interactive dark-mode HTML report from a GlassStreet Markdown report."""

from __future__ import annotations

import base64
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

from plot_trajectory import extract_trajectory


def _verdict_palette(verdict: str) -> tuple[str, str, str]:
    v = verdict.upper()
    if "LONG" in v:
        return "#10b981", "rgba(16, 185, 129, 0.14)", "rgba(16, 185, 129, 0.45)"
    if "SHORT" in v:
        return "#f43f5e", "rgba(244, 63, 94, 0.14)", "rgba(244, 63, 94, 0.45)"
    return "#f59e0b", "rgba(245, 158, 11, 0.14)", "rgba(245, 158, 11, 0.45)"


def _format_inline(text: str) -> str:
    """Convert inline Markdown (links, code, bold, italic) to safe HTML."""
    # Preserve inline code first via placeholders.
    code_spans: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        code_spans.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00CODE{len(code_spans) - 1}\x00"

    text = re.sub(r"`([^`]+)`", _stash_code, text)

    # Preserve links.
    links: list[str] = []

    def _stash_link(m: re.Match[str]) -> str:
        label = html.escape(m.group(1))
        url = html.escape(m.group(2), quote=True)
        links.append(f'<a href="{url}" target="_blank" rel="noopener noreferrer">{label}</a>')
        return f"\x00LINK{len(links) - 1}\x00"

    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", _stash_link, text)

    escaped = html.escape(text)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)

    for idx, snippet in enumerate(links):
        escaped = escaped.replace(f"\x00LINK{idx}\x00", snippet)
    for idx, snippet in enumerate(code_spans):
        escaped = escaped.replace(f"\x00CODE{idx}\x00", snippet)

    return escaped


def _parse_table(lines: list[str]) -> tuple[list[str], list[list[str]]]:
    def split_row(row: str) -> list[str]:
        row = row.strip()
        if row.startswith("|"):
            row = row[1:]
        if row.endswith("|"):
            row = row[:-1]
        return [c.strip() for c in row.split("|")]

    headers = split_row(lines[0])
    rows = [split_row(line) for line in lines[2:] if line.strip()]
    return headers, rows


def _render_score_bar(score_str: str) -> str:
    m = re.search(r"([+-]?\d+(?:\.\d+)?)", score_str)
    if not m:
        return html.escape(score_str)
    val = max(-5.0, min(5.0, float(m.group(1))))
    pct = abs(val) / 5.0 * 50.0
    if val > 0:
        color = "#10b981"
        bar_style = f"left: 50%; width: {pct:.1f}%; background: {color};"
        label = f"+{val:g}"
    elif val < 0:
        color = "#f43f5e"
        bar_style = f"left: {50.0 - pct:.1f}%; width: {pct:.1f}%; background: {color};"
        label = f"{val:g}"
    else:
        color = "#94a3b8"
        bar_style = "left: 49%; width: 2%; background: #64748b;"
        label = "0"

    return (
        '<div class="score-cell">'
        f'<span class="score-num" style="color:{color}">{label}</span>'
        '<div class="score-track">'
        '<div class="score-mid"></div>'
        f'<div class="score-fill" style="{bar_style}"></div>'
        "</div>"
        "</div>"
    )


def _render_table_html(headers: list[str], rows: list[list[str]]) -> str:
    is_scorecard = len(headers) == 3 and "score" in headers[1].lower()
    thead = "".join(f"<th>{_format_inline(h)}</th>" for h in headers)
    body_rows: list[str] = []
    for row in rows:
        cells: list[str] = []
        for idx, cell in enumerate(row):
            if is_scorecard and idx == 1:
                cells.append(f"<td>{_render_score_bar(cell)}</td>")
            else:
                cells.append(f"<td>{_format_inline(cell)}</td>")
        body_rows.append(f"<tr>{''.join(cells)}</tr>")
    cls = "data-table scorecard-table" if is_scorecard else "data-table"
    return f'<div class="table-wrap"><table class="{cls}"><thead><tr>{thead}</tr></thead><tbody>{"".join(body_rows)}</tbody></table></div>'


def _extract_header_meta(markdown: str) -> tuple[str, dict[str, str], str]:
    """Extract H1 title and top KPI metric table, returning (title, metrics, remaining_md)."""
    lines = markdown.splitlines()
    title = "GlassStreet Report"
    start_idx = 0
    for i, line in enumerate(lines):
        if line.startswith("# "):
            title = line[2:].strip()
            start_idx = i + 1
            break

    # Skip blank lines and any embedded markdown image right after H1.
    i = start_idx
    while i < len(lines) and (not lines[i].strip() or lines[i].strip().startswith("![")):
        i += 1

    metrics: dict[str, str] = {}
    if i + 2 < len(lines) and lines[i].lstrip().startswith("|") and re.match(r"^\s*\|[\s:\-|]+\|\s*$", lines[i + 1]):
        j = i + 2
        while j < len(lines) and lines[j].lstrip().startswith("|"):
            j += 1
        headers, rows = _parse_table(lines[i:j])
        if len(headers) == 2 and "metric" in headers[0].lower():
            for r in rows:
                if len(r) >= 2:
                    key = re.sub(r"\*+", "", r[0]).strip()
                    val = re.sub(r"`|\*+", "", r[1]).strip()
                    metrics[key] = val
            remaining = "\n".join(lines[j:])
            return title, metrics, remaining

    return title, metrics, "\n".join(lines[start_idx:])


def _markdown_to_sections_html(md_body: str) -> str:
    """Convert remaining Markdown sections into clean card-grouped HTML."""
    # Remove the raw trajectory JSON section (we render it interactively + in a collapsible drawer).
    md_body = re.sub(
        r"\n##\s+5-Year Trajectory Data.*$",
        "",
        md_body,
        flags=re.DOTALL | re.IGNORECASE,
    )
    # Also strip any standalone trajectory json fenced blocks if heading differed.
    md_body = re.sub(
        r"```json\s+glass-street-trajectory\s*\n.*?```",
        "",
        md_body,
        flags=re.DOTALL | re.IGNORECASE,
    )

    lines = md_body.splitlines()
    sections: list[tuple[str | None, list[str]]] = []
    cur_heading: str | None = None
    cur_lines: list[str] = []

    for line in lines:
        if line.startswith("## "):
            if cur_heading is not None or any(l.strip() for l in cur_lines):
                sections.append((cur_heading, cur_lines))
            cur_heading = line[3:].strip()
            cur_lines = []
        else:
            cur_lines.append(line)
    if cur_heading is not None or any(l.strip() for l in cur_lines):
        sections.append((cur_heading, cur_lines))

    html_cards: list[str] = []
    for heading, sec_lines in sections:
        inner = _render_blocks(sec_lines)
        if not inner.strip():
            continue
        is_thesis = heading is not None and heading.strip().lower() == "one-line thesis"
        card_cls = "card thesis-card" if is_thesis else "card"
        head_html = f"<h2>{html.escape(heading)}</h2>" if heading else ""
        html_cards.append(f'<section class="{card_cls}">{head_html}{inner}</section>')
    return "\n".join(html_cards)


def _render_blocks(lines: list[str]) -> str:
    out: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped == "---":
            i += 1
            continue

        # Embedded markdown image (skip if already shown via chart)
        if stripped.startswith("!["):
            i += 1
            continue

        # Fenced code block
        if stripped.startswith("```"):
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
            continue

        # H3 heading
        if stripped.startswith("### "):
            out.append(f"<h3>{_format_inline(stripped[4:].strip())}</h3>")
            i += 1
            continue

        # Blockquote
        if stripped.startswith(">"):
            bq_lines: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                bq_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append(f"<blockquote>{_format_inline(' '.join(bq_lines))}</blockquote>")
            continue

        # Table
        if stripped.startswith("|") and i + 1 < n and re.match(r"^\s*\|[\s:\-|]+\|\s*$", lines[i + 1]):
            j = i + 2
            while j < n and lines[j].strip().startswith("|"):
                j += 1
            headers, rows = _parse_table(lines[i:j])
            out.append(_render_table_html(headers, rows))
            i = j
            continue

        # Unordered list
        if re.match(r"^[-*]\s+", stripped):
            items: list[str] = []
            while i < n and re.match(r"^\s*[-*]\s+", lines[i]):
                item_text = re.sub(r"^\s*[-*]\s+", "", lines[i]).strip()
                items.append(f"<li>{_format_inline(item_text)}</li>")
                i += 1
            out.append(f"<ul>{''.join(items)}</ul>")
            continue

        # Ordered list
        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                item_text = re.sub(r"^\s*\d+\.\s+", "", lines[i]).strip()
                items.append(f"<li>{_format_inline(item_text)}</li>")
                i += 1
            out.append(f"<ol>{''.join(items)}</ol>")
            continue

        # Paragraph
        para_lines: list[str] = [stripped]
        i += 1
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith(("#", ">", "|", "```", "![", "---"))
            and not re.match(r"^\s*([-*]|\d+\.)\s+", lines[i])
        ):
            para_lines.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_format_inline(' '.join(para_lines))}</p>")

    return "\n".join(out)


def render_html_report(
    markdown: str,
    output_path: Path,
    *,
    png_path: Path | None = None,
) -> Path:
    """Render a standalone interactive HTML report from a GlassStreet Markdown string."""
    title, metrics, remaining_md = _extract_header_meta(markdown)
    trajectory = extract_trajectory(markdown)

    verdict = metrics.get("Verdict") or (str(trajectory.get("verdict")) if trajectory else "NEUTRAL")
    accent, badge_bg, badge_border = _verdict_palette(verdict)

    # Build KPI grid from header table.
    kpi_order = [
        "Day-1 Shock",
        "Year-1 Transition",
        "Year-5 Equilibrium",
        "ZK-Patch Counterfactual (Yr 5)",
        "Confidence",
        "Primary Moat Type",
    ]
    kpi_items: list[tuple[str, str]] = []
    for k in kpi_order:
        if k in metrics:
            kpi_items.append((k, metrics[k]))
    for k, v in metrics.items():
        if k != "Verdict" and k not in kpi_order:
            kpi_items.append((k, v))

    kpi_html_parts: list[str] = []
    for label, val in kpi_items:
        val_cls = "kpi-value"
        if label in ("Day-1 Shock", "Year-1 Transition", "Year-5 Equilibrium"):
            if val.strip().startswith("+"):
                val_cls += " pos"
            elif val.strip().startswith("-"):
                val_cls += " neg"
        elif "ZK" in label:
            val_cls += " zk"
        card_cls = "kpi-card kpi-wide" if (label == "Primary Moat Type" or len(val) > 36) else "kpi-card"
        kpi_html_parts.append(
            f'<div class="{card_cls}">'
            f'<div class="kpi-label">{html.escape(label)}</div>'
            f'<div class="{val_cls}">{html.escape(val)}</div>'
            f"</div>"
        )
    kpi_grid_html = f'<div class="kpi-grid">{"".join(kpi_html_parts)}</div>' if kpi_html_parts else ""

    # Chart section: interactive SVG/JS chart when trajectory exists, with embedded PNG fallback/download.
    png_data_uri = ""
    if png_path and png_path.is_file():
        b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")
        png_data_uri = f"data:image/png;base64,{b64}"

    if trajectory is not None:
        traj_json_safe = json.dumps(trajectory).replace("</", "<\\/")
        png_btn = (
            f'<a class="btn-subtle" href="{png_data_uri}" download="{html.escape(output_path.stem)}.png">Download PNG</a>'
            if png_data_uri
            else ""
        )
        chart_section = f"""
        <section class="card chart-card">
          <div class="chart-header">
            <div>
              <h2>5-Year Simulated Stock Trajectory</h2>
              <p class="chart-sub">Indexed equity value (Today = 100) &middot; Hover any horizon for exact values</p>
            </div>
            <div class="chart-controls">
              <button class="toggle-btn active" data-series="band">Uncertainty Band</button>
              <button class="toggle-btn active" data-series="zk">ZK Patch</button>
              <button class="toggle-btn active" data-series="baseline">Baseline</button>
              {png_btn}
            </div>
          </div>
          <div class="chart-stage" id="chart-stage">
            <svg id="trajectory-svg" viewBox="0 0 960 440" role="img" aria-label="5-Year Zero-Privacy Stock Trajectory"></svg>
            <div class="tooltip" id="chart-tooltip" hidden></div>
          </div>
          <details class="raw-json">
            <summary>Raw 5-Year Trajectory JSON</summary>
            <pre><code>{html.escape(json.dumps(trajectory, indent=2))}</code></pre>
          </details>
        </section>
        <script>
        const TRAJECTORY = {traj_json_safe};
        const MAIN_COLOR = {json.dumps(accent)};
        </script>
        """
    elif png_data_uri:
        chart_section = f"""
        <section class="card chart-card">
          <h2>5-Year Simulated Stock Trajectory</h2>
          <img class="static-chart" src="{png_data_uri}" alt="5-Year Zero-Privacy Stock Trajectory" />
        </section>
        <script>const TRAJECTORY = null; const MAIN_COLOR = {json.dumps(accent)};</script>
        """
    else:
        chart_section = f"<script>const TRAJECTORY = null; const MAIN_COLOR = {json.dumps(accent)};</script>"

    body_sections_html = _markdown_to_sections_html(remaining_md)
    clean_title = re.sub(r"^GlassStreet Report:\s*", "", title).strip()

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>
    :root {{
      --bg: #070b12;
      --surface: #0f1623;
      --surface-2: #151e30;
      --border: #22304a;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: {accent};
      --badge-bg: {badge_bg};
      --badge-border: {badge_border};
      --zk: #38bdf8;
      --pos: #10b981;
      --neg: #f43f5e;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: radial-gradient(circle at top right, #111c33 0%, var(--bg) 52%);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
      line-height: 1.6;
      -webkit-font-smoothing: antialiased;
    }}
    .wrap {{
      max-width: 1060px;
      margin: 0 auto;
      padding: 36px 24px 64px;
    }}
    .hero {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 20px;
      flex-wrap: wrap;
      margin-bottom: 24px;
    }}
    .eyebrow {{
      font-size: 12px;
      letter-spacing: 0.14em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 6px;
      font-weight: 600;
    }}
    h1 {{
      margin: 0;
      font-size: clamp(26px, 4vw, 38px);
      line-height: 1.15;
      letter-spacing: -0.02em;
    }}
    .verdict-badge {{
      padding: 10px 20px;
      border-radius: 999px;
      font-size: 14px;
      font-weight: 800;
      letter-spacing: 0.08em;
      color: var(--accent);
      background: var(--badge-bg);
      border: 1.5px solid var(--badge-border);
      white-space: nowrap;
      align-self: center;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(165px, 1fr));
      gap: 12px;
      margin-bottom: 22px;
    }}
    .kpi-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px 16px;
    }}
    .kpi-card.kpi-wide {{
      grid-column: 1 / -1;
    }}
    .kpi-label {{
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--muted);
      margin-bottom: 4px;
      font-weight: 600;
    }}
    .kpi-value {{
      font-size: 16px;
      font-weight: 700;
      color: var(--text);
    }}
    .kpi-value.pos {{ color: var(--pos); }}
    .kpi-value.neg {{ color: var(--neg); }}
    .kpi-value.zk {{ color: var(--zk); }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 22px 26px;
      margin-bottom: 18px;
      box-shadow: 0 10px 30px rgba(0, 0, 0, 0.28);
    }}
    .thesis-card {{
      border-left: 4px solid var(--accent);
      background: linear-gradient(90deg, var(--badge-bg) 0%, var(--surface) 45%);
    }}
    .card h2 {{
      margin: 0 0 14px;
      font-size: 18px;
      letter-spacing: -0.01em;
      color: #f8fafc;
    }}
    .card h3 {{
      margin: 18px 0 8px;
      font-size: 15px;
      color: #cbd5e1;
    }}
    p {{ margin: 0 0 12px; color: #cbd5e1; }}
    p:last-child {{ margin-bottom: 0; }}
    blockquote {{
      margin: 0;
      font-size: 17px;
      font-weight: 500;
      color: #f8fafc;
      line-height: 1.5;
    }}
    ul, ol {{
      margin: 0 0 8px;
      padding-left: 22px;
      color: #cbd5e1;
    }}
    li {{ margin-bottom: 8px; }}
    li strong {{ color: #f8fafc; }}
    a {{ color: var(--zk); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.88em;
      background: var(--surface-2);
      padding: 2px 6px;
      border-radius: 5px;
      color: #e2e8f0;
    }}
    pre {{
      background: #090e17;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px;
      overflow-x: auto;
      font-size: 12.5px;
    }}
    pre code {{ background: transparent; padding: 0; }}
    .table-wrap {{ overflow-x: auto; }}
    .data-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 14px;
    }}
    .data-table th {{
      text-align: left;
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      color: var(--muted);
      font-size: 12px;
      text-transform: uppercase;
      letter-spacing: 0.06em;
    }}
    .data-table td {{
      padding: 11px 12px;
      border-bottom: 1px solid rgba(34, 48, 74, 0.55);
      vertical-align: top;
      color: #cbd5e1;
    }}
    .data-table tr:last-child td {{ border-bottom: none; }}
    .scorecard-table td:first-child {{
      font-weight: 600;
      color: #f8fafc;
      width: 28%;
    }}
    .scorecard-table td:nth-child(2) {{ width: 17%; }}
    .score-cell {{
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 125px;
    }}
    .score-num {{
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-weight: 700;
      width: 28px;
      text-align: right;
      font-size: 13.5px;
    }}
    .score-track {{
      position: relative;
      flex: 1;
      height: 8px;
      background: #1e293b;
      border-radius: 999px;
      overflow: hidden;
    }}
    .score-mid {{
      position: absolute;
      left: 50%;
      top: 0;
      bottom: 0;
      width: 1px;
      background: #64748b;
    }}
    .score-fill {{
      position: absolute;
      top: 0;
      bottom: 0;
      border-radius: 999px;
    }}
    .chart-header {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 16px;
      flex-wrap: wrap;
      margin-bottom: 14px;
    }}
    .chart-header h2 {{ margin-bottom: 2px; }}
    .chart-sub {{ font-size: 13px; color: var(--muted); margin: 0; }}
    .chart-controls {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      align-items: center;
    }}
    .toggle-btn, .btn-subtle {{
      appearance: none;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }}
    .toggle-btn.active {{
      color: #f8fafc;
      border-color: #475569;
      background: #1e293b;
    }}
    .toggle-btn:hover, .btn-subtle:hover {{
      border-color: #64748b;
      color: #f8fafc;
      text-decoration: none;
    }}
    .chart-stage {{
      position: relative;
      width: 100%;
    }}
    #trajectory-svg {{
      width: 100%;
      height: auto;
      display: block;
      border-radius: 10px;
      background: #0b111d;
      border: 1px solid rgba(34, 48, 74, 0.7);
    }}
    .tooltip {{
      position: absolute;
      pointer-events: none;
      background: rgba(15, 23, 42, 0.96);
      border: 1px solid #334155;
      border-radius: 10px;
      padding: 10px 13px;
      font-size: 12.5px;
      color: #f8fafc;
      box-shadow: 0 12px 28px rgba(0, 0, 0, 0.45);
      min-width: 190px;
      z-index: 10;
    }}
    .tooltip .tt-title {{
      font-weight: 700;
      margin-bottom: 6px;
      color: #f8fafc;
      border-bottom: 1px solid #1e293b;
      padding-bottom: 4px;
    }}
    .tooltip .tt-row {{
      display: flex;
      justify-content: space-between;
      gap: 14px;
      margin: 3px 0;
    }}
    .tooltip .tt-event {{
      margin-top: 6px;
      padding-top: 5px;
      border-top: 1px solid #1e293b;
      color: #e2e8f0;
      font-style: italic;
    }}
    .static-chart {{
      width: 100%;
      border-radius: 10px;
      display: block;
    }}
    .raw-json {{
      margin-top: 14px;
      font-size: 13px;
      color: var(--muted);
    }}
    .raw-json summary {{
      cursor: pointer;
      user-select: none;
    }}
    footer {{
      margin-top: 28px;
      text-align: center;
      font-size: 12px;
      color: #64748b;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <div>
        <div class="eyebrow">GlassStreet &middot; Zero-Privacy Equity Research</div>
        <h1>{html.escape(clean_title)}</h1>
      </div>
      <div class="verdict-badge">{html.escape(verdict)}</div>
    </header>

    {kpi_grid_html}
    {chart_section}
    {body_sections_html}

    <footer>
      GlassStreet &middot; Zero-Privacy Mechanism-Design Simulation (Thought experiment &mdash; not financial advice)
    </footer>
  </div>

  <script>
  (function() {{
    if (!TRAJECTORY || !Array.isArray(TRAJECTORY.points) || TRAJECTORY.points.length < 2) return;
    const svg = document.getElementById("trajectory-svg");
    const stage = document.getElementById("chart-stage");
    const tooltip = document.getElementById("chart-tooltip");
    const pts = TRAJECTORY.points;
    const state = {{ band: true, zk: true, baseline: true }};

    const W = 960, H = 440;
    const pad = {{ left: 62, right: 175, top: 44, bottom: 52 }};
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    function fmtDelta(v) {{
      const d = Math.round(v - 100);
      return (d > 0 ? "+" : "") + d + "%";
    }}

    function el(tag, attrs = {{}}, text = null) {{
      const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
      if (text !== null) node.textContent = text;
      return node;
    }}

    function labelToYears(p, idx) {{
      if (p.years != null && !Number.isNaN(Number(p.years))) return Number(p.years);
      const s = String(p.label || "").trim().toLowerCase();
      if (["today", "now", "t0", "t+0", "0"].includes(s)) return 0;
      let m = s.match(/^(?:day|d)[\\s+]*(\\d+(?:\\.\\d+)?)$/);
      if (m) return Number(m[1]) / 365;
      m = s.match(/^(?:week|wk|w)[\\s+]*(\\d+(?:\\.\\d+)?)$/);
      if (m) return Number(m[1]) / 52;
      m = s.match(/^(?:month|mo|m)[\\s+]*(\\d+(?:\\.\\d+)?)$/);
      if (m) return Number(m[1]) / 12;
      m = s.match(/^(?:year|yr|y)[\\s+]*(\\d+(?:\\.\\d+)?)$/);
      if (m) return Number(m[1]);
      return null;
    }}

    const parsedYears = pts.map((p, i) => labelToYears(p, i));
    const useLinearTime = parsedYears.every(v => v !== null);
    const xVals = useLinearTime ? parsedYears : pts.map((_, i) => i);
    const xMin = xVals[0];
    const xMax = xVals[xVals.length - 1];
    const xSpan = Math.max(xMax - xMin, 1);

    function draw() {{
      while (svg.firstChild) svg.removeChild(svg.firstChild);

      const vals = [100];
      pts.forEach(p => {{
        vals.push(p.zero_privacy);
        if (state.band) vals.push(p.low ?? p.zero_privacy, p.high ?? p.zero_privacy);
        if (state.zk && p.zk_patch != null) vals.push(p.zk_patch);
        if (state.baseline && p.baseline != null) vals.push(p.baseline);
      }});
      const rawMin = Math.min(...vals);
      const rawMax = Math.max(...vals);
      const span = Math.max(rawMax - rawMin, 40);
      const yMin = Math.max(0, rawMin - span * 0.16);
      const yMax = rawMax + span * 0.2;

      const xPosVal = xv => pad.left + ((xv - xMin) / xSpan) * plotW;
      const xPos = i => xPosVal(xVals[i]);
      const yPos = v => pad.top + ((yMax - v) / (yMax - yMin)) * plotH;

      // Grid lines
      const ticks = 5;
      for (let t = 0; t <= ticks; t++) {{
        const v = yMin + (t / ticks) * (yMax - yMin);
        const y = yPos(v);
        svg.appendChild(el("line", {{ x1: pad.left, x2: W - pad.right, y1: y, y2: y, stroke: "#1e293b", "stroke-width": 1 }}));
        svg.appendChild(el("text", {{ x: pad.left - 10, y: y + 4, fill: "#94a3b8", "font-size": 11, "text-anchor": "end" }}, Math.round(v)));
      }}

      // Today = 100 reference line
      const y100 = yPos(100);
      svg.appendChild(el("line", {{ x1: pad.left, x2: W - pad.right, y1: y100, y2: y100, stroke: "#475569", "stroke-width": 1.2, "stroke-dasharray": "5 5" }}));

      // Uniform X-axis ticks (Today, Year 1 .. Year 5)
      if (useLinearTime) {{
        const maxYr = Math.max(1, Math.round(xMax));
        for (let yr = 0; yr <= maxYr; yr++) {{
          const x = xPosVal(yr);
          svg.appendChild(el("line", {{ x1: x, x2: x, y1: pad.top, y2: H - pad.bottom, stroke: "#172033", "stroke-width": 1, "stroke-dasharray": "2 4" }}));
          svg.appendChild(el("text", {{ x, y: H - pad.bottom + 24, fill: "#e2e8f0", "font-size": 12, "font-weight": 600, "text-anchor": "middle" }}, yr === 0 ? "Today" : `Year ${{yr}}`));
        }}
      }} else {{
        pts.forEach((p, i) => {{
          const x = xPos(i);
          svg.appendChild(el("line", {{ x1: x, x2: x, y1: pad.top, y2: H - pad.bottom, stroke: "#172033", "stroke-width": 1, "stroke-dasharray": "2 4" }}));
          svg.appendChild(el("text", {{ x, y: H - pad.bottom + 24, fill: "#e2e8f0", "font-size": 12, "font-weight": 600, "text-anchor": "middle" }}, p.label));
        }});
      }}

      // Uncertainty band
      if (state.band) {{
        const upper = pts.map((p, i) => `${{xPos(i)}},${{yPos(p.high ?? p.zero_privacy)}}`).join(" ");
        const lower = pts.slice().reverse().map((p, ri) => `${{xPos(pts.length - 1 - ri)}},${{yPos(p.low ?? p.zero_privacy)}}`).join(" ");
        svg.appendChild(el("polygon", {{ points: `${{upper}} ${{lower}}`, fill: MAIN_COLOR, "fill-opacity": 0.16 }}));
      }}

      // Baseline
      if (state.baseline && pts.every(p => p.baseline != null)) {{
        const d = pts.map((p, i) => `${{i === 0 ? "M" : "L"}}${{xPos(i)}} ${{yPos(p.baseline)}}`).join(" ");
        svg.appendChild(el("path", {{ d, fill: "none", stroke: "#64748b", "stroke-width": 1.8, "stroke-dasharray": "3 5" }}));
        pts.forEach((p, i) => svg.appendChild(el("circle", {{ cx: xPos(i), cy: yPos(p.baseline), r: 3, fill: "#64748b" }})));
      }}

      // ZK Patch
      if (state.zk && pts.every(p => p.zk_patch != null)) {{
        const d = pts.map((p, i) => `${{i === 0 ? "M" : "L"}}${{xPos(i)}} ${{yPos(p.zk_patch)}}`).join(" ");
        svg.appendChild(el("path", {{ d, fill: "none", stroke: "#38bdf8", "stroke-width": 2.4, "stroke-dasharray": "8 5" }}));
        pts.forEach((p, i) => svg.appendChild(el("rect", {{ x: xPos(i) - 3.5, y: yPos(p.zk_patch) - 3.5, width: 7, height: 7, rx: 1.5, fill: "#38bdf8" }})));
      }}

      // Main 0-Privacy curve
      const dMain = pts.map((p, i) => `${{i === 0 ? "M" : "L"}}${{xPos(i)}} ${{yPos(p.zero_privacy)}}`).join(" ");
      svg.appendChild(el("path", {{ d: dMain, fill: "none", stroke: MAIN_COLOR, "stroke-width": 7, "stroke-opacity": 0.16 }}));
      svg.appendChild(el("path", {{ d: dMain, fill: "none", stroke: MAIN_COLOR, "stroke-width": 3 }}));
      pts.forEach((p, i) => {{
        svg.appendChild(el("circle", {{ cx: xPos(i), cy: yPos(p.zero_privacy), r: 4.5, fill: "#0b111d", stroke: MAIN_COLOR, "stroke-width": 2.2 }}));
      }});

      // Milestone annotations (up to 3)
      const events = pts.map((p, i) => ({{ i, p }})).filter(x => x.p.event).slice(0, 3);
      events.forEach((item, idx) => {{
        const xi = xPos(item.i);
        const yi = yPos(item.p.zero_privacy);
        let above = idx % 2 === 0;
        if (state.zk && item.p.zk_patch != null) {{
          const gapAbove = item.p.zk_patch - item.p.zero_privacy;
          if (gapAbove > 0 && gapAbove < span * 0.25) above = false;
          else if (gapAbove < 0 && gapAbove > -span * 0.25) above = true;
        }}
        if (yi < pad.top + 55) above = false;
        if (yi > H - pad.bottom - 55) above = true;
        const labelY = above ? yi - 30 : yi + 34;
        const text = String(item.p.event);
        const boxW = Math.max(92, text.length * 7.2 + 18);
        const preferX = xi < pad.left + 35 ? pad.left + 16 : xi - boxW / 2;
        const boxX = Math.max(pad.left + 8, Math.min(W - pad.right - boxW - 4, preferX));
        svg.appendChild(el("line", {{ x1: xi, x2: boxX + boxW / 2, y1: yi + (above ? -6 : 6), y2: labelY + (above ? 10 : -14), stroke: MAIN_COLOR, "stroke-width": 1.1, "stroke-opacity": 0.85 }}));
        svg.appendChild(el("rect", {{ x: boxX, y: labelY - 14, width: boxW, height: 24, rx: 6, fill: "#1e293b", stroke: MAIN_COLOR, "stroke-width": 1 }}));
        svg.appendChild(el("text", {{ x: boxX + boxW / 2, y: labelY + 2, fill: "#f1f5f9", "font-size": 11, "font-weight": 600, "text-anchor": "middle" }}, text));
      }});

      // Right-margin endpoint labels (deconflicted)
      const last = pts[pts.length - 1];
      const ends = [
        {{ text: `0-Privacy ${{Math.round(last.zero_privacy)}} (${{fmtDelta(last.zero_privacy)}})`, y: yPos(last.zero_privacy), color: MAIN_COLOR }},
      ];
      if (state.zk && last.zk_patch != null) {{
        ends.push({{ text: `ZK Patch ${{Math.round(last.zk_patch)}} (${{fmtDelta(last.zk_patch)}})`, y: yPos(last.zk_patch), color: "#38bdf8" }});
      }}
      if (state.baseline && last.baseline != null) {{
        ends.push({{ text: `Baseline ${{Math.round(last.baseline)}} (${{fmtDelta(last.baseline)}})`, y: yPos(last.baseline), color: "#94a3b8" }});
      }}
      ends.sort((a, b) => a.y - b.y);
      for (let k = 1; k < ends.length; k++) {{
        if (ends[k].y - ends[k - 1].y < 22) ends[k].y = ends[k - 1].y + 22;
      }}
      ends.forEach(item => {{
        svg.appendChild(el("text", {{ x: W - pad.right + 14, y: item.y + 4, fill: item.color, "font-size": 12.5, "font-weight": 700 }}, item.text));
      }});

      // Interactive hover overlay using Voronoi x-intervals
      const hoverLine = el("line", {{ x1: 0, x2: 0, y1: pad.top, y2: H - pad.bottom, stroke: "#64748b", "stroke-width": 1, "stroke-dasharray": "3 3", visibility: "hidden" }});
      svg.appendChild(hoverLine);

      const xs = pts.map((_, i) => xPos(i));
      pts.forEach((p, i) => {{
        const cx = xs[i];
        const leftEdge = i === 0 ? pad.left - 14 : (xs[i - 1] + cx) / 2;
        const rightEdge = i === pts.length - 1 ? W - pad.right + 14 : (cx + xs[i + 1]) / 2;
        const hit = el("rect", {{
          x: leftEdge,
          y: pad.top,
          width: Math.max(4, rightEdge - leftEdge),
          height: plotH,
          fill: "transparent",
          style: "cursor: crosshair;",
        }});
        hit.addEventListener("mouseenter", () => {{
          hoverLine.setAttribute("x1", cx);
          hoverLine.setAttribute("x2", cx);
          hoverLine.setAttribute("visibility", "visible");
          let rows = `<div class="tt-row"><span style="color:${{MAIN_COLOR}}">Zero-Privacy</span><strong>${{Math.round(p.zero_privacy)}} (${{fmtDelta(p.zero_privacy)}})</strong></div>`;
          if (state.band && p.low != null && p.high != null) {{
            rows += `<div class="tt-row"><span style="color:#94a3b8">Range</span><span>${{Math.round(p.low)}} &ndash; ${{Math.round(p.high)}}</span></div>`;
          }}
          if (state.zk && p.zk_patch != null) {{
            rows += `<div class="tt-row"><span style="color:#38bdf8">ZK Patch</span><strong>${{Math.round(p.zk_patch)}} (${{fmtDelta(p.zk_patch)}})</strong></div>`;
          }}
          if (state.baseline && p.baseline != null) {{
            rows += `<div class="tt-row"><span style="color:#94a3b8">Baseline</span><span>${{Math.round(p.baseline)}} (${{fmtDelta(p.baseline)}})</span></div>`;
          }}
          if (p.event) {{
            rows += `<div class="tt-event">${{p.event}}</div>`;
          }}
          tooltip.innerHTML = `<div class="tt-title">${{p.label}}</div>` + rows;
          tooltip.hidden = false;
          const rect = svg.getBoundingClientRect();
          const leftPx = (cx / W) * rect.width;
          const flip = leftPx > rect.width * 0.62;
          tooltip.style.left = flip ? `${{leftPx - tooltip.offsetWidth - 14}}px` : `${{leftPx + 14}}px`;
          tooltip.style.top = "16px";
        }});
        svg.appendChild(hit);
      }});

      stage.onmouseleave = () => {{
        hoverLine.setAttribute("visibility", "hidden");
        tooltip.hidden = true;
      }};
    }}

    document.querySelectorAll(".toggle-btn").forEach(btn => {{
      btn.addEventListener("click", () => {{
        const key = btn.dataset.series;
        state[key] = !state[key];
        btn.classList.toggle("active", state[key]);
        draw();
      }});
    }});

    draw();
  }})();
  </script>
</body>
</html>
"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(page, encoding="utf-8")
    return output_path


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) < 1:
        print("usage: render_html.py <report.md> [output.html]", file=sys.stderr)
        return 1
    report_path = Path(args[0]).expanduser().resolve()
    out_path = (
        Path(args[1]).expanduser().resolve()
        if len(args) >= 2
        else report_path.with_suffix(".html")
    )
    png_candidate = report_path.with_suffix(".png")
    render_html_report(
        report_path.read_text(encoding="utf-8"),
        out_path,
        png_path=png_candidate if png_candidate.is_file() else None,
    )
    print(out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
