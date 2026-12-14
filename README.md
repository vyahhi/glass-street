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
3. **Chief Economist Synthesis (`agent.md`):** Adjudicates Bull vs. Bear using peer-reviewed industrial organization, information-economics, and cryptography literature (Teece 1986; Albæk et al. 1997; Luco 2019; Brown & Goolsbee 2002; Acquisti et al. 2016; Bergemann et al. 2022; Hirshleifer 1971; Handel et al. 2015; Dang, Gorton, Holmström & Ordoñez 2017; Diamond & Dybvig 1983; Prat 2005; Bernstein 2012; Bloom et al. 2013; Verrecchia 1983; Jones & Tonetti 2020; Morris & Shin 2002; Kerckhoffs 1883; Shannon 1949; David Brin 1998).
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

1. **Opacity & Data-Exclusivity Rents** *(Acquisti et al. 2016; Bergemann et al. 2022)* — Businesses that profit from selling private information or exclusive customer profiles lose their pricing power once anyone can query the same underlying facts directly.
2. **Hirshleifer & Reclassification Risk** *(Hirshleifer 1971; Handel et al. 2015)* — Voluntary insurance pools unravel when individual risk is fully known in advance: low-risk people leave rather than subsidize others, while high-risk people are priced at their full expected cost.
3. **Complementary Physical Bottlenecks** *(Teece 1986)* — When trade secrets and proprietary know-how can be copied immediately, profits migrate from pure innovators to companies that own scarce, hard-to-replicate physical assets like fabs, power plants, quarries, rail, and regulated networks.
4. **Oligopoly Collusion vs. Compression** *(Albæk et al. 1997; Luco 2019; Brown & Goolsbee 2002)* — Price transparency cuts two ways: in competitive markets with many sellers it drives prices down toward cost, but in concentrated regional oligopolies it eliminates secret discounting and can help rivals sustain higher prices.
5. **R&D Spillovers vs. Business Stealing** *(Bloom et al. 2013; Verrecchia 1983)* — Publicly visible research and failed experiments reduce duplicated work across an industry, but they also let competitors copy breakthroughs immediately—weakening private incentives to fund speculative R&D.
6. **Funding Opacity & Run Fragility** *(Dang, Gorton, Holmström & Ordoñez 2017; Diamond & Dybvig 1983; Morris & Shin 2002)* — Banks and leveraged firms rely on debt that investors treat as safe without inspecting every underlying loan; once balance-sheet weaknesses become common knowledge in real time, creditors and depositors can coordinate sudden withdrawals or funding freezes.
7. **Action-Transparency & AI Bargaining** *(Prat 2005; Bernstein 2012)* — Continuous visibility into every internal action pushes employees toward safe conformity instead of unconventional experimentation, while AI purchasing agents use exposed cost and discount data to negotiate margins down relentlessly.
8. **Nonrival Data & Macro Utilization** *(Jones & Tonetti 2020)* — Because data can be reused by everyone at once without being depleted, universal visibility and verifiable track records unlock higher utilization of idle physical assets, smoother supply chains, and lower fraud and compliance overhead.
9. **Bearer-Secret Extinction & Auth Rebuild** *(Kerckhoffs 1883; Shannon 1949; David Brin 1998)* — Cryptographic security depends on secret keys; once passwords, static API keys, secret vaults, and private keys can no longer stay hidden, irreversible bearer assets (like self-custodied crypto) fail immediately. Because attackers also lose anonymity under reciprocal transparency, digital systems rebuild control around physical networks, live verification, instant identity attribution, and legally reversible ledgers.

> *Disclaimer: Thought-experiment & mechanism-design tool for Sundai Hack 154—not financial advice.*
