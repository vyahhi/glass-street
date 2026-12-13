#!/usr/bin/env python3
"""Render a self-contained, interactive dark-mode HTML report from a Glass Street Markdown report."""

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
        return "#10b981", "rgba(16, 185, 129, 0.13)", "rgba(16, 185, 129, 0.48)"
    if "SHORT" in v:
        return "#f43f5e", "rgba(244, 63, 94, 0.13)", "rgba(244, 63, 94, 0.48)"
    return "#f59e0b", "rgba(245, 158, 11, 0.13)", "rgba(245, 158, 11, 0.48)"


def _format_inline(text: str) -> str:
    """Convert inline Markdown (links, code, bold, italic) to safe HTML."""
    code_spans: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        code_spans.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00CODE{len(code_spans) - 1}\x00"

    text = re.sub(r"`([^`]+)`", _stash_code, text)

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
    clean = score_str.replace("\u2212", "-").replace("\u2013", "-")
    m = re.search(r"([+-]?\d+(?:\.\d+)?)", clean)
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


def _normalize_metric_key(raw: str) -> str:
    low = raw.strip().lower()
    mapping = {
        "verdict": "Verdict",
        "day-1 shock": "Day-1 Shock",
        "year-1": "Year-1",
        "year-1 transition": "Year-1",
        "year-5": "Year-5",
        "year-5 equilibrium": "Year-5",
        "zk patch (yr 5)": "With ZK (Yr 5)",
        "with zk (yr 5)": "With ZK (Yr 5)",
        "zk-patch counterfactual (yr 5)": "With ZK (Yr 5)",
        "confidence": "Confidence",
        "primary moat": "Primary Moat",
        "primary moat type": "Primary Moat",
    }
    return mapping.get(low, raw.strip())


def _split_document(markdown: str) -> tuple[str, str | None, dict[str, str], list[tuple[str, list[str]]]]:
    """Parse report into (title, one_line_thesis, normalized_metrics, ordered_h2_sections)."""
    # Strip raw trajectory section before parsing prose sections.
    cleaned = re.sub(
        r"\n##\s+5-Year Trajectory Data.*$",
        "",
        markdown,
        flags=re.DOTALL | re.IGNORECASE,
    )
    cleaned = re.sub(
        r"```json\s+glass-street-trajectory\s*\n.*?```",
        "",
        cleaned,
        flags=re.DOTALL | re.IGNORECASE,
    )

    lines = cleaned.splitlines()
    title = "Glass Street Report"
    metrics: dict[str, str] = {}
    sections: list[tuple[str, list[str]]] = []

    i = 0
    n = len(lines)
    # Extract H1 title.
    while i < n:
        if lines[i].startswith("# "):
            title = lines[i][2:].strip()
            i += 1
            break
        i += 1

    # Walk the rest: extract the top Metric/Estimate table wherever it appears (before or right after One-Line Thesis),
    # and collect all H2 sections.
    cur_heading: str | None = None
    cur_lines: list[str] = []

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if line.startswith("## "):
            if cur_heading is not None:
                sections.append((cur_heading, cur_lines))
            cur_heading = line[3:].strip()
            cur_lines = []
            i += 1
            continue

        # Detect top Metric/Estimate summary table (can appear at root or at end of One-Line Thesis).
        if (
            not metrics
            and stripped.startswith("|")
            and i + 1 < n
            and re.match(r"^\s*\|[\s:\-|]+\|\s*$", lines[i + 1])
        ):
            j = i + 2
            while j < n and lines[j].strip().startswith("|"):
                j += 1
            headers, rows = _parse_table(lines[i:j])
            if len(headers) == 2 and "metric" in headers[0].lower():
                for r in rows:
                    if len(r) >= 2:
                        key = _normalize_metric_key(re.sub(r"\*+", "", r[0]))
                        val = re.sub(r"`|\*+", "", r[1]).strip()
                        metrics[key] = val
                i = j
                continue

        if cur_heading is not None:
            cur_lines.append(line)
        i += 1

    if cur_heading is not None:
        sections.append((cur_heading, cur_lines))

    # Extract One-Line Thesis to pin at the very top of the page.
    thesis: str | None = None
    remaining_sections: list[tuple[str, list[str]]] = []
    for heading, sec_lines in sections:
        if heading.strip().lower() == "one-line thesis" and thesis is None:
            text_parts = [l.strip().lstrip(">").strip() for l in sec_lines if l.strip()]
            thesis = " ".join(text_parts)
        else:
            remaining_sections.append((heading, sec_lines))

    return title, thesis, metrics, remaining_sections


def _parse_bullet_pairs(lines: list[str]) -> list[tuple[str, str]]:
    """Extract bullet or numbered items shaped like `- **Title:** Body` or `1. **Title:** Body`."""
    pairs: list[tuple[str, str]] = []
    for line in lines:
        s = line.strip()
        m = re.match(r"^(?:[-*]|\d+\.)\s+\*\*([^*]+?)\*\*\s*:?\s*(.+)$", s)
        if m:
            label = m.group(1).rstrip(":").strip()
            body = m.group(2).strip()
            pairs.append((label, body))
    return pairs


