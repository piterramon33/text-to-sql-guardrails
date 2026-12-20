"""`t2sql-ask`: a small terminal client for a running API (standard library only).

t2sql-ask "Revenue by product category"          # ask; prompts before low-confidence runs
t2sql-ask --check "DELETE FROM orders"           # guardrails only, nothing is executed

If the API needs a key, put yours in the T2SQL_CLIENT_KEY environment variable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

Line = tuple[str, str]  # (text, style): style is "", "dim", "ok", "bad", "warn", "head" or "sql"

_ANSI = {"dim": "2", "ok": "32", "bad": "31", "warn": "33", "head": "1", "sql": "36"}
_STATUS_STYLE = {
    "executed": "ok",
    "needs_confirmation": "warn",
    "rejected": "bad",
    "unanswerable": "warn",
    "error": "bad",
}


def post(base_url: str, path: str, body: dict) -> dict:
    if not base_url.startswith(("http://", "https://")):
        raise SystemExit(f"--url must start with http:// or https://, got {base_url!r}")
    req = urllib.request.Request(  # noqa: S310 - scheme checked above
        base_url.rstrip("/") + path,
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    if key := os.getenv("T2SQL_CLIENT_KEY", "").strip():
        # "Unredirected", so a redirect to another host never receives the key.
        req.add_unredirected_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:  # noqa: S310 - scheme checked above
            return json.load(resp)
    except urllib.error.HTTPError as e:
        detail = json.loads(e.read() or b"{}").get("detail", e.reason)
        hint = " Set T2SQL_CLIENT_KEY to your key." if e.code == 401 else ""
        raise SystemExit(f"API error {e.code}: {detail}{hint}") from e
    except urllib.error.URLError as e:
        raise SystemExit(f"Could not reach the API at {base_url}: {e.reason}") from e


def _table(columns: list[str], rows: list[list], limit: int = 6) -> list[Line]:
    shown = [[_cell(v) for v in r] for r in rows[:limit]]
    widths = [max(len(c), *(len(r[i]) for r in shown)) for i, c in enumerate(columns)]
    out = [("  " + "  ".join(c.ljust(w) for c, w in zip(columns, widths, strict=True)), "head")]
    out += [
        ("  " + "  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)), "") for r in shown
    ]
    if len(rows) > limit:
        out.append((f"  … {len(rows) - limit} more rows", "dim"))
    return out


_ISO_TS = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})")


def _cell(v: object) -> str:
    if isinstance(v, float):
        return f"{v:,.2f}"
    if isinstance(v, str) and (m := _ISO_TS.match(v)):
        return f"{m[1]} {m[2]}"  # timestamps to the minute keep tables readable
    return "NULL" if v is None else str(v)


def render_guardrails(g: dict) -> list[Line]:
    if g.get("passed"):
        line = f"passed {len(g['checks'])} checks"
        if g.get("tables"):
            line += f" · tables {', '.join(g['tables'])}"
        if g.get("limit_applied"):
            line += f" · LIMIT {g['limit_applied']}"
        out = [(f"guardrails  ✔ {line}", "ok")]
        out += [(f"            ⚠ {w}", "warn") for w in g.get("warnings", [])]
        return out
    return [(f"guardrails  ✘ {g.get('violation_code')}: {g.get('violation')}", "bad")]


def render(resp: dict, compact: bool = False) -> list[Line]:
    """Readable summary of a /query or /query/confirm response.

    ``compact`` shows only status, message and rows: used after a confirmation, when the SQL
    and the reasons were already shown.
    """
    status = resp["status"]
    out: list[Line] = [(f"status      {status}", _STATUS_STYLE.get(status, ""))]
    if compact:
        if msg := resp.get("message"):
            out.append((msg, "dim" if status == "executed" else "warn"))
        if r := resp.get("result"):
            out.append((f"result      {r['row_count']} rows in {r['duration_ms']:.0f} ms", "head"))
            out += _table(r["columns"], r["rows"])
        return out
    if c := resp.get("confidence"):
        out.append(
            (
                f"confidence  {c['score']:.2f}  (model {c['model_score']:.2f}, "
                f"threshold {c['threshold']:.2f})",
                "ok" if c["score"] >= c["threshold"] else "warn",
            )
        )
        out += [(f"            · {r}", "dim") for r in c["reasons"][1:-1]]
    if resp.get("assumptions"):
        out += [(f"assumption  {a}", "warn") for a in resp["assumptions"]]
    if g := resp.get("guardrails"):
        out += render_guardrails(g)
    if (s := resp.get("sandbox")) and s.get("ran"):
        line = f"sandbox     ran on {s['database']}"
        if s.get("row_count") is not None:
            line += f" · {s['row_count']} rows"
        if s.get("repairs"):
            line += f" · {s['repairs']} repair(s)"
        out.append((line, "dim"))
    if sql := resp.get("executed_sql"):
        out.append(("sql", "head"))
        out += [("  " + ln, "sql") for ln in sql.splitlines()]
    if msg := resp.get("message"):
        out.append((msg, "warn" if status != "executed" else "dim"))
    if r := resp.get("result"):
        out.append((f"result      {r['row_count']} rows in {r['duration_ms']:.0f} ms", "head"))
        out += _table(r["columns"], r["rows"])
    return out


def emit(lines: list[Line], color: bool) -> None:
    for text, style in lines:
        if color and style:
            print(f"\033[{_ANSI[style]}m{text}\033[0m")
        else:
            print(text)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="t2sql-ask", description=__doc__.split("\n")[0])
    ap.add_argument("text", help="a question, or SQL when --check is given")
    ap.add_argument("--check", action="store_true", help="only run the guardrails on SQL")
    ap.add_argument("--yes", action="store_true", help="confirm low-confidence queries")
    ap.add_argument("--url", default=os.getenv("T2SQL_API_URL", "http://localhost:8000"))
    args = ap.parse_args(argv)
    color = sys.stdout.isatty() and not os.getenv("NO_COLOR")

    if args.check:
        emit(render_guardrails(post(args.url, "/validate", {"sql": args.text})), color)
        return

    resp = post(args.url, "/query", {"question": args.text})
    emit(render(resp), color)
    if resp["status"] == "needs_confirmation":
        ok = args.yes or input("\nRun it? [y/N] ").strip().lower() == "y"
        if ok:
            print()
            emit(
                render(
                    post(args.url, "/query/confirm", {"token": resp["confirmation_token"]}),
                    compact=True,
                ),
                color,
            )


if __name__ == "__main__":
    main()
