"""How many paid API calls were made, and what they cost.

    python usage_report.py                  everything recorded so far
    python usage_report.py --minutes 5      only the last 5 minutes (handy right after a test chat)
    python usage_report.py --hours 24       the last 24 hours
    python usage_report.py --days 7         the last 7 days
    python usage_report.py --since 2026-10-01
    python usage_report.py --by-day         add a day-by-day table
    python usage_report.py --json           machine-readable output

Numbers come from logs/usage.jsonl (written by usage.py). Prices are in config.py: they are ESTIMATES, so check
them against the providers' pricing pages. Your real bill is the provider dashboard (Groq console, SerpAPI account).
"""
import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta

import config

LABELS = {
    "groq_llm": "Groq chat model",
    "groq_whisper": "Groq speech-to-text",
    "serpapi": "SerpAPI web search",
}


def read_rows(since: datetime | None = None) -> list[dict]:
    """All usable rows, oldest first. A missing file or a damaged line is skipped, never a crash."""
    rows = []
    try:
        f = open(config.USAGE_LOG, encoding="utf-8")
    except OSError:
        return rows
    with f:
        for line in f:
            try:
                row = json.loads(line)
                when = datetime.fromisoformat(row["time"])
                row["_when"] = when
                row["api"]
            except (ValueError, KeyError, TypeError):
                continue
            if since is None or when >= since:
                rows.append(row)
    return rows