def _clean_latex_math(expr: str) -> str:
    """Convert simple LaTeX display math into clean readable Unicode."""
    s = expr.strip()
    s = re.sub(r"\\text\{([^}]*)\}", r"\1", s)
    s = s.replace(r"\approx", "≈").replace(r"\times", "×").replace(r"\cdot", "·")
    s = s.replace(r"\le", "≤").replace(r"\ge", "≥").replace(r"\neq", "≠")
    s = s.replace(r"\$", "$").replace(r"\%", "%").replace(r"\,", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _render_blocks(lines: list[str]) -> str:
    out: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped == "---" or stripped.startswith("!["):
            i += 1
            continue

        if stripped.startswith("```"):
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
            continue

        # Display LaTeX math block \[ ... \]
        if stripped == r"\[" or stripped.startswith(r"\["):
            math_lines: list[str] = []
            if stripped != r"\[":
                math_lines.append(stripped[2:])
            i += 1
            while i < n and not lines[i].strip().endswith(r"\]"):
                math_lines.append(lines[i].strip())
                i += 1
            if i < n:
                tail = lines[i].strip()[:-2].strip()
                if tail:
                    math_lines.append(tail)
                i += 1
            cleaned_math = _clean_latex_math(" ".join(math_lines))
            out.append(f'<div class="math-block"><code>{html.escape(cleaned_math)}</code></div>')
            continue

        if stripped.startswith("### "):
            out.append(f"<h3>{_format_inline(stripped[4:].strip())}</h3>")
            i += 1
            continue

        if stripped.startswith(">"):
            bq_lines: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                bq_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append(f"<blockquote>{_format_inline(' '.join(bq_lines))}</blockquote>")
            continue

        if stripped.startswith("|") and i + 1 < n and re.match(r"^\s*\|[\s:\-|]+\|\s*$", lines[i + 1]):
            j = i + 2
            while j < n and lines[j].strip().startswith("|"):
                j += 1
            headers, rows = _parse_table(lines[i:j])
            out.append(_render_table_html(headers, rows))
            i = j
            continue

        if re.match(r"^[-*]\s+", stripped):
            items: list[str] = []
            while i < n and re.match(r"^\s*[-*]\s+", lines[i]):
                item_text = re.sub(r"^\s*[-*]\s+", "", lines[i]).strip()
                items.append(f"<li>{_format_inline(item_text)}</li>")
                i += 1
            out.append(f"<ul>{''.join(items)}</ul>")
            continue

        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                item_text = re.sub(r"^\s*\d+\.\s+", "", lines[i]).strip()
                items.append(f"<li>{_format_inline(item_text)}</li>")
                i += 1
            out.append(f"<ol>{''.join(items)}</ol>")
            continue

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


def _is_deep_dive_heading(heading: str) -> bool:
    low = heading.lower()
    return (
        low.startswith("deep dive")
        or "scorecard" in low
        or "revenue" in low
        or "decomposition" in low
        or "trajectory" in low
        or "3-phase" in low
        or "counter-thesis" in low
        or "formal reasoning" in low
    )


def _render_section_card(heading: str, sec_lines: list[str]) -> str:
    low = heading.lower()
    display_heading = re.sub(r"^Deep Dive:\s*", "", heading, flags=re.IGNORECASE).strip()

    # 1. Plain-English executive narrative -> crisp stacked takeaway rows.
    if "plain english" in low:
        pairs = _parse_bullet_pairs(sec_lines)
        if len(pairs) >= 2:
            rows = "".join(
                f'<div class="plain-row">'
                f'<div class="plain-tag">{html.escape(label)}</div>'
                f'<div class="plain-body">{_format_inline(body)}</div>'
                f"</div>"
                for label, body in pairs
            )
            return f'<section class="card"><h2>{html.escape(display_heading)}</h2><div class="plain-grid">{rows}</div></section>'

    # 2. Shrugged Off vs. Actually Broken -> 2-column side-by-side comparison.
    if "shrugged off" in low or "norm recalibration" in low:
        pairs = _parse_bullet_pairs(sec_lines)
        if len(pairs) == 2:
            left_label, left_body = pairs[0]
            right_label, right_body = pairs[1]
            return (
                f'<section class="card">'
                f'<h2>{html.escape(display_heading)}</h2>'
                f'<div class="split-grid">'
                f'<div class="split-box split-calm">'
                f'<div class="split-title">{html.escape(left_label)}</div>'
                f'<p>{_format_inline(left_body)}</p>'
                f'</div>'
                f'<div class="split-box split-risk">'
                f'<div class="split-title">{html.escape(right_label)}</div>'
                f'<p>{_format_inline(right_body)}</p>'
                f'</div>'
                f'</div>'
                f'</section>'
            )

    # 3. ZK Proofs card -> cyan-accented card tied visually to the dashed cyan chart line.
    if "zk" in low or "zero-knowledge" in low:
        non_empty = [l.strip() for l in sec_lines if l.strip()]
        if len(non_empty) == 1 and re.match(r"^[-*]\s+", non_empty[0]):
            sec_lines = [re.sub(r"^[-*]\s+", "", non_empty[0])]
        inner = _render_blocks(sec_lines)
        return (
            f'<section class="card zk-card">'
            f'<div class="card-kicker zk-kicker">PRIVACY COUNTERFACTUAL</div>'
            f'<h2>{html.escape(display_heading)}</h2>'
            f'{inner}'
            f'</section>'
        )

    # 4. Survival Playbook -> 3-column numbered move cards.
    if "playbook" in low:
        pairs = _parse_bullet_pairs(sec_lines)
        if not pairs:
            # Handle plain numbered items without bold titles.
            plain_items = [
                re.sub(r"^\s*\d+\.\s+", "", l).strip()
                for l in sec_lines
                if re.match(r"^\s*\d+\.\s+", l)
            ]
            if len(plain_items) >= 2:
                moves = "".join(
                    f'<div class="move-box">'
                    f'<div class="move-num">0{idx + 1}</div>'
                    f'<p>{_format_inline(item)}</p>'
                    f'</div>'
                    for idx, item in enumerate(plain_items)
                )
                return f'<section class="card"><h2>{html.escape(display_heading)}</h2><div class="moves-grid">{moves}</div></section>'
        else:
            moves = "".join(
                f'<div class="move-box">'
                f'<div class="move-num">0{idx + 1}</div>'
                f'<div class="move-title">{html.escape(label)}</div>'
                f'<p>{_format_inline(body)}</p>'
                f'</div>'
                for idx, (label, body) in enumerate(pairs)
            )
            return f'<section class="card"><h2>{html.escape(display_heading)}</h2><div class="moves-grid">{moves}</div></section>'

    # 5. 3-Phase Timeline -> 3-column horizontal timeline grid.
    if "3-phase" in low:
        pairs = _parse_bullet_pairs(sec_lines)
        if len(pairs) >= 3:
            cols = "".join(
                f'<div class="phase-box">'
                f'<div class="phase-badge">PHASE {idx + 1}</div>'
                f'<div class="phase-title">{html.escape(re.sub(r"^Phase\s*\d+\s*[—–-]\s*", "", label, flags=re.IGNORECASE))}</div>'
                f'<p>{_format_inline(body)}</p>'
                f'</div>'
                for idx, (label, body) in enumerate(pairs[:3])
            )
            return f'<section class="card"><h2>{html.escape(display_heading)}</h2><div class="phase-grid">{cols}</div></section>'

    # 6. Counter-thesis -> subtle neutral/amber skeptic card.
    if "counter-thesis" in low:
        non_empty = [l.strip() for l in sec_lines if l.strip()]
        if len(non_empty) == 1 and re.match(r"^[-*]\s+", non_empty[0]):
            sec_lines = [re.sub(r"^[-*]\s+", "", non_empty[0])]
        inner = _render_blocks(sec_lines)
        return (
            f'<section class="card counter-card">'
            f'<div class="card-kicker counter-kicker">STEELMAN OBJECTION</div>'
            f'<h2>{html.escape(display_heading)}</h2>'
            f'{inner}'
            f'</section>'
        )

    # 7. Formal Reasoning & Proof of Prediction -> structured proof card at bottom.
    if "formal reasoning" in low:
        inner = _render_blocks(sec_lines)
        return (
            f'<section class="card proof-card">'
            f'<div class="card-kicker proof-kicker">FORMAL ARGUMENT &amp; AUDIT TRAIL</div>'
            f'<h2>{html.escape(display_heading)}</h2>'
            f'{inner}'
            f'</section>'
        )

    inner = _render_blocks(sec_lines)
    if not inner.strip():
        return ""
    return f'<section class="card"><h2>{html.escape(display_heading)}</h2>{inner}</section>'


def render_html_report(
    markdown: str,
    output_path: Path,
    *,
    png_path: Path | None = None,
) -> Path:
    """Render a standalone interactive HTML report from a Glass Street Markdown string."""
    title, thesis, metrics, sections = _split_document(markdown)
    trajectory = extract_trajectory(markdown)

    verdict = metrics.get("Verdict") or (str(trajectory.get("verdict")) if trajectory else "NEUTRAL")
    accent, badge_bg, badge_border = _verdict_palette(verdict)
    moat = metrics.get("Primary Moat", "").strip()

    # Build clean 4-column KPI strip with crisp single-line labels.
    kpi_keys = ["Day-1 Shock", "Year-1", "Year-5", "Confidence"]
    kpi_html_parts: list[str] = []
    for k in kpi_keys:
        if k not in metrics:
            continue
        val = metrics[k]
        val_cls = "kpi-value"
        if k in ("Day-1 Shock", "Year-1", "Year-5"):
            if val.strip().startswith("+"):
                val_cls += " pos"
            elif val.strip().startswith("-"):
                val_cls += " neg"
        kpi_html_parts.append(
            f'<div class="kpi-card">'
            f'<div class="kpi-label">{html.escape(k)}</div>'
            f'<div class="{val_cls}">{html.escape(val)}</div>'
            f"</div>"
        )
    kpi_grid_html = f'<div class="kpi-grid">{"".join(kpi_html_parts)}</div>' if kpi_html_parts else ""

    # One-Line Thesis pinned right at the top.
    thesis_html = ""
    if thesis:
        thesis_html = (
            '<section class="thesis-hero">'
            '<div class="thesis-kicker">ONE-LINE THESIS</div>'
            f'<blockquote>{_format_inline(thesis)}</blockquote>'
            "</section>"
        )

    moat_pill_html = ""
    pills: list[str] = []
    if moat:
        pills.append(f'<span class="moat-pill"><span class="moat-key">Moat:</span> {html.escape(moat)}</span>')
    if trajectory and trajectory.get("current_price") and trajectory.get("y5_price_p50"):
        cur_px = float(trajectory["current_price"])
        y5_px = float(trajectory["y5_price_p50"])
        pills.append(
            f'<span class="moat-pill"><span class="moat-key">Price:</span> '
            f'${cur_px:,.2f} &rarr; <strong>${y5_px:,.2f}</strong> (Yr-5 P50)</span>'
        )
    if pills:
        moat_pill_html = f'<div class="pill-row">{"".join(pills)}</div>'

    # Chart section + optional raw JSON drawer at the bottom.
    png_data_uri = ""
    if png_path and png_path.is_file():
        b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")
        png_data_uri = f"data:image/png;base64,{b64}"

    raw_json_drawer = ""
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
              <h2>5-Year Stock Trajectory</h2>
              <p class="chart-sub">Indexed value (Today = 100) &middot; Linear 0&ndash;5 year scale &middot; Hover any point</p>
            </div>
            {png_btn}
          </div>
          <div class="chart-legend" aria-label="Chart legend">
            <span class="legend-item"><span class="swatch swatch-main"></span>Zero-Privacy</span>
            <span class="legend-item"><span class="swatch swatch-band"></span>Uncertainty Range</span>
            <span class="legend-item"><span class="swatch swatch-base"></span>Status Quo (With Privacy)</span>
          </div>
          <div class="chart-stage" id="chart-stage">
            <svg id="trajectory-svg" viewBox="0 0 960 420" role="img" aria-label="5-Year Zero-Privacy Stock Trajectory"></svg>
            <div class="tooltip" id="chart-tooltip" hidden></div>
          </div>
        </section>
        <script>
        const TRAJECTORY = {traj_json_safe};
        const MAIN_COLOR = {json.dumps(accent)};
        </script>
        """
        raw_json_drawer = (
            '<details class="raw-json-card">'
            "<summary>Raw 5-Year Trajectory Data (JSON)</summary>"
            f"<pre><code>{html.escape(json.dumps(trajectory, indent=2))}</code></pre>"
            "</details>"
        )
    elif png_data_uri:
        chart_section = f"""
        <section class="card chart-card">
          <h2>5-Year Stock Trajectory</h2>
          <img class="static-chart" src="{png_data_uri}" alt="5-Year Zero-Privacy Stock Trajectory" />
        </section>
        <script>const TRAJECTORY = null; const MAIN_COLOR = {json.dumps(accent)};</script>
        """
    else:
        chart_section = f"<script>const TRAJECTORY = null; const MAIN_COLOR = {json.dumps(accent)};</script>"

    # Partition sections into Plain-English Executive Layer (top) vs. Deep Dive & Mechanics (bottom).
    exec_cards: list[str] = []
    deep_cards: list[str] = []
    for heading, sec_lines in sections:
        rendered = _render_section_card(heading, sec_lines)
        if not rendered:
            continue
        if _is_deep_dive_heading(heading):
            deep_cards.append(rendered)
        else:
            exec_cards.append(rendered)

    deep_block_html = ""
    if deep_cards or raw_json_drawer:
        deep_block_html = (
            '<div class="section-divider"><span>Deep Dive &amp; Economic Mechanics</span></div>'
            + "\n".join(deep_cards)
            + raw_json_drawer
        )

    clean_title = re.sub(r"^Glass\s*Street Report:\s*", "", title).strip()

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
      --amber: #f59e0b;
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
      max-width: 1040px;
      margin: 0 auto;
      padding: 34px 24px 68px;
    }}
    .hero {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 20px;
      flex-wrap: wrap;
      margin-bottom: 18px;
    }}
    .eyebrow {{
      font-size: 11.5px;
      letter-spacing: 0.14em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 6px;
      font-weight: 600;
    }}
    h1 {{
      margin: 0;
      font-size: clamp(26px, 4vw, 38px);
      line-height: 1.12;
      letter-spacing: -0.025em;
    }}
    .pill-row {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 10px;
    }}
    .moat-pill {{
      display: inline-block;
      padding: 4px 11px;
      border-radius: 999px;
      font-size: 12.5px;
      color: #cbd5e1;
      background: rgba(30, 41, 59, 0.72);
      border: 1px solid var(--border);
    }}
    .moat-key {{
      color: var(--muted);
      font-weight: 600;
      margin-right: 4px;
    }}
    .verdict-badge {{
      padding: 10px 22px;
      border-radius: 999px;
      font-size: 14px;
      font-weight: 800;
      letter-spacing: 0.08em;
      color: var(--accent);
      background: var(--badge-bg);
      border: 1.5px solid var(--badge-border);
      white-space: nowrap;
      align-self: flex-start;
      margin-top: 4px;
    }}
    .thesis-hero {{
      background: linear-gradient(95deg, var(--badge-bg) 0%, var(--surface) 58%);
      border: 1px solid var(--badge-border);
      border-left: 4px solid var(--accent);
      border-radius: 14px;
      padding: 18px 24px;
      margin-bottom: 18px;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.25);
    }}
    .thesis-kicker {{
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.12em;
      color: var(--accent);
      margin-bottom: 6px;
    }}
    .thesis-hero blockquote {{
      margin: 0;
      font-size: clamp(16.5px, 2.1vw, 19.5px);
      font-weight: 550;
      color: #f8fafc;
      line-height: 1.46;
    }}
    .thesis-hero blockquote em {{
      font-style: normal;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      margin-bottom: 18px;
    }}
    @media (max-width: 720px) {{
      .kpi-grid {{
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }}
    }}
    .kpi-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 13px 15px;
    }}
    .kpi-label {{
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.07em;
      color: var(--muted);
      margin-bottom: 5px;
      font-weight: 600;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .kpi-value {{
      font-size: 16.5px;
      font-weight: 750;
      color: var(--text);
      white-space: nowrap;
    }}
    .kpi-value.pos {{ color: var(--pos); }}
    .kpi-value.neg {{ color: var(--neg); }}
    .kpi-value.zk {{ color: var(--zk); }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 22px 26px;
      margin-bottom: 16px;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.24);
    }}
    .card h2 {{
      margin: 0 0 14px;
      font-size: 17.5px;
      letter-spacing: -0.01em;
      color: #f8fafc;
    }}
    .card h3 {{
      margin: 16px 0 8px;
      font-size: 14.5px;
      color: #cbd5e1;
    }}
    .card-kicker {{
      font-size: 10.5px;
      font-weight: 700;
      letter-spacing: 0.12em;
      margin-bottom: 5px;
    }}
    .zk-card {{
      border-left: 4px solid var(--zk);
      background: linear-gradient(95deg, rgba(56, 189, 248, 0.08) 0%, var(--surface) 45%);
    }}
    .zk-kicker {{ color: var(--zk); }}
    .counter-card {{
      border-left: 4px solid var(--amber);
      background: linear-gradient(95deg, rgba(245, 158, 11, 0.07) 0%, var(--surface) 45%);
    }}
    .counter-kicker {{ color: var(--amber); }}
    .proof-card {{
      border-left: 4px solid #818cf8;
      background: linear-gradient(95deg, rgba(129, 140, 248, 0.08) 0%, var(--surface) 42%);
    }}
    .proof-kicker {{ color: #a5b4fc; }}
    .proof-card ul {{ list-style: none; padding-left: 0; }}
    .proof-card li {{
      padding: 11px 14px;
      margin-bottom: 10px;
      background: rgba(15, 23, 42, 0.62);
      border: 1px solid rgba(51, 65, 85, 0.6);
      border-radius: 9px;
      line-height: 1.58;
    }}
    .proof-card li:last-child {{ margin-bottom: 0; }}
    .math-block {{
      margin: 10px 0 12px;
      padding: 10px 14px;
      background: #090e17;
      border: 1px solid rgba(129, 140, 248, 0.35);
      border-radius: 8px;
      overflow-x: auto;
    }}
    .math-block code {{
      background: transparent;
      padding: 0;
      font-size: 13.5px;
      color: #e0e7ff;
    }}
    p {{ margin: 0 0 11px; color: #cbd5e1; font-size: 14.8px; }}
    p:last-child {{ margin-bottom: 0; }}
    ul, ol {{
      margin: 0 0 6px;
      padding-left: 20px;
      color: #cbd5e1;
      font-size: 14.6px;
    }}
    li {{ margin-bottom: 8px; }}
    li strong {{ color: #f8fafc; }}
    a {{ color: var(--zk); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.87em;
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
    .plain-grid {{
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .plain-row {{
      display: grid;
      grid-template-columns: 215px minmax(0, 1fr);
      gap: 16px;
      padding: 12px 15px;
      background: rgba(21, 30, 48, 0.65);
      border: 1px solid rgba(34, 48, 74, 0.7);
      border-radius: 10px;
      align-items: baseline;
    }}
    @media (max-width: 720px) {{
      .plain-row {{ grid-template-columns: 1fr; gap: 4px; }}
    }}
    .plain-tag {{
      font-size: 13px;
      font-weight: 700;
      color: #f8fafc;
    }}
    .plain-body {{
      font-size: 14.5px;
      color: #cbd5e1;
    }}
    .split-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 14px;
    }}
    @media (max-width: 720px) {{
      .split-grid {{ grid-template-columns: 1fr; }}
    }}
    .split-box {{
      border-radius: 11px;
      padding: 15px 17px;
      border: 1px solid var(--border);
    }}
    .split-calm {{
      background: rgba(16, 185, 129, 0.06);
      border-color: rgba(16, 185, 129, 0.28);
    }}
    .split-risk {{
      background: rgba(244, 63, 94, 0.06);
      border-color: rgba(244, 63, 94, 0.28);
    }}
    .split-title {{
      font-size: 12px;
      font-weight: 750;
      text-transform: uppercase;
      letter-spacing: 0.07em;
      margin-bottom: 8px;
    }}
    .split-calm .split-title {{ color: #34d399; }}
    .split-risk .split-title {{ color: #fb7185; }}
    .moves-grid, .phase-grid {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 13px;
    }}
    @media (max-width: 780px) {{
      .moves-grid, .phase-grid {{ grid-template-columns: 1fr; }}
    }}
    .move-box, .phase-box {{
      background: rgba(21, 30, 48, 0.65);
      border: 1px solid rgba(34, 48, 74, 0.8);
      border-radius: 11px;
      padding: 15px 16px;
    }}
    .move-num {{
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px;
      font-weight: 800;
      color: var(--accent);
      margin-bottom: 6px;
    }}
    .move-title, .phase-title {{
      font-size: 14px;
      font-weight: 700;
      color: #f8fafc;
      margin-bottom: 6px;
      line-height: 1.3;
    }}
    .move-box p, .phase-box p {{
      font-size: 13.8px;
      line-height: 1.52;
    }}
    .phase-badge {{
      display: inline-block;
      font-size: 10.5px;
      font-weight: 750;
      letter-spacing: 0.09em;
      color: var(--zk);
      background: rgba(56, 189, 248, 0.1);
      border: 1px solid rgba(56, 189, 248, 0.3);
      border-radius: 6px;
      padding: 2px 7px;
      margin-bottom: 8px;
    }}
    .section-divider {{
      display: flex;
      align-items: center;
      gap: 14px;
      margin: 30px 0 18px;
      color: var(--muted);
      font-size: 11.5px;
      font-weight: 700;
      letter-spacing: 0.14em;
      text-transform: uppercase;
    }}
    .section-divider::before, .section-divider::after {{
      content: "";
      flex: 1;
      height: 1px;
      background: linear-gradient(90deg, transparent, var(--border), transparent);
    }}
    .table-wrap {{ overflow-x: auto; }}
    .data-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 13.8px;
    }}
    .data-table th {{
      text-align: left;
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      color: var(--muted);
      font-size: 11.5px;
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
      width: 27%;
    }}
    .scorecard-table td:nth-child(2) {{ width: 17%; }}
    .score-cell {{
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 120px;
    }}
    .score-num {{
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-weight: 700;
      width: 26px;
      text-align: right;
      font-size: 13px;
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
      align-items: center;
      gap: 16px;
      flex-wrap: wrap;
      margin-bottom: 10px;
    }}
    .chart-header h2 {{ margin-bottom: 2px; }}
    .chart-sub {{ font-size: 12.8px; color: var(--muted); margin: 0; }}
    .chart-legend {{
      display: flex;
      gap: 16px;
      flex-wrap: wrap;
      align-items: center;
      margin-bottom: 12px;
      font-size: 12.5px;
      color: #cbd5e1;
    }}
    .legend-item {{
      display: inline-flex;
      align-items: center;
      gap: 7px;
    }}
    .btn-subtle {{
      display: inline-flex;
      align-items: center;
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
    .btn-subtle:hover {{
      border-color: #64748b;
      color: #f8fafc;
      text-decoration: none;
    }}
    .swatch {{
      display: inline-block;
      width: 14px;
      height: 3px;
      border-radius: 2px;
    }}
    .swatch-main {{ background: var(--accent); }}
    .swatch-band {{ height: 9px; background: var(--accent); opacity: 0.35; border-radius: 2px; }}
    .swatch-zk {{ background: repeating-linear-gradient(90deg, var(--zk) 0 5px, transparent 5px 8px); }}
    .swatch-base {{ background: repeating-linear-gradient(90deg, #94a3b8 0 2px, transparent 2px 5px); }}
    .chart-stage {{
      position: relative;
      width: 100%;
      overflow-x: auto;
    }}
    #trajectory-svg {{
      width: 100%;
      min-width: 580px;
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
    .raw-json-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px 20px;
      margin-top: 16px;
      font-size: 13px;
      color: var(--muted);
    }}
    .raw-json-card summary {{
      cursor: pointer;
      user-select: none;
      font-weight: 600;
    }}
    .raw-json-card pre {{ margin-top: 12px; margin-bottom: 0; }}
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
        <div class="eyebrow">Glass Street &middot; Zero-Privacy Equity Research</div>
        <h1>{html.escape(clean_title)}</h1>
        {moat_pill_html}
      </div>
      <div class="verdict-badge">{html.escape(verdict)}</div>
    </header>

    {thesis_html}
    {kpi_grid_html}
    {chart_section}
    {chr(10).join(exec_cards)}
    {deep_block_html}

    <footer>
      Glass Street &middot; Zero-Privacy Mechanism-Design Simulation (Thought experiment &mdash; not financial advice)
    </footer>
  </div>

  <script>
  (function() {{
    if (!TRAJECTORY || !Array.isArray(TRAJECTORY.points) || TRAJECTORY.points.length < 2) return;
    const svg = document.getElementById("trajectory-svg");
    const stage = document.getElementById("chart-stage");
    const tooltip = document.getElementById("chart-tooltip");
    const pts = TRAJECTORY.points;

    const W = 960, H = 420;
    const pad = {{ left: 58, right: 176, top: 38, bottom: 48 }};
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

    function labelToYears(p) {{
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

    const parsedYears = pts.map(p => labelToYears(p));
    const useLinearTime = parsedYears.every(v => v !== null);
    const xVals = useLinearTime ? parsedYears : pts.map((_, i) => i);
    const xMin = xVals[0];
    const xMax = xVals[xVals.length - 1];
    const xSpan = Math.max(xMax - xMin, 1);

    function draw() {{
      while (svg.firstChild) svg.removeChild(svg.firstChild);

      const vals = [100];
      pts.forEach(p => {{
        vals.push(p.zero_privacy, p.low ?? p.zero_privacy, p.high ?? p.zero_privacy);
        if (p.baseline != null) vals.push(p.baseline);
      }});
      const rawMin = Math.min(...vals);
      const rawMax = Math.max(...vals);
      const rawSpan = Math.max(rawMax - rawMin, 40);
      // Choose clean round tick spacing (10, 20, 25, 50, 100, ...) so y-axis labels look crisp.
      const niceSteps = [10, 20, 25, 40, 50, 100, 200, 250, 500];
      const targetStep = (rawSpan * 1.25) / 5;
      const step = niceSteps.find(s => s >= targetStep) || Math.ceil(targetStep / 100) * 100;
      const yMin = Math.max(0, Math.floor((rawMin - rawSpan * 0.1) / step) * step);
      const yMax = Math.ceil((rawMax + rawSpan * 0.14) / step) * step;
      const span = Math.max(yMax - yMin, step);

      const xPosVal = xv => pad.left + ((xv - xMin) / xSpan) * plotW;
      const xPos = i => xPosVal(xVals[i]);
      const yPos = v => pad.top + ((yMax - v) / (yMax - yMin)) * plotH;

      // Horizontal grid lines at clean round ticks
      for (let v = yMin; v <= yMax + 0.001; v += step) {{
        const y = yPos(v);
        const is100 = Math.abs(v - 100) < 0.01;
        svg.appendChild(el("line", {{ x1: pad.left, x2: W - pad.right, y1: y, y2: y, stroke: is100 ? "#475569" : "#1e293b", "stroke-width": is100 ? 1.2 : 1, "stroke-dasharray": is100 ? "5 5" : "" }}));
        svg.appendChild(el("text", {{ x: pad.left - 10, y: y + 4, fill: is100 ? "#e2e8f0" : "#94a3b8", "font-size": 11.5, "font-weight": is100 ? 700 : 400, "text-anchor": "end" }}, Math.round(v)));
      }}

      // Ensure Today = 100 dashed reference line is drawn even if 100 falls between ticks
      if (Math.abs((100 - yMin) % step) > 0.01 && 100 >= yMin && 100 <= yMax) {{
        const y100 = yPos(100);
        svg.appendChild(el("line", {{ x1: pad.left, x2: W - pad.right, y1: y100, y2: y100, stroke: "#475569", "stroke-width": 1.2, "stroke-dasharray": "5 5" }}));
      }}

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
      const upper = pts.map((p, i) => `${{xPos(i)}},${{yPos(p.high ?? p.zero_privacy)}}`).join(" ");
      const lower = pts.slice().reverse().map((p, ri) => `${{xPos(pts.length - 1 - ri)}},${{yPos(p.low ?? p.zero_privacy)}}`).join(" ");
      svg.appendChild(el("polygon", {{ points: `${{upper}} ${{lower}}`, fill: MAIN_COLOR, "fill-opacity": 0.16 }}));

      // Baseline
      if (pts.every(p => p.baseline != null)) {{
        const d = pts.map((p, i) => `${{i === 0 ? "M" : "L"}}${{xPos(i)}} ${{yPos(p.baseline)}}`).join(" ");
        svg.appendChild(el("path", {{ d, fill: "none", stroke: "#64748b", "stroke-width": 1.8, "stroke-dasharray": "3 5" }}));
        pts.forEach((p, i) => svg.appendChild(el("circle", {{ cx: xPos(i), cy: yPos(p.baseline), r: 3, fill: "#64748b" }})));
      }}

      // Main 0-Privacy curve
      const dMain = pts.map((p, i) => `${{i === 0 ? "M" : "L"}}${{xPos(i)}} ${{yPos(p.zero_privacy)}}`).join(" ");
      svg.appendChild(el("path", {{ d: dMain, fill: "none", stroke: MAIN_COLOR, "stroke-width": 7, "stroke-opacity": 0.16 }}));
      svg.appendChild(el("path", {{ d: dMain, fill: "none", stroke: MAIN_COLOR, "stroke-width": 3 }}));
      pts.forEach((p, i) => {{
        svg.appendChild(el("circle", {{ cx: xPos(i), cy: yPos(p.zero_privacy), r: 4.5, fill: "#0b111d", stroke: MAIN_COLOR, "stroke-width": 2.2 }}));
      }});

      // Milestone annotations (up to 3, collision-aware)
      const events = pts.map((p, i) => ({{ i, p }})).filter(x => x.p.event).slice(0, 3);
      const placedBoxes = [];
      events.forEach((item, idx) => {{
        const xi = xPos(item.i);
        const yi = yPos(item.p.zero_privacy);
        let above = idx % 2 === 0;
        if (item.p.baseline != null) {{
          const gapAbove = item.p.baseline - item.p.zero_privacy;
          if (gapAbove > 0 && gapAbove < span * 0.22) above = false;
          else if (gapAbove < 0 && gapAbove > -span * 0.22) above = true;
        }}
        if (yi < pad.top + 52) above = false;
        if (yi > H - pad.bottom - 52) above = true;

        const text = String(item.p.event);
        const boxW = Math.max(92, text.length * 7.1 + 18);
        const preferX = xi < pad.left + 35 ? pad.left + 16 : xi - boxW / 2;
        const boxX = Math.max(pad.left + 8, Math.min(W - pad.right - boxW - 4, preferX));
        let labelY = above ? yi - 30 : yi + 34;

        // Avoid overlapping a previous event box horizontally & vertically.
        placedBoxes.forEach(prev => {{
          const xOverlap = boxX < prev.x + prev.w + 8 && boxX + boxW + 8 > prev.x;
          const yOverlap = Math.abs(labelY - prev.y) < 30;
          if (xOverlap && yOverlap) {{
            above = !above;
            labelY = above ? yi - 32 : yi + 36;
          }}
        }});
        placedBoxes.push({{ x: boxX, y: labelY, w: boxW }});

        svg.appendChild(el("line", {{ x1: xi, x2: boxX + boxW / 2, y1: yi + (above ? -6 : 6), y2: labelY + (above ? 10 : -14), stroke: MAIN_COLOR, "stroke-width": 1.1, "stroke-opacity": 0.85 }}));
        svg.appendChild(el("rect", {{ x: boxX, y: labelY - 14, width: boxW, height: 24, rx: 6, fill: "#1e293b", stroke: MAIN_COLOR, "stroke-width": 1 }}));
        svg.appendChild(el("text", {{ x: boxX + boxW / 2, y: labelY + 2, fill: "#f1f5f9", "font-size": 11, "font-weight": 600, "text-anchor": "middle" }}, text));
      }});

      // Right-margin endpoint labels (deconflicted)
      const last = pts[pts.length - 1];
      const ends = [
        {{ text: `0-Privacy ${{Math.round(last.zero_privacy)}} (${{fmtDelta(last.zero_privacy)}})`, y: yPos(last.zero_privacy), color: MAIN_COLOR }},
      ];
      if (last.baseline != null) {{
        ends.push({{ text: `Status Quo ${{Math.round(last.baseline)}} (${{fmtDelta(last.baseline)}})`, y: yPos(last.baseline), color: "#94a3b8" }});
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
          if (p.low != null && p.high != null) {{
            rows += `<div class="tt-row"><span style="color:#94a3b8">Range</span><span>${{Math.round(p.low)}} &ndash; ${{Math.round(p.high)}}</span></div>`;
          }}
          if (p.baseline != null) {{
            rows += `<div class="tt-row"><span style="color:#94a3b8">Status Quo</span><span>${{Math.round(p.baseline)}} (${{fmtDelta(p.baseline)}})</span></div>`;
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
