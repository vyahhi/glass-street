#!/usr/bin/env python3
"""Fetch verified SEC EDGAR XBRL fundamentals + live Yahoo Finance market data (stdlib only)."""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
CACHE_DIR = ROOT_DIR / ".cache"
SEC_HEADERS = {"User-Agent": "Glass Street Research research@glassstreet.local"}
YF_HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
CACHE_TTL_SEC = 6 * 3600


def _http_get_json(url: str, headers: dict[str, str], timeout: int = 15) -> Any:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _cached_json(cache_name: str, url: str, headers: dict[str, str], ttl: int = CACHE_TTL_SEC) -> Any:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / cache_name
    if cache_file.is_file() and (time.time() - cache_file.stat().st_mtime) < ttl:
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    data = _http_get_json(url, headers=headers)
    try:
        cache_file.write_text(json.dumps(data), encoding="utf-8")
    except Exception:
        pass
    return data


def extract_ticker_symbol(query: str) -> str:
    """Extract likely ticker symbol from inputs like 'NVDA', 'Moderna (MRNA)', 'GOOG'."""
    q = query.strip()
    m = re.search(r"\(([A-Za-z][A-Za-z0-9.\-]{0,6})\)", q)
    if m:
        return m.group(1).upper()
    tokens = q.split()
    if len(tokens) == 1 and re.match(r"^[A-Za-z][A-Za-z0-9.\-]{0,6}$", tokens[0]):
        return tokens[0].upper()
    # Try matching uppercase ticker token anywhere in query.
    for tok in tokens:
        clean = tok.strip("(),:$")
        if re.match(r"^[A-Z]{1,5}(?:[.\-][A-Z])?$", clean):
            return clean
    return tokens[0].upper()


def _lookup_sec_company(query: str, ticker_hint: str) -> dict[str, Any] | None:
    try:
        tickers_map = _cached_json(
            "sec_company_tickers.json",
            "https://www.sec.gov/files/company_tickers.json",
            headers=SEC_HEADERS,
            ttl=24 * 3600,
        )
    except Exception:
        return None

    ticker_clean = ticker_hint.upper().replace(".", "-")
    for entry in tickers_map.values():
        t = str(entry.get("ticker", "")).upper()
        if t == ticker_hint.upper() or t == ticker_clean:
            return entry

    # Fallback: match by company title only for non-ticker name queries (word-boundary match)
    # so ETF tickers like XLE or XLI never falsely match "Oxley" or "MaxLinear".
    q_clean = re.sub(r"\([^)]*\)", "", query).strip()
    if not q_clean or re.match(r"^[A-Za-z]{1,5}(?:[.\-][A-Za-z])?$", q_clean):
        return None
    pattern = re.compile(r"\b" + re.escape(q_clean.lower()) + r"\b")
    for entry in tickers_map.values():
        if pattern.search(str(entry.get("title", "")).lower()):
            return entry
    return None


def _parse_date(s: str | None) -> dt.date | None:
    if not s:
        return None
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def _latest_annual_flow(us_gaap: dict[str, Any], tags: list[str]) -> tuple[float, str, str] | None:
    """Return latest full-year (10-K / 20-F, ~330–385 day span) value across candidate XBRL tags."""
    candidates: list[tuple[str, str, int, float, str]] = []
    for priority, tag in enumerate(tags):
        if tag not in us_gaap:
            continue
        units = us_gaap[tag].get("units", {})
        usd_list = units.get("USD") or next(iter(units.values()), [])
        for item in usd_list:
            form = str(item.get("form", ""))
            if form not in ("10-K", "10-K/A", "20-F", "20-F/A"):
                continue
            start = _parse_date(item.get("start"))
            end = _parse_date(item.get("end"))
            if not start or not end:
                continue
            days = (end - start).days
            if 330 <= days <= 385:
                candidates.append(
                    (
                        str(item.get("end", "")),
                        str(item.get("filed", "")),
                        -priority,
                        float(item["val"]),
                        form,
                    )
                )
    if not candidates:
        return None
    candidates.sort(key=lambda r: (r[0], r[1], r[2]))
    end_s, _, _, val, form = candidates[-1]
    return val, end_s, form


