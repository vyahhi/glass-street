# GlassStreet

A minimal CLI agent powered by **Codex** + [`agent.md`](./agent.md) that evaluates the future of any public stock (or private company) under the **Zero-Privacy Scenario**—where all private information becomes universally accessible and continuously queryable by AI agents.

Built for **Sundai Club Hack 154: AI, Security & Privacy** (Dec 13, 2026).

---

## Quick Start

Requires Python 3.10+ and the [`codex`](https://github.com/openai/codex) CLI installed & logged in.

```bash
./glass-street UNH
./glass-street TSM
./glass-street "Moderna (MRNA)"
```

Each run executes a 4-stage quantitative pipeline:
1. **Live Fundamentals (`market_data.py`):** Pulls verified **SEC EDGAR XBRL** filings (Revenue, Gross/Operating Margins, R&D/Rev, PP&E/Assets, Cash, Debt, EV/Equity leverage) + **Yahoo Finance** live share price & 5-year volatility.
2. **Adversarial Red-Team (`prompts/bull.md` + `prompts/bear.md`):** Runs independent **Bull** and **Bear** analysts in parallel against the verified SEC dossier (use `--fast` to skip the debate for 1-pass speed).
3. **Chief Economist Synthesis (`agent.md`):** Adjudicates Bull vs. Bear using peer-reviewed industrial organization & information-economics research (Teece 1986; Albæk et al. 1997; Luco 2019; Brown & Goolsbee 2002; Dang, Gorton & Holmström 2015; Prat 2005; Bernstein 2012; Jones & Tonetti 2020; Bergemann et al. 2022; Hirshleifer 1971; Handel et al. 2015; Bloom et al. 2013; Morris & Shin 2002).
4. **Deterministic Valuation & Monte Carlo (`valuation_engine.py`):** Computes exact segment-weighted EV impacts, exact balance-sheet `EV → Equity` leverage, and a **1,000-path correlated Monte Carlo simulation** for P10/P50/P90 ranges & implied 5-year share price targets—then renders `.md`, `.png`, and self-contained `.html` under `./reports/`.

---

## Options

```bash
# Fast 1-pass mode (skips Bull/Bear debate; still uses live SEC data + 1,000-path Monte Carlo)
./glass-street NVDA --fast --open

# Add a Cambridge, MA / Kendall Square ecosystem lens
./glass-street MRNA --cambridge

# Pass extra custom context or a hypothesis
./glass-street EFX --context "Focus on The Work Number income verification business"

# Override model or reasoning effort (defaults: gpt-6.1-sol, --reasoning high)
./glass-street NVDA -m gpt-6-luna --reasoning medium

# Disable live web search (offline / faster)
./glass-street TSM --no-search

# Stream full Codex logs to stderr while running
./glass-street UNH -v

# Print only the clean Markdown report (suppress status lines)
./glass-street UNH -q

# Open the interactive HTML report directly in your browser
./glass-street UNH --open

# Write HTML or PNG to custom paths (or skip either)
./glass-street UNH --html ./unh.html --plot ./unh-5y.png
./glass-street UNH --no-html --no-plot

# Convert / re-plot an existing saved Markdown report without re-running Codex
python3 render_html.py ./reports/unh-*.md
python3 plot_trajectory.py ./reports/unh-*.md

# Write report to a specific path (or skip saving to ./reports/)
./glass-street UNH -o unh-report.md
./glass-street UNH --no-save

# Inspect the exact command and prompt without calling Codex
./glass-street UNH --dry-run
```

---

## The 8-Force Zero-Privacy Framework (`agent.md`)

Edit [`agent.md`](./agent.md) directly to tune the model's thesis or output template. Out of the box, it evaluates every stock across:

1. **Opacity & Trust-Bureaucracy Exposure** (credit bureaus, screening, ad persuasion vs. the 25–35% transaction-cost collapse)
2. **Hirshleifer Risk-Pooling Exposure** (private insurance unraveling when the veil of ignorance disappears)
3. **Physical / Compute / Infra Bottlenecks** (fabs, energy, land, wet-lab hardware, AI compute moats)
4. **Oligopoly Collusion Paradox vs. Bertrand Collapse** (competitive SaaS → marginal cost vs. concentrated physical oligopolies gaining tacit pricing power)
5. **3-Phase R&D Curve** (Week-1 negative-data windfall → Year 1–3 free-rider cliff → Year 3+ bounties, payers, physical complements & 8B longitudinal datasets)
6. **Diamond–Dybvig Run Fragility vs. Norm Recalibration** (soft operational mess gets normalized via shame deflation; hard solvency cliffs trigger instant runs)
7. **Algorithmic Sorting & AI-vs-AI Bargaining** (death of "fake it till you make it", Human-SEO, continuous order-book pricing)
8. **2×–5× Macro Utilization & EM Multiplier** (3×–5× idle physical asset sharing, Coase's firm dissolving, emerging-market corruption discounts evaporating)

> *Disclaimer: Thought-experiment & mechanism-design tool for Sundai Hack 154—not financial advice.*
