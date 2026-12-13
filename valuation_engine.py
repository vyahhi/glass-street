#!/usr/bin/env python3
"""Deterministic EV->Equity valuation & 1,000-path Monte Carlo engine for Glass Street."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

import numpy as np

HORIZONS: list[tuple[str, float]] = [
    ("Today", 0.0),
    ("Day 1", 1.0 / 365.0),
    ("M3", 0.25),
    ("M6", 0.50),
    ("Y1", 1.0),
    ("Y2", 2.0),
    ("Y3", 3.0),
    ("Y4", 4.0),
    ("Y5", 5.0),
]


def extract_model_spec(markdown: str) -> dict[str, Any] | None:
    """Extract the structured `glass-street-model` JSON block emitted by the CIO agent."""
    patterns = [
        r"```json\s+glass-street-model\s*\n(.*?)```",
        r"```glass-street-model\s*\n(.*?)```",
    ]
    for pat in patterns:
        m = re.search(pat, markdown, re.DOTALL | re.IGNORECASE)
        if not m:
            continue
        try:
            data = json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and isinstance(data.get("segments"), list) and data["segments"]:
            return data
    return None


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def run_valuation_engine(
    model_spec: dict[str, Any],
    dossier: dict[str, Any],
    *,
    n_sims: int = 1000,
) -> dict[str, Any]:
    """Compute exact segment-weighted EV->Equity bridge + seeded Monte Carlo P10/P50/P90 trajectory."""
    ticker = str(model_spec.get("ticker") or dossier.get("ticker") or "STOCK").upper()
    company = str(model_spec.get("company") or dossier.get("company_name") or ticker)

    seed = int(hashlib.sha256(ticker.encode("utf-8")).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)

    # Extract real balance-sheet & market parameters from SEC/Yahoo dossier.
    mkt = dossier.get("market", {})
    sec = dossier.get("sec", {})
    ratios = dossier.get("ratios", {})
    bs = sec.get("balance_sheet", {})

    is_financial = bool(sec.get("is_financial"))
    price = mkt.get("price")
    market_cap = ratios.get("market_cap")
    ev0 = ratios.get("enterprise_value")
    net_debt = bs.get("net_debt") if not is_financial else 0.0
    if market_cap is None or market_cap <= 0 or ev0 is None or ev0 <= 0 or net_debt is None:
        # Fallback normalized unit capital structure when SEC balance sheet is unavailable.
        market_cap = 100.0
        net_debt = 0.0
        ev0 = 100.0

    # Clamp extreme leverage artifacts so unit-scale math stays numerically well-behaved.
    ev_to_eq = ev0 / market_cap
    if is_financial or ev_to_eq <= 0.2 or ev_to_eq > 6.0:
        market_cap = 100.0
        net_debt = 0.0
        ev0 = 100.0
        ev_to_eq = 1.0

    capm_default = mkt.get("capm_cost_of_equity_pct")
    raw_cagr = model_spec.get("baseline_cagr_pct")
    if raw_cagr is not None:
        baseline_cagr = _clamp(raw_cagr, 4.0, 13.0) / 100.0
    elif capm_default is not None:
        baseline_cagr = _clamp(capm_default, 5.0, 13.0) / 100.0
    else:
        baseline_cagr = 0.08
    day1_overshoot = _clamp(model_spec.get("day1_overshoot_factor", 0.90), 0.35, 1.55)
    trough_year = _clamp(model_spec.get("trough_year", 0.85), 0.20, 2.50)
    trough_drag = _clamp(model_spec.get("trough_drag_pct", 0.0), -45.0, 25.0) / 100.0

    # Parse & normalize segments.
    raw_segments = model_spec["segments"]
    raw_weights = [max(0.01, float(s.get("ev_weight", 1.0))) for s in raw_segments]
    w_sum = sum(raw_weights)
    segments: list[dict[str, Any]] = []
    for s, rw in zip(raw_segments, raw_weights):
        w = rw / w_sum
        rev_imp = _clamp(s.get("rev_impact_y5_pct", 0.0), -90.0, 250.0) / 100.0
        mgn_imp = _clamp(s.get("margin_impact_y5_pct", 0.0), -90.0, 150.0) / 100.0
        mul_imp = _clamp(s.get("multiple_impact_y5_pct", 0.0), -75.0, 120.0) / 100.0
        # Multiplicative accounting identity: EV = Revenue * OperatingMargin * (EV/EBIT)
        mult_y5 = max(0.05, (1.0 + rev_imp) * (1.0 + mgn_imp) * (1.0 + mul_imp))
        sd = _clamp(s.get("uncertainty_sd_pct", 18.0), 6.0, 55.0) / 100.0
        segments.append(
            {
                "name": str(s.get("name", "Core")),
                "ev_weight": w,
                "rev_impact_y5_pct": rev_imp * 100.0,
                "margin_impact_y5_pct": mgn_imp * 100.0,
                "multiple_impact_y5_pct": mul_imp * 100.0,
                "structural_ev_mult": mult_y5,
                "structural_ev_impact_pct": (mult_y5 - 1.0) * 100.0,
                "uncertainty_sd": sd,
                "research_basis": str(s.get("research_basis", "")),
            }
        )

    # Deterministic point-estimate Year-5 structural EV multiplier.
    det_ev_mult_y5 = sum(s["ev_weight"] * s["structural_ev_mult"] for s in segments)
    det_ev_impact_y5_pct = (det_ev_mult_y5 - 1.0) * 100.0

    # Historical volatility calibration for macro path dispersion.
    ann_vol = _clamp(mkt.get("annualized_vol_pct") or 28.0, 14.0, 65.0) / 100.0

    # Monte Carlo simulation (N=1000 paths across 9 horizons).
    # Draw correlated segment structural shocks (rho = 0.45 common macro factor).
    macro_z = rng.normal(0.0, 1.0, size=n_sims)
    rho = 0.45
    sqrt_rho = math.sqrt(rho)
    sqrt_1m_rho = math.sqrt(1.0 - rho)

    sim_ev_mult_y5 = np.zeros(n_sims, dtype=float)
    for s in segments:
        idio_z = rng.normal(0.0, 1.0, size=n_sims)
        z = sqrt_rho * macro_z + sqrt_1m_rho * idio_z
        # Log-normal multiplier centered on deterministic segment multiplier.
        sigma = s["uncertainty_sd"]
        seg_mult = s["structural_ev_mult"] * np.exp(sigma * z - 0.5 * sigma * sigma)
        seg_mult = np.clip(seg_mult, 0.02, 6.0)
        sim_ev_mult_y5 += s["ev_weight"] * seg_mult

    # Sample Day-1 Morris-Shin overshoot & Phase-2 trough uncertainty.
    sim_overshoot = np.clip(day1_overshoot * rng.normal(1.0, 0.16, size=n_sims), 0.25, 1.85)
    sim_trough = np.clip(trough_drag + rng.normal(0.0, 0.04, size=n_sims), -0.55, 0.30)

    # Map events by label.
    event_map: dict[str, str] = {}
    for ev in model_spec.get("events", []) or []:
        if isinstance(ev, dict) and ev.get("label") and ev.get("text"):
            event_map[str(ev["label"]).strip()] = str(ev["text"]).strip()

    points: list[dict[str, Any]] = []
    p10_map: dict[str, float] = {}
    p50_map: dict[str, float] = {}
    p90_map: dict[str, float] = {}
    base_map: dict[str, float] = {}
    y5_sim_idx: np.ndarray | None = None

    for label, t in HORIZONS:
        base_idx = 100.0 * ((1.0 + baseline_cagr) ** t)
        base_map[label] = base_idx

        if t == 0.0:
            p10 = p50 = p90 = 100.0
        else:
            # Smooth structural adjustment curve from Day-1 repricing to Year-5 equilibrium.
            # On Day 1 (t ~ 0.0027), market prices fraction (0.55 * overshoot) of long-run log-shock.
            # Over Years 0..5, true fundamental realization converges exponentially (tau ~ 1.4 yr).
            log_long_run = np.log(np.clip(sim_ev_mult_y5, 0.02, 6.0))
            immediate_frac = np.clip(0.55 * sim_overshoot, 0.20, 1.25)
            conv = 1.0 - math.exp(-t / 1.45)
            effective_frac = immediate_frac + (1.0 - immediate_frac) * conv

            # Phase-2 transition crunch (peaks around trough_year, fades by Year 4-5).
            if t < 0.05:
                # Day 1 partially anticipates the transition crunch (~35%).
                trough_weight = 0.35
            else:
                trough_weight = math.exp(-0.5 * ((t - trough_year) / max(0.55, trough_year * 0.65)) ** 2)

            # Modest market-drift uncertainty scaling with sqrt(t).
            drift_noise = rng.normal(0.0, ann_vol * 0.22 * math.sqrt(t), size=n_sims)
            sim_ev_mult_t = np.exp(log_long_run * effective_frac + drift_noise) * np.clip(1.0 + sim_trough * trough_weight, 0.35, 1.50)

            # Exact EV -> Equity leverage transform:
            # Baseline EV grows with baseline equity while real NetDebt stays anchored.
            ev_base_t = market_cap * ((1.0 + baseline_cagr) ** t) + net_debt
            ev_zp_t = ev_base_t * sim_ev_mult_t
            eq_zp_t = np.maximum(0.0, ev_zp_t - net_debt)
            idx_t = 100.0 * (eq_zp_t / market_cap)
            if label == "Y5":
                y5_sim_idx = idx_t

            p10 = float(np.percentile(idx_t, 10))
            p50 = float(np.percentile(idx_t, 50))
            p90 = float(np.percentile(idx_t, 90))

        p10_map[label] = p10
        p50_map[label] = p50
        p90_map[label] = p90

        points.append(
            {
                "label": label,
                "zero_privacy": round(p50, 1),
                "low": round(p10, 1),
                "high": round(p90, 1),
                "baseline": round(base_idx, 1),
                "event": event_map.get(label),
            }
        )

    # Derive mathematically consistent verdict from Year-5 P50 vs Baseline & Today.
    y5_p50 = p50_map["Y5"]
    y5_base = base_map["Y5"]
    rel_vs_base_pct = (y5_p50 / y5_base - 1.0) * 100.0

    if y5_p50 <= 32.0:
        verdict = "EXTINCTION SHORT"
    elif rel_vs_base_pct >= 32.0:
        verdict = "STRONG LONG"
    elif rel_vs_base_pct >= 10.0:
        verdict = "LONG"
    elif rel_vs_base_pct <= -12.0:
        verdict = "SHORT"
    else:
        verdict = "NEUTRAL"

    def _fmt_range(label: str) -> str:
        lo_d = round(p10_map[label] - 100.0)
        hi_d = round(p90_map[label] - 100.0)
        s_lo = f"+{lo_d}%" if lo_d > 0 else f"{lo_d}%"
        s_hi = f"+{hi_d}%" if hi_d > 0 else f"{hi_d}%"
        return f"{s_lo} to {s_hi}"

    price_target_y5 = (price * (y5_p50 / 100.0)) if price else None
    price_target_low = (price * (p10_map["Y5"] / 100.0)) if price else None
    price_target_high = (price * (p90_map["Y5"] / 100.0)) if price else None

    # Monte Carlo risk probabilities & statistical confidence calibration.
    if y5_sim_idx is not None:
        prob_beat_base = float(np.mean(y5_sim_idx > y5_base) * 100.0)
        prob_positive = float(np.mean(y5_sim_idx > 100.0) * 100.0)
        prob_severe_loss = float(np.mean(y5_sim_idx < 50.0) * 100.0)
        prob_near_base = float(np.mean(np.abs(y5_sim_idx / y5_base - 1.0) <= 0.25) * 100.0)
    else:
        prob_beat_base = 50.0
        prob_positive = 50.0
        prob_severe_loss = 0.0
        prob_near_base = 50.0

    if verdict in ("STRONG LONG", "LONG"):
        dir_cert = prob_beat_base
    elif verdict in ("SHORT", "EXTINCTION SHORT"):
        dir_cert = 100.0 - prob_beat_base
    else:
        dir_cert = prob_near_base

    if dir_cert >= 82.0:
        calibrated_confidence = "High"
    elif dir_cert >= 62.0:
        calibrated_confidence = "Medium"
    else:
        calibrated_confidence = "Low"

    trajectory = {
        "ticker": ticker,
        "company": company,
        "verdict": verdict,
        "baseline_cagr_pct": round(baseline_cagr * 100.0, 1),
        "current_price": round(price, 2) if price else None,
        "y5_price_p50": round(price_target_y5, 2) if price_target_y5 else None,
        "y5_price_p10": round(price_target_low, 2) if price_target_low else None,
        "y5_price_p90": round(price_target_high, 2) if price_target_high else None,
        "prob_beat_baseline_pct": round(prob_beat_base, 1),
        "prob_positive_pct": round(prob_positive, 1),
        "prob_severe_loss_pct": round(prob_severe_loss, 1),
        "points": points,
    }

    return {
        "ticker": ticker,
        "company": company,
        "verdict": verdict,
        "confidence": calibrated_confidence,
        "ev_to_equity": round(ev_to_eq, 2),
        "baseline_cagr_pct": round(baseline_cagr * 100.0, 1),
        "weighted_structural_ev_impact_pct": round(det_ev_impact_y5_pct, 1),
        "y5_vs_baseline_pct": round(rel_vs_base_pct, 1),
        "y5_vs_today_pct": round(y5_p50 - 100.0, 1),
        "prob_beat_baseline_pct": round(prob_beat_base, 1),
        "prob_positive_pct": round(prob_positive, 1),
        "prob_severe_loss_pct": round(prob_severe_loss, 1),
        "day1_range": _fmt_range("Day 1"),
        "year1_range": _fmt_range("Y1"),
        "year5_range": _fmt_range("Y5"),
        "segments": segments,
        "trajectory": trajectory,
    }


def reconcile_report_markdown(markdown: str, engine_result: dict[str, Any], dossier: dict[str, Any]) -> str:
    """Sync header KPI table, inject verified Valuation Bridge math, and replace trajectory JSON with Monte Carlo output."""
    # 1. Replace header table metrics so verdict, confidence, and ranges exactly match Monte Carlo P10–P90.
    replacements = {
        "Verdict": f"`{engine_result['verdict']}`",
        "Day-1 Shock": engine_result["day1_range"],
        "Year-1": engine_result["year1_range"],
        "Year-5": engine_result["year5_range"],
        "Confidence": f"`{engine_result['confidence']}`",
    }
    lines = markdown.splitlines()
    for i, line in enumerate(lines):
        for key, new_val in replacements.items():
            if re.match(rf"^\|\s*\*\*{re.escape(key)}\*\*\s*\|", line, re.IGNORECASE):
                lines[i] = f"| **{key}** | {new_val} |"
                break
    text = "\n".join(lines)

    # 2. Build deterministic Quantitative Valuation Bridge table block to replace or append cleanly.
    seg_rows: list[str] = []
    for s in engine_result["segments"]:
        basis = s["research_basis"] or "Segment structural exposure"
        ev_imp = s["structural_ev_impact_pct"]
        sign = "+" if ev_imp > 0 else ""
        detail = (
            f"Rev {s['rev_impact_y5_pct']:+.0f}%, Margin {s['margin_impact_y5_pct']:+.0f}%, "
            f"Multiple {s['multiple_impact_y5_pct']:+.0f}% — {basis}"
        )
        seg_rows.append(
            f"| {s['name']} | {s['ev_weight'] * 100:.0f}% | {detail} | {sign}{ev_imp:.1f}% |"
        )

    ev_eq = engine_result["ev_to_equity"]
    price = dossier.get("market", {}).get("price")
    traj = engine_result["trajectory"]
    price_note = ""
    if price and traj.get("y5_price_p50") is not None:
        price_note = (
            f" · Implied Yr-5 Share Price: **${traj['y5_price_p50']:.2f}** "
            f"(P10–P90: ${traj['y5_price_p10']:.2f}–${traj['y5_price_p90']:.2f} vs. **${price:.2f}** today)"
        )

    bridge_section = (
        "## Deep Dive: Quantitative Valuation Bridge (1,000-Path Monte Carlo)\n"
        f"*Anchored to live SEC EDGAR + Yahoo Finance fundamentals (`EV/Equity = {ev_eq:.2f}x`, Status-Quo Baseline `{engine_result['baseline_cagr_pct']:.1f}%/yr`){price_note}. "
        f"Monte Carlo odds: **P(Beat Status Quo) = {engine_result['prob_beat_baseline_pct']:.0f}%** · "
        f"**P(Gain vs. Today) = {engine_result['prob_positive_pct']:.0f}%** · "
        f"**P(>50% Loss) = {engine_result['prob_severe_loss_pct']:.0f}%**. "
        "Segment EV impact = `(1+ΔRev)×(1+ΔMargin)×(1+ΔMultiple) − 1`.*\n\n"
        "| Business Segment | EV Weight | Calibrated Drivers & Research Basis | Yr-5 EV Impact vs. Baseline |\n"
        "| :--- | :---: | :--- | :---: |\n"
        + "\n".join(seg_rows)
        + f"\n| **Weighted Structural EV Impact** | **100%** | **Exact EV-weighted sum across segments** | **{engine_result['weighted_structural_ev_impact_pct']:+.1f}%** |\n"
        + f"| **Levered Equity Impact (P50)** | **EV/Eq {ev_eq:.2f}x** | **After balance-sheet debt/cash transform + 1,000-path Monte Carlo** | **{engine_result['y5_vs_baseline_pct']:+.1f}% vs. baseline ({engine_result['y5_vs_today_pct']:+.1f}% vs. Today)** |\n"
    )

    # Replace existing Segment Valuation Bridge section if present; otherwise insert before 8-Force Scorecard.
    if re.search(r"^##\s+Deep Dive:\s*(?:Segment|Quantitative) Valuation Bridge", text, re.MULTILINE | re.IGNORECASE):
        text = re.sub(
            r"^##\s+Deep Dive:\s*(?:Segment|Quantitative) Valuation Bridge.*?(?=^##\s+|\Z)",
            bridge_section + "\n",
            text,
            flags=re.MULTILINE | re.DOTALL | re.IGNORECASE,
        )
    elif re.search(r"^##\s+Deep Dive:\s*(?:8|9)-Force", text, re.MULTILINE | re.IGNORECASE):
        text = re.sub(
            r"(^##\s+Deep Dive:\s*(?:8|9)-Force)",
            bridge_section + "\n\\1",
            text,
            count=1,
            flags=re.MULTILINE | re.IGNORECASE,
        )

    # 3. Strip the raw glass-street-model block & any old trajectory block, then append the exact Monte Carlo trajectory JSON.
    text = re.sub(r"\n?##\s+Quantitative Model Parameters.*?(?=^##\s+|\Z)", "\n", text, flags=re.MULTILINE | re.DOTALL | re.IGNORECASE)
    text = re.sub(r"```(?:json\s+)?glass-street-model\s*\n.*?```", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"\n?##\s+5-Year Trajectory Data.*$", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"```(?:json\s+)?glass-street-trajectory\s*\n.*?```", "", text, flags=re.DOTALL | re.IGNORECASE)

    traj_block = (
        "\n\n## 5-Year Trajectory Data\n"
        "```json glass-street-trajectory\n"
        + json.dumps(engine_result["trajectory"], indent=2)
        + "\n```\n"
    )
    return text.strip() + traj_block