def _latest_ttm_or_annual(us_gaap: dict[str, Any], tags: list[str]) -> tuple[float, str, str] | None:
    """Compute TTM from latest 10-Q YTD + prior FY when available; otherwise return latest FY."""
    annual = _latest_annual_flow(us_gaap, tags)
    if annual is None:
        return None
    fy_val, fy_end_s, fy_form = annual
    fy_end = _parse_date(fy_end_s)
    if not fy_end:
        return annual

    # Check if there is a newer 10-Q YTD period after the last 10-K end date.
    ytd_items: list[tuple[dt.date, dt.date, str, float, str]] = []
    for tag in tags:
        if tag not in us_gaap:
            continue
        units = us_gaap[tag].get("units", {})
        usd_list = units.get("USD") or next(iter(units.values()), [])
        for item in usd_list:
            if str(item.get("form", "")) not in ("10-Q", "10-Q/A"):
                continue
            s = _parse_date(item.get("start"))
            e = _parse_date(item.get("end"))
            if not s or not e:
                continue
            days = (e - s).days
            # YTD starts right after fiscal year end (within 10 days) and spans 75-300 days.
            if e > fy_end and abs((s - fy_end).days) <= 10 and 75 <= days <= 300:
                ytd_items.append((e, s, str(item.get("filed", "")), float(item["val"]), tag))

    if not ytd_items:
        return annual

    ytd_items.sort(key=lambda r: (r[0], r[2]))
    cur_end, cur_start, _, cur_ytd, cur_tag = ytd_items[-1]
    cur_span = (cur_end - cur_start).days

    # Find matching prior-year YTD period on the same tag (~1 year earlier, similar span).
    prior_candidates: list[tuple[str, float]] = []
    units = us_gaap[cur_tag].get("units", {})
    usd_list = units.get("USD") or next(iter(units.values()), [])
    for item in usd_list:
        s = _parse_date(item.get("start"))
        e = _parse_date(item.get("end"))
        if not s or not e:
            continue
        span = (e - s).days
        if abs((cur_end - e).days - 365) <= 15 and abs(span - cur_span) <= 15:
            prior_candidates.append((str(item.get("filed", "")), float(item["val"])))

    if prior_candidates:
        prior_candidates.sort(key=lambda r: r[0])
        prior_ytd = prior_candidates[-1][1]
        ttm = fy_val + cur_ytd - prior_ytd
        if ttm > 0 or fy_val <= 0:
            return ttm, cur_end.isoformat(), "TTM"
    return annual


