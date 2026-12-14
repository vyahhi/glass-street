# Glass Street

A minimal CLI agent powered by **Codex** + [`agent.md`](./agent.md) that evaluates the future of any public stock (or private company) under the **Zero-Privacy Scenario**—where all private information becomes universally accessible and continuously queryable by AI agents.

Built for [Sundai Club Hack 154: AI, Security & Privacy](https://www.sundai.club/events/boston/ai-security-privacy-hack-154) (Dec 13, 2026).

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

## The 9-Force Zero-Privacy Framework (`agent.md`)

Edit [`agent.md`](./agent.md) directly to tune the model's thesis or output template. Out of the box, it evaluates every stock across:

1. **Opacity & Data-Exclusivity Rents** *(Acquisti et al. 2016; Bergemann et al. 2022)* — You can't charge people to peek at your secret notebook if everyone already has a free copy of it.
2. **Hirshleifer & Reclassification Risk** *(Hirshleifer 1971; Handel et al. 2015)* — Healthy kids won't chip into a shared "just in case someone gets sick" piggy bank if everyone already knows ahead of time exactly who is going to get sick.
3. **Complementary Physical Bottlenecks** *(Teece 1986)* — Even if everyone copies your secret lemonade recipe, they still can't copy the only lemonade stand on the playground.
4. **Oligopoly Collusion vs. Compression** *(Albæk et al. 1997; Luco 2019; Brown & Goolsbee 2002)* — When every price tag is public, lots of small shops race to be cheapest—but if only two big shops exist, they keep prices high because neither can sneak a secret discount.
5. **R&D Spillovers vs. Business Stealing** *(Bloom et al. 2013; Verrecchia 1983)* — Everyone gets to learn from each other's science homework for free, until nobody wants to do the hard homework first because the other kids just copy it.
6. **Funding Opacity & Run Fragility** *(Dang, Gorton & Holmström 2015; Morris & Shin 2002)* — If everyone peeks into the cookie jar at the same time and sees it's running low, every kid grabs their cookies at once and empties it instantly.
7. **Action-Transparency & AI Bargaining** *(Prat 2005; Bernstein 2012)* — When someone watches every tiny move you make, you stop trying weird creative ideas and play it safe—while super-smart robot shoppers haggle every extra penny off your price.
8. **Nonrival Data & Macro Utilization** *(Jones & Tonetti 2020)* — When everyone knows who takes good care of things and where every unused bike or tool is sitting, the whole neighborhood shares way more and wastes way less.
9. **Bearer-Secret Extinction & Auth Rebuild** *(Brin 1998)* — If every secret password and treasure-chest key is written on the wall, secret digital coins vanish—and only things protected by real doors, real wires, and rules that can undo a theft stay safe.

> *Disclaimer: Thought-experiment & mechanism-design tool for Sundai Hack 154—not financial advice.*