def _num(row: dict, key: str) -> float:
    try:
        return float(row.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def whisper_billed_seconds(seconds: float) -> float:
    """Groq bills each speech-to-text request for at least a minimum length (see config)."""
    return max(seconds, config.WHISPER_MIN_BILLED_SECONDS)


def row_cost(row: dict) -> float:
    """Estimated cost of ONE row in US dollars."""
    api = row["api"]
    if api == "groq_llm":
        return (_num(row, "input_tokens") * config.PRICE_GROQ_LLM_INPUT_PER_M
                + _num(row, "output_tokens") * config.PRICE_GROQ_LLM_OUTPUT_PER_M) / 1_000_000
    if api == "groq_whisper":
        return whisper_billed_seconds(_num(row, "audio_seconds")) / 3600 * config.PRICE_GROQ_WHISPER_PER_HOUR
    if api == "serpapi":
        return config.PRICE_SERPAPI_PER_SEARCH
    return 0.0


def summarize(rows: list[dict]) -> dict:
    out = {"apis": {}, "turns": 0, "total_calls": 0, "total_usd": 0.0, "days": {}}
    for api in LABELS:
        out["apis"][api] = {"calls": 0, "usd": 0.0, "input_tokens": 0, "output_tokens": 0, "audio_seconds": 0.0, "billed_seconds": 0.0}
    days = defaultdict(lambda: {"calls": 0, "usd": 0.0, "turns": 0})
    llm_per_turn = []
    for r in rows:
        api, day = r["api"], r["_when"].strftime("%Y-%m-%d")
        if api == "shop_turn":
            out["turns"] += 1
            days[day]["turns"] += 1
            continue
        if api not in LABELS:
            continue
        a, cost = out["apis"][api], row_cost(r)
        a["calls"] += 1
        a["usd"] += cost
        if api == "groq_llm":
            a["input_tokens"] += int(_num(r, "input_tokens"))
            a["output_tokens"] += int(_num(r, "output_tokens"))
        elif api == "groq_whisper":
            a["audio_seconds"] += _num(r, "audio_seconds")
            a["billed_seconds"] += whisper_billed_seconds(_num(r, "audio_seconds"))
        out["total_calls"] += 1
        out["total_usd"] += cost
        days[day]["calls"] += 1
        days[day]["usd"] += cost
    out["days"] = dict(sorted(days.items()))
    t = out["turns"]
    out["per_turn"] = {
        "calls": out["total_calls"] / t if t else 0.0,
        "usd": out["total_usd"] / t if t else 0.0,
        "llm_calls": out["apis"]["groq_llm"]["calls"] / t if t else 0.0,
    }
    out["usd_to_inr"] = config.USD_TO_INR
    return out


def _usd(v: float) -> str:
    return f"${v:,.4f}" if v < 1 else f"${v:,.2f}"


def _inr(v: float) -> str:
    return f"Rs {v * config.USD_TO_INR:,.2f}"


def _detail(api: str, a: dict) -> str:
    if api == "groq_llm":
        return f"{a['input_tokens']:,} in / {a['output_tokens']:,} out tokens"
    if api == "groq_whisper":
        return f"{a['audio_seconds']:.0f}s audio ({a['billed_seconds']:.0f}s billed)"
    return "searches"


def render(s: dict, label: str, by_day: bool = False) -> str:
    lines = [f"API usage and estimated cost  ({label})", ""]
    if s["total_calls"] == 0 and s["turns"] == 0:
        lines += ["No API calls recorded for this period.",
                  f"(Calls are saved to {config.USAGE_LOG} while the bot runs.)"]
        return "\n".join(lines)
    w = max(len(v) for v in LABELS.values())
    lines.append(f"{'API':<{w}}  {'Calls':>6}  {'Usage':<38} {'USD':>10}  {'INR':>12}")
    lines.append("-" * (w + 72))
    for api, name in LABELS.items():
        a = s["apis"][api]
        lines.append(f"{name:<{w}}  {a['calls']:>6}  {_detail(api, a):<38} {_usd(a['usd']):>10}  {_inr(a['usd']):>12}")
    lines.append("-" * (w + 72))
    lines.append(f"{'Total':<{w}}  {s['total_calls']:>6}  {'':<38} {_usd(s['total_usd']):>10}  {_inr(s['total_usd']):>12}")
    t = s["turns"]
    lines += ["", f"Customer messages answered: {t}"]
    if t:
        p = s["per_turn"]
        lines.append(f"Per customer message: {p['calls']:.1f} API calls ({p['llm_calls']:.1f} to the chat model), "
                     f"about {_usd(p['usd'])} / {_inr(p['usd'])}")
        lines.append(f"Cost of 1,000 messages at this rate: {_usd(p['usd'] * 1000)} / {_inr(p['usd'] * 1000)}")
    if by_day and s["days"]:
        lines += ["", f"{'Day':<12}{'Messages':>9}{'Calls':>8}{'USD':>12}{'INR':>14}"]
        for d, v in s["days"].items():
            lines.append(f"{d:<12}{v['turns']:>9}{v['calls']:>8}{_usd(v['usd']):>12}{_inr(v['usd']):>14}")
    lines += ["", f"Estimate only: prices and the USD to INR rate ({config.USD_TO_INR}) are set in config.py.",
              "Not counted (free): local embeddings, ChromaDB, offline text-to-speech, email."]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Show API calls and their estimated cost.")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--minutes", type=float, help="only the last N minutes")
    g.add_argument("--hours", type=float, help="only the last N hours")
    g.add_argument("--days", type=float, help="only the last N days")
    g.add_argument("--since", help="only from this date/time (YYYY-MM-DD or YYYY-MM-DDTHH:MM)")
    ap.add_argument("--by-day", action="store_true", help="add a day-by-day table")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    args = ap.parse_args(argv)

    now = datetime.now()
    since, label = None, "everything recorded"
    if args.minutes is not None:
        since, label = now - timedelta(minutes=args.minutes), f"last {args.minutes:g} minutes"
    elif args.hours is not None:
        since, label = now - timedelta(hours=args.hours), f"last {args.hours:g} hours"
    elif args.days is not None:
        since, label = now - timedelta(days=args.days), f"last {args.days:g} days"
    elif args.since:
        try:
            since = datetime.fromisoformat(args.since)
        except ValueError:
            ap.error("--since needs a date like 2026-10-01 or 2026-10-01T14:30")
        label = f"since {args.since}"

    s = summarize(read_rows(since))
    if args.json:
        print(json.dumps(s, indent=2))
    else:
        print(render(s, label, args.by_day))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):   # Windows consoles can choke on non-ASCII characters
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()