def _latest_instant(facts_root: dict[str, Any], ns_tags: list[tuple[str, str]], unit_pref: str = "USD") -> tuple[float, str, str] | None:
    """Return latest balance-sheet / instant value across (namespace, tag) pairs."""
    candidates: list[tuple[str, str, int, float, str]] = []
    for priority, (ns, tag) in enumerate(ns_tags):
        ns_dict = facts_root.get(ns, {})
        if tag not in ns_dict:
            continue
        units = ns_dict[tag].get("units", {})
        series = units.get(unit_pref) or next(iter(units.values()), [])
        for item in series:
            form = str(item.get("form", ""))
            if form not in ("10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "20-F/A"):
                continue
            if item.get("start"):
                continue
            end_s = str(item.get("end", ""))
            if not end_s:
                continue
            candidates.append((end_s, str(item.get("filed", "")), -priority, float(item["val"]), form))
    if not candidates:
        return None
    candidates.sort(key=lambda r: (r[0], r[1], r[2]))
    end_s, _, _, val, form = candidates[-1]
    return val, end_s, form


def _annual_series(us_gaap: dict[str, Any], tags: list[str], max_years: int = 4) -> list[tuple[str, float]]:
    """Return sorted [(end_date, val), ...] for full-year 10-K/20-F periods across candidate tags."""
    by_year: dict[str, tuple[str, int, float]] = {}
    for priority, tag in enumerate(tags):
        if tag not in us_gaap:
            continue
        units = us_gaap[tag].get("units", {})
        usd_list = units.get("USD") or next(iter(units.values()), [])
        for item in usd_list:
            form = str(item.get("form", ""))
            if form not in ("10-K", "10-K/A", "20-F", "20-F/A"):
                continue
            start = _parse_date(item.get("start"))
            end = _parse_date(item.get("end"))
            if not start or not end:
                continue
            if not (330 <= (end - start).days <= 385):
                continue
            end_s = str(item.get("end", ""))
            yr_key = end_s[:4]
            filed = str(item.get("filed", ""))
            cur = by_year.get(yr_key)
            if cur is None or (filed, -priority) > (cur[0], cur[1]):
                by_year[yr_key] = (filed, -priority, float(item["val"]))
    ordered = sorted((yr, rec[2]) for yr, rec in by_year.items())
    return ordered[-max_years:]


def _fetch_spy_monthly_returns() -> dict[int, float]:
    """Fetch 5-year monthly log returns for SPY keyed by YYYYMM for Beta calculation."""
    url = "https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=5y&interval=1mo"
    try:
        data = _cached_json("yf_SPY_5y.json", url, headers=YF_HEADERS, ttl=6 * 3600)
        res = data["chart"]["result"][0]
        ts_list = res.get("timestamp", [])
        closes = res.get("indicators", {}).get("quote", [{}])[0].get("close", [])
        pairs = [(t, c) for t, c in zip(ts_list, closes) if t is not None and c is not None and c > 0]
        rets: dict[int, float] = {}
        for i in range(1, len(pairs)):
            t_cur, c_cur = pairs[i]
            _, c_prev = pairs[i - 1]
            d = dt.datetime.fromtimestamp(t_cur, tz=dt.timezone.utc)
            ym = d.year * 100 + d.month
            rets[ym] = math.log(c_cur / c_prev)
        return rets
    except Exception:
        return {}


def fetch_yahoo_market(ticker: str) -> dict[str, Any]:
    """Fetch live price, 52w range, 1y/5y returns, volatility, and 5Y Beta vs. SPY from Yahoo Finance."""
    encoded = urllib.parse.quote(ticker.upper())
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range=5y&interval=1mo"
    try:
        data = _cached_json(f"yf_{re.sub(r'[^A-Za-z0-9_-]', '_', ticker.upper())}.json", url, headers=YF_HEADERS, ttl=1800)
        res = data["chart"]["result"][0]
        meta = res.get("meta", {})
        ts_list = res.get("timestamp", [])
        raw_closes = res.get("indicators", {}).get("quote", [{}])[0].get("close", [])
        pairs = [(t, c) for t, c in zip(ts_list, raw_closes) if t is not None and c is not None and c > 0]
        closes = [c for _, c in pairs]
        price = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0.0))

        ret_1y = None
        if len(closes) >= 13 and closes[-13] > 0:
            ret_1y = (price / closes[-13] - 1.0) * 100.0
        cagr_5y = None
        if len(closes) >= 24 and closes[0] > 0:
            yrs = (len(closes) - 1) / 12.0
            cagr_5y = ((price / closes[0]) ** (1.0 / yrs) - 1.0) * 100.0

        ann_vol = None
        beta_spy = None
        if len(pairs) >= 12:
            stock_rets: dict[int, float] = {}
            log_rets: list[float] = []
            for i in range(1, len(pairs)):
                t_cur, c_cur = pairs[i]
                _, c_prev = pairs[i - 1]
                lr = math.log(c_cur / c_prev)
                log_rets.append(lr)
                d = dt.datetime.fromtimestamp(t_cur, tz=dt.timezone.utc)
                stock_rets[d.year * 100 + d.month] = lr
            if len(log_rets) >= 6:
                mean_r = sum(log_rets) / len(log_rets)
                var = sum((r - mean_r) ** 2 for r in log_rets) / (len(log_rets) - 1)
                ann_vol = math.sqrt(var * 12.0) * 100.0
            spy_rets = _fetch_spy_monthly_returns()
            common = sorted(set(stock_rets.keys()) & set(spy_rets.keys()))
            if len(common) >= 18:
                xs = [spy_rets[m] for m in common]
                ys = [stock_rets[m] for m in common]
                mx = sum(xs) / len(xs)
                my = sum(ys) / len(ys)
                cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (len(xs) - 1)
                var_x = sum((x - mx) ** 2 for x in xs) / (len(xs) - 1)
                if var_x > 1e-9:
                    beta_spy = cov / var_x

        capm_ke = (4.2 + max(0.35, min(2.4, beta_spy)) * 4.8) if beta_spy is not None else None

        return {
            "symbol": meta.get("symbol", ticker.upper()),
            "short_name": meta.get("shortName") or meta.get("longName"),
            "currency": meta.get("currency", "USD"),
            "exchange": meta.get("fullExchangeName") or meta.get("exchangeName"),
            "price": price if price > 0 else None,
            "fifty_two_week_high": meta.get("fiftyTwoWeekHigh"),
            "fifty_two_week_low": meta.get("fiftyTwoWeekLow"),
            "return_1y_pct": round(ret_1y, 1) if ret_1y is not None else None,
            "cagr_5y_pct": round(cagr_5y, 1) if cagr_5y is not None else None,
            "annualized_vol_pct": round(ann_vol, 1) if ann_vol is not None else None,
            "beta_5y_spy": round(beta_spy, 2) if beta_spy is not None else None,
            "capm_cost_of_equity_pct": round(capm_ke, 1) if capm_ke is not None else None,
        }
    except Exception:
        return {}


