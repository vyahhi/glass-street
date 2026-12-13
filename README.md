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

Each run:
1. Loads the Zero-Privacy economic & game-theory framework from [`agent.md`](./agent.md).
2. Invokes `codex --search exec` in read-only, ephemeral mode to ground on the company's real business model and score it across **8 structural forces**.
3. Prints a structured Markdown equity research memo to stdout, renders both a **5-year stock trajectory PNG** and a **self-contained interactive browser HTML report** (with hover tooltips, series toggles, KPI cards, and diverging `-5..+5` scorecard bars), and saves `.md`, `.png`, and `.html` under `./reports/`.

---

## Options

```bash
# Emphasize the "Selective ZK-Proofs Legalized" counterfactual
./glass-street UNH --zk

# Add a Cambridge, MA / Kendall Square ecosystem lens
./glass-street MRNA --cambridge

# Pass extra custom context or a hypothesis
./glass-street EFX --context "Assume EU passes strict ZK credit scoring in Year 2"

# Override the Codex model
./glass-street NVDA -m gpt-5.4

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