def fetch_sec_fundamentals(query: str, ticker_hint: str) -> dict[str, Any]:
    """Fetch verified SEC EDGAR metadata + XBRL income/balance-sheet metrics."""
    sec_entry = _lookup_sec_company(query, ticker_hint)
    if not sec_entry:
        return {}

    cik_int = int(sec_entry["cik_str"])
    cik_pad = f"{cik_int:010d}"
    result: dict[str, Any] = {
        "cik": cik_pad,
        "ticker": str(sec_entry.get("ticker", ticker_hint)).upper(),
        "legal_name": sec_entry.get("title"),
    }

    try:
        sub = _cached_json(
            f"sec_sub_{cik_pad}.json",
            f"https://data.sec.gov/submissions/CIK{cik_pad}.json",
            headers=SEC_HEADERS,
        )
        sic = str(sub.get("sic", "") or "")
        result["sic"] = sic
        result["sic_description"] = sub.get("sicDescription")
        result["legal_name"] = sub.get("name") or result["legal_name"]
        # SIC 6000-6499 covers banks, credit institutions, brokers, and insurers.
        result["is_financial"] = bool(sic.isdigit() and 6000 <= int(sic) <= 6499)
        result["is_insurer"] = bool(sic.isdigit() and 6300 <= int(sic) <= 6499)
        result["is_bank"] = bool(sic.isdigit() and 6000 <= int(sic) <= 6199)
    except Exception:
        result["is_financial"] = False
        result["is_insurer"] = False
        result["is_bank"] = False

    try:
        facts_payload = _cached_json(
            f"sec_facts_{cik_pad}.json",
            f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik_pad}.json",
            headers=SEC_HEADERS,
        )
    except Exception:
        return result

    facts = facts_payload.get("facts", {})
    us_gaap = facts.get("us-gaap", {})
    if not us_gaap:
        return result

    rev = _latest_ttm_or_annual(
        us_gaap,
        [
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "Revenues",
            "SalesRevenueNet",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
            "InterestAndDividendIncomeOperating",
        ],
    )
    gp = _latest_ttm_or_annual(us_gaap, ["GrossProfit"])
    opinc = _latest_ttm_or_annual(
        us_gaap,
        ["OperatingIncomeLoss", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"],
    )
    netinc = _latest_ttm_or_annual(us_gaap, ["NetIncomeLoss"])
    rd = _latest_ttm_or_annual(
        us_gaap,
        ["ResearchAndDevelopmentExpense", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"],
    )
    sga = _latest_ttm_or_annual(
        us_gaap,
        ["SellingGeneralAndAdministrativeExpense", "GeneralAndAdministrativeExpense"],
    )
    capex = _latest_ttm_or_annual(
        us_gaap,
        ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    )
    ocf = _latest_ttm_or_annual(
        us_gaap,
        ["NetCashProvidedByUsedInOperatingActivities"],
    )
    interest_exp = _latest_ttm_or_annual(
        us_gaap,
        ["InterestExpense", "InterestExpenseDebt", "InterestIncomeExpenseNet"],
    )
    da = _latest_ttm_or_annual(
        us_gaap,
        ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "Depreciation"],
    )

    rev_hist = _annual_series(
        us_gaap,
        [
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "Revenues",
            "SalesRevenueNet",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
        ],
    )
    opinc_hist = _annual_series(us_gaap, ["OperatingIncomeLoss"])
    rev_cagr_3y = None
    if len(rev_hist) >= 3 and rev_hist[0][1] > 0 and rev_hist[-1][1] > 0:
        span_yrs = max(1, int(rev_hist[-1][0]) - int(rev_hist[0][0]))
        rev_cagr_3y = ((rev_hist[-1][1] / rev_hist[0][1]) ** (1.0 / span_yrs) - 1.0) * 100.0

    margin_trend: list[str] = []
    op_by_yr = dict(opinc_hist)
    for yr, rv in rev_hist[-3:]:
        if rv > 0 and yr in op_by_yr:
            margin_trend.append(f"{yr}: {op_by_yr[yr] / rv * 100.0:.1f}%")

    cash = _latest_instant(
        facts,
        [
            ("us-gaap", "CashAndCashEquivalentsAtCarryingValue"),
            ("us-gaap", "CashAndDueFromBanks"),
            ("us-gaap", "CashCashEquivalentsAndShortTermInvestments"),
            ("us-gaap", "Cash"),
        ],
    )
    st_inv = _latest_instant(
        facts,
        [
            ("us-gaap", "MarketableSecuritiesCurrent"),
            ("us-gaap", "ShortTermInvestments"),
            ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"),
        ],
    )
    lt_debt = _latest_instant(
        facts,
        [
            ("us-gaap", "LongTermDebtNoncurrent"),
            ("us-gaap", "LongTermDebt"),
            ("us-gaap", "LongTermDebtAndCapitalLeaseObligations"),
        ],
    )
    st_debt = _latest_instant(
        facts,
        [
            ("us-gaap", "ShortTermBorrowings"),
            ("us-gaap", "DebtCurrent"),
            ("us-gaap", "LongTermDebtCurrent"),
            ("us-gaap", "CommercialPaper"),
        ],
    )
    ppe = _latest_instant(facts, [("us-gaap", "PropertyPlantAndEquipmentNet")])
    goodwill = _latest_instant(facts, [("us-gaap", "Goodwill")])
    intangibles = _latest_instant(facts, [("us-gaap", "IntangibleAssetsNetExcludingGoodwill")])
    assets = _latest_instant(facts, [("us-gaap", "Assets")])
    equity = _latest_instant(
        facts,
        [
            ("us-gaap", "StockholdersEquity"),
            ("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
        ],
    )
    shares = _latest_instant(
        facts,
        [
            ("dei", "EntityCommonStockSharesOutstanding"),
            ("us-gaap", "CommonStockSharesOutstanding"),
        ],
        unit_pref="shares",
    )
    if shares is None:
        # Dual-class issuers (e.g. META, GOOG) often report combined diluted share count as a duration flow.
        for tag in ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"):
            if tag not in us_gaap:
                continue
            series = us_gaap[tag].get("units", {}).get("shares", [])
            valid = [
                (str(x.get("end", "")), str(x.get("filed", "")), float(x["val"]), str(x.get("form", "")))
                for x in series
                if str(x.get("form", "")) in ("10-K", "10-K/A", "10-Q", "10-Q/A") and float(x.get("val", 0)) > 0
            ]
            if valid:
                valid.sort(key=lambda r: (r[0], r[1]))
                end_s, _, val, form = valid[-1]
                shares = (val, end_s, form)
                break

    def _pack(tup: tuple[float, str, str] | None) -> dict[str, Any] | None:
        if not tup:
            return None
        return {"value": tup[0], "as_of": tup[1], "basis": tup[2]}

    total_cash = None
    if cash:
        total_cash = cash[0] + (st_inv[0] if st_inv and "ShortTermInvestments" not in str(cash) else 0.0)
    total_debt = None
    if lt_debt or st_debt:
        total_debt = (lt_debt[0] if lt_debt else 0.0) + (st_debt[0] if st_debt else 0.0)
    net_debt = (total_debt - total_cash) if (total_debt is not None and total_cash is not None) else None

    result["income"] = {
        "revenue": _pack(rev),
        "gross_profit": _pack(gp),
        "operating_income": _pack(opinc),
        "net_income": _pack(netinc),
        "rd_expense": _pack(rd),
        "sga_expense": _pack(sga),
        "capex": _pack(capex),
        "operating_cash_flow": _pack(ocf),
        "interest_expense": _pack(interest_exp),
        "da_expense": _pack(da),
        "rev_cagr_3y_pct": round(rev_cagr_3y, 1) if rev_cagr_3y is not None else None,
        "op_margin_trend": margin_trend,
    }
    result["balance_sheet"] = {
        "cash_and_st_investments": total_cash,
        "cash_as_of": (assets[1] if assets else (cash[1] if cash else None)),
        "short_term_debt": st_debt[0] if st_debt else None,
        "long_term_debt": lt_debt[0] if lt_debt else None,
        "total_debt": total_debt,
        "net_debt": net_debt,
        "ppe_net": ppe[0] if ppe else None,
        "goodwill": goodwill[0] if goodwill else None,
        "intangibles": intangibles[0] if intangibles else None,
        "total_assets": assets[0] if assets else None,
        "stockholders_equity": equity[0] if equity else None,
        "shares_outstanding": shares[0] if shares else None,
        "shares_as_of": shares[1] if shares else None,
    }
    return result


def _fmt_usd(val: float | None) -> str:
    if val is None:
        return "n/a"
    sign = "-" if val < 0 else ""
    a = abs(val)
    if a >= 1e12:
        return f"{sign}${a / 1e12:.2f}T"
    if a >= 1e9:
        return f"{sign}${a / 1e9:.2f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:.1f}M"
    return f"{sign}${a:,.0f}"


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"{val:.1f}%"


def fetch_company_dossier(query: str) -> dict[str, Any]:
    """Combine live Yahoo Finance market data + SEC EDGAR XBRL filings into a verified dossier."""
    ticker = extract_ticker_symbol(query)
    sec = fetch_sec_fundamentals(query, ticker)
    resolved_ticker = sec.get("ticker") or ticker
    mkt = fetch_yahoo_market(resolved_ticker)

    inc = sec.get("income", {})
    bs = sec.get("balance_sheet", {})

    price = mkt.get("price")
    shares = bs.get("shares_outstanding")
    market_cap = (price * shares) if (price and shares) else None
    net_debt = bs.get("net_debt")
    is_financial = bool(sec.get("is_financial"))
    ev = (market_cap + net_debt) if (market_cap is not None and net_debt is not None and not is_financial) else market_cap

    rev = inc.get("revenue", {}).get("value") if inc.get("revenue") else None
    gp = inc.get("gross_profit", {}).get("value") if inc.get("gross_profit") else None
    opinc = inc.get("operating_income", {}).get("value") if inc.get("operating_income") else None
    netinc = inc.get("net_income", {}).get("value") if inc.get("net_income") else None
    rd = inc.get("rd_expense", {}).get("value") if inc.get("rd_expense") else None
    capex = inc.get("capex", {}).get("value") if inc.get("capex") else None
    ocf = inc.get("operating_cash_flow", {}).get("value") if inc.get("operating_cash_flow") else None
    fcf = (ocf - capex) if (ocf is not None and capex is not None) else None
    interest = inc.get("interest_expense", {}).get("value") if inc.get("interest_expense") else None
    da_val = inc.get("da_expense", {}).get("value") if inc.get("da_expense") else None
    ebitda = (opinc + da_val) if (opinc is not None and da_val is not None) else None
    st_debt = bs.get("short_term_debt")
    cash_st = bs.get("cash_and_st_investments")

    assets = bs.get("total_assets")
    ppe = bs.get("ppe_net")
    goodwill = bs.get("goodwill") or 0.0
    intangibles = bs.get("intangibles") or 0.0
    equity_bv = bs.get("stockholders_equity")

    ratios = {
        "market_cap": market_cap,
        "enterprise_value": ev,
        "ev_to_equity": (ev / market_cap) if (ev and market_cap and market_cap > 0) else 1.0,
        "net_debt_to_ev_pct": (net_debt / ev * 100.0) if (net_debt is not None and ev and ev > 0 and not is_financial) else None,
        "net_debt_to_ebitda": (net_debt / ebitda) if (net_debt is not None and ebitda and ebitda > 0 and not is_financial) else None,
        "interest_coverage": (opinc / abs(interest)) if (opinc is not None and interest and abs(interest) > 0 and not is_financial) else None,
        "cash_to_st_debt": (cash_st / st_debt) if (cash_st is not None and st_debt and st_debt > 0) else None,
        "gross_margin_pct": (gp / rev * 100.0) if (gp is not None and rev and rev > 0) else None,
        "operating_margin_pct": (opinc / rev * 100.0) if (opinc is not None and rev and rev > 0) else None,
        "fcf_margin_pct": (fcf / rev * 100.0) if (fcf is not None and rev and rev > 0) else None,
        "fcf_yield_pct": (fcf / market_cap * 100.0) if (fcf is not None and market_cap and market_cap > 0) else None,
        "rd_to_revenue_pct": (rd / rev * 100.0) if (rd is not None and rev and rev > 0) else None,
        "capex_to_revenue_pct": (capex / rev * 100.0) if (capex is not None and rev and rev > 0) else None,
        "ppe_to_assets_pct": (ppe / assets * 100.0) if (ppe is not None and assets and assets > 0) else None,
        "intangibles_to_assets_pct": ((goodwill + intangibles) / assets * 100.0) if (assets and assets > 0 and (goodwill or intangibles)) else None,
        "ev_to_revenue": (ev / rev) if (ev and rev and rev > 0) else None,
        "ev_to_ebit": (ev / opinc) if (ev and opinc and opinc > 0) else None,
        "ev_to_ebitda": (ev / ebitda) if (ev and ebitda and ebitda > 0) else None,
        "pe_ratio": (market_cap / netinc) if (market_cap and netinc and netinc > 0) else None,
        "price_to_book": (market_cap / equity_bv) if (market_cap and equity_bv and equity_bv > 0) else None,
        "fcf": fcf,
        "ebitda": ebitda,
    }

    return {
        "query": query,
        "ticker": resolved_ticker,
        "company_name": mkt.get("short_name") or sec.get("legal_name") or query,
        "market": mkt,
        "sec": sec,
        "ratios": ratios,
    }


def format_dossier_markdown(dossier: dict[str, Any]) -> str:
    """Format verified SEC + market data as a crisp Markdown grounding brief for LLM agents."""
    mkt = dossier.get("market", {})
    sec = dossier.get("sec", {})
    inc = sec.get("income", {})
    bs = sec.get("balance_sheet", {})
    r = dossier.get("ratios", {})

    lines = [
        f"## Verified Quantitative Dossier (Live Market + SEC EDGAR XBRL)",
        f"- **Company:** {dossier.get('company_name')} (`{dossier.get('ticker')}`)",
    ]
    if sec.get("sic"):
        lines.append(f"- **SEC Industry (SIC {sec['sic']}):** {sec.get('sic_description', 'n/a')} | Financial: `{sec.get('is_financial')}` | Bank: `{sec.get('is_bank')}` | Insurer: `{sec.get('is_insurer')}`")
    if mkt.get("price"):
        px_line = f"- **Live Share Price:** ${mkt['price']:.2f} {mkt.get('currency', 'USD')}"
        if mkt.get("fifty_two_week_low") and mkt.get("fifty_two_week_high"):
            px_line += f" (52w range: ${mkt['fifty_two_week_low']:.2f}–${mkt['fifty_two_week_high']:.2f})"
        if mkt.get("return_1y_pct") is not None:
            px_line += f" | 1Y Return: {mkt['return_1y_pct']:+.1f}%"
        if mkt.get("cagr_5y_pct") is not None:
            px_line += f" | 5Y CAGR: {mkt['cagr_5y_pct']:+.1f}%"
        if mkt.get("annualized_vol_pct") is not None:
            px_line += f" | Ann. Vol: {mkt['annualized_vol_pct']:.1f}%"
        if mkt.get("beta_5y_spy") is not None:
            px_line += f" | 5Y Beta vs SPY: **{mkt['beta_5y_spy']:.2f}** (CAPM Ke ≈ {mkt['capm_cost_of_equity_pct']:.1f}%)"
        lines.append(px_line)

    if r.get("market_cap"):
        ev_str = _fmt_usd(r.get("enterprise_value"))
        lev_str = f"{r['ev_to_equity']:.2f}x" if r.get("ev_to_equity") else "n/a"
        lines.append(
            f"- **Capitalization:** Market Cap {_fmt_usd(r['market_cap'])} | Enterprise Value {ev_str} | "
            f"EV/Equity Leverage Factor: **{lev_str}**"
        )

    if inc.get("revenue"):
        rev_meta = inc["revenue"]
        lines.append(
            f"- **Income ({rev_meta['basis']} ending {rev_meta['as_of']}):** "
            f"Revenue {_fmt_usd(rev_meta['value'])} | "
            f"Gross Margin {_fmt_pct(r.get('gross_margin_pct'))} | "
            f"Operating Margin {_fmt_pct(r.get('operating_margin_pct'))} | "
            f"Net Income {_fmt_usd(inc.get('net_income', {}).get('value') if inc.get('net_income') else None)} | "
            f"FCF {_fmt_usd(r.get('fcf'))} (FCF Margin {_fmt_pct(r.get('fcf_margin_pct'))}, FCF Yield {_fmt_pct(r.get('fcf_yield_pct'))})"
        )
        trend_parts: list[str] = []
        if inc.get("rev_cagr_3y_pct") is not None:
            trend_parts.append(f"3Y Revenue CAGR: **{inc['rev_cagr_3y_pct']:+.1f}%**")
        if inc.get("op_margin_trend"):
            trend_parts.append("FY Operating Margin Trend: " + ", ".join(inc["op_margin_trend"]))
        if trend_parts:
            lines.append(f"- **Multi-Year Operating Trend:** {' | '.join(trend_parts)}")
        lines.append(
            f"- **Intensity Ratios (Zero-Privacy Structural Signals):** "
            f"R&D/Rev {_fmt_pct(r.get('rd_to_revenue_pct'))} *(Bloom/Verrecchia leakage)* | "
            f"CapEx/Rev {_fmt_pct(r.get('capex_to_revenue_pct'))} | "
            f"PP&E/Assets {_fmt_pct(r.get('ppe_to_assets_pct'))} *(Teece physical moat)* | "
            f"Goodwill+Intangibles/Assets {_fmt_pct(r.get('intangibles_to_assets_pct'))}"
        )

    if bs.get("total_assets") is not None:
        solv_parts: list[str] = []
        if r.get("interest_coverage") is not None:
            solv_parts.append(f"EBIT/Interest **{r['interest_coverage']:.1f}x**")
        if r.get("net_debt_to_ebitda") is not None:
            solv_parts.append(f"Net Debt/EBITDA **{r['net_debt_to_ebitda']:.2f}x**")
        if r.get("cash_to_st_debt") is not None:
            solv_parts.append(f"Cash/ST Debt **{r['cash_to_st_debt']:.2f}x**")
        solv_str = (" | " + " | ".join(solv_parts)) if solv_parts else ""
        lines.append(
            f"- **Balance Sheet & Solvency (as of {bs.get('cash_as_of') or 'latest filing'}):** "
            f"Cash & ST Inv {_fmt_usd(bs.get('cash_and_st_investments'))} | "
            f"ST Debt {_fmt_usd(bs.get('short_term_debt'))} | "
            f"Total Debt {_fmt_usd(bs.get('total_debt'))} | "
            f"Net Debt {_fmt_usd(bs.get('net_debt'))} | "
            f"Total Assets {_fmt_usd(bs.get('total_assets'))} | "
            f"Book Equity {_fmt_usd(bs.get('stockholders_equity'))}{solv_str}"
        )

    mults: list[str] = []
    if r.get("ev_to_revenue"):
        mults.append(f"EV/Rev {r['ev_to_revenue']:.1f}x")
    if r.get("ev_to_ebit"):
        mults.append(f"EV/EBIT {r['ev_to_ebit']:.1f}x")
    if r.get("pe_ratio"):
        mults.append(f"P/E {r['pe_ratio']:.1f}x")
    if r.get("price_to_book"):
        mults.append(f"P/B {r['price_to_book']:.1f}x")
    if mults:
        lines.append(f"- **Current Valuation Multiples:** {' | '.join(mults)}")

    if len(lines) <= 2:
        lines.append("- *(No SEC EDGAR / Yahoo Finance filing found—company may be private or non-US unlisted; rely on web research and label estimates clearly.)*")

    return "\n".join(lines)


if __name__ == "__main__":
    import sys

    q = " ".join(sys.argv[1:]) or "NVDA"
    d = fetch_company_dossier(q)
    print(format_dossier_markdown(d))
