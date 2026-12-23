#!/usr/bin/env python3
"""Generate unified, native-846px dark/light SVG profile sheets for Boljo."""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

USER_INFO_QUERY = """
query($login: String!) {
  user(login: $login) {
    createdAt
    allRepos: repositories(ownerAffiliations: OWNER, first: 1) {
      totalCount
    }
    ownedOriginal: repositories(ownerAffiliations: OWNER, isFork: false, first: 100) {
      totalCount
      nodes {
        isPrivate
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
            }
          }
        }
      }
    }
    rolling: contributionsCollection {
      totalCommitContributions
      restrictedContributionsCount
      totalPullRequestContributions
      contributionCalendar {
        totalContributions
        weeks {
          firstDay
          contributionDays {
            contributionCount
            date
          }
        }
      }
    }
  }
}
"""

YEAR_CONTRIB_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      restrictedContributionsCount
      totalPullRequestContributions
      contributionCalendar {
        totalContributions
      }
    }
  }
}
"""

THEMES = {
    "dark": {
        "fg": "#e6edf3",
        "fg_muted": "#8b949e",
        "fg_subtle": "#6e7681",
        "sep": "#484f58",
        "line": "#21262d",
        "grid": "#21262d",
        "dot_live": "#3fb950",
        "bar_zero": "#161b22",
        "bar_low": "#263342",
        "bar_mid": "#388bfd",
        "bar_high": "#3fb950",
        "lang_colors": {
            "Python": "#58a6ff",
            "TypeScript": "#3178c6",
            "Apex": "#39c5cf",
            "HCL": "#a371f7",
            "Other": "#484f58",
        },
    },
    "light": {
        "fg": "#1f2328",
        "fg_muted": "#57606a",
        "fg_subtle": "#6e7781",
        "sep": "#afb8c1",
        "line": "#d8dee4",
        "grid": "#eaeef2",
        "dot_live": "#1a7f37",
        "bar_zero": "#eaeef2",
        "bar_low": "#b6c2cf",
        "bar_mid": "#0969da",
        "bar_high": "#1a7f37",
        "lang_colors": {
            "Python": "#0969da",
            "TypeScript": "#3178c6",
            "Apex": "#0598bc",
            "HCL": "#8250df",
            "Other": "#afb8c1",
        },
    },
}

MONTH_ABBR = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]

EXCLUDED_LANGS = {"HTML", "CSS", "Dockerfile"}


def graphql(query: str, variables: dict, token: str) -> dict:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "boljo-profile-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "errors" in data:
        raise RuntimeError(f"GraphQL error: {data['errors']}")
    return data["data"]


def collect_live_metrics(username: str, token: str) -> dict:
    user = graphql(USER_INFO_QUERY, {"login": username}, token)["user"]
    created_year = int(user["createdAt"][:4])
    current_year = datetime.now(timezone.utc).year

    all_time_commits = 0
    all_time_contribs = 0
    all_time_prs = 0
    saw_private = any(n.get("isPrivate") for n in user["ownedOriginal"]["nodes"])

    for yr in range(created_year, current_year + 1):
        yd = graphql(
            YEAR_CONTRIB_QUERY,
            {
                "login": username,
                "from": f"{yr}-01-01T00:00:00Z",
                "to": f"{yr}-12-31T23:59:59Z",
            },
            token,
        )["user"]["contributionsCollection"]
        restricted = yd.get("restrictedContributionsCount", 0)
        if restricted > 0:
            saw_private = True
        all_time_commits += yd["totalCommitContributions"] + restricted
        all_time_contribs += yd["contributionCalendar"]["totalContributions"]
        all_time_prs += yd["totalPullRequestContributions"]

    lang_totals: dict[str, int] = {}
    for repo in user["ownedOriginal"]["nodes"]:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            if name in EXCLUDED_LANGS:
                continue
            lang_totals[name] = lang_totals.get(name, 0) + edge["size"]

    return {
        "has_private_scope": saw_private,
        "total_repos": user["allRepos"]["totalCount"],
        "original_repos": user["ownedOriginal"]["totalCount"],
        "all_time_commits": all_time_commits,
        "all_time_contribs": all_time_contribs,
        "all_time_prs": all_time_prs,
        "weeks": user["rolling"]["contributionCalendar"]["weeks"][-52:],
        "languages": lang_totals,
    }


def collect_from_snapshot(raw: dict) -> dict:
    u = raw["data"]["user"] if "data" in raw else raw
    owned = u.get("ownedOriginal") or u.get("repositories")
    lang_totals: dict[str, int] = {}
    saw_private = False
    for repo in owned["nodes"]:
        if repo.get("isPrivate"):
            saw_private = True
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            if name in EXCLUDED_LANGS:
                continue
            lang_totals[name] = lang_totals.get(name, 0) + edge["size"]

    commits = 0
    contribs = 0
    prs = 0
    year_keys = [k for k in u.keys() if k.startswith("y20")]
    if year_keys:
        for k in year_keys:
            yd = u[k]
            if yd.get("restrictedContributionsCount", 0) > 0:
                saw_private = True
            commits += yd["totalCommitContributions"] + yd.get("restrictedContributionsCount", 0)
            contribs += yd["contributionCalendar"]["totalContributions"]
            prs += yd["totalPullRequestContributions"]
    else:
        yd = u["rolling"]
        commits = yd["totalCommitContributions"] + yd.get("restrictedContributionsCount", 0)
        contribs = yd["contributionCalendar"]["totalContributions"]
        prs = yd["totalPullRequestContributions"]

    return {
        "has_private_scope": saw_private,
        "total_repos": u.get("allRepos", owned)["totalCount"],
        "original_repos": owned["totalCount"],
        "all_time_commits": commits,
        "all_time_contribs": contribs,
        "all_time_prs": prs,
        "weeks": u["rolling"]["contributionCalendar"]["weeks"][-52:],
        "languages": lang_totals,
    }


def render_tokens(items: list[str], fg: str, sep: str) -> str:
    parts = []
    for i, item in enumerate(items):
        if i > 0:
            parts.append(f'<tspan fill="{sep}">&#160;&#160;·&#160;&#160;</tspan>')
        parts.append(f'<tspan fill="{fg}">{item}</tspan>')
    return "".join(parts)


def render_svg(metrics: dict, theme_name: str, updated_date: str) -> str:
    t = THEMES[theme_name]
    w = 846
    h = 480

    # Weekly bars (native 846px alignment)
    weeks = metrics["weeks"][-52:]
    weekly = [
        (wk["firstDay"], sum(d["contributionCount"] for d in wk["contributionDays"]))
        for wk in weeks
    ]
    max_wk = max((c for _, c in weekly), default=1) or 1

    chart_x = 0.0
    chart_y = 228.0
    chart_w = 846.0
    chart_h = 56.0
    n = len(weekly)
    gap = 3.8
    bar_w = (chart_w - gap * (n - 1)) / max(n, 1)

    bars_svg: list[str] = []
    months_svg: list[str] = []
    seen_months: set[tuple[int, int]] = set()
    last_label_x = -40.0

    for idx, (first_day, count) in enumerate(weekly):
        x = chart_x + idx * (bar_w + gap)
        if count == 0:
            bh = 2.5
            fill = t["bar_zero"]
        else:
            ratio = count / max_wk
            bh = max(5.5, ratio * chart_h)
            if ratio >= 0.6:
                fill = t["bar_high"]
            elif ratio >= 0.22:
                fill = t["bar_mid"]
            else:
                fill = t["bar_low"]
        y = chart_y + chart_h - bh
        bars_svg.append(
            f'<rect x="{x:.2f}" y="{y:.2f}" width="{bar_w:.2f}" height="{bh:.2f}" '
            f'rx="1.8" fill="{fill}"/>'
        )

        dt = datetime.strptime(first_day, "%Y-%m-%d")
        key = (dt.year, dt.month)
        if key not in seen_months and (x - last_label_x) >= 44 and x <= (chart_w - 28):
            seen_months.add(key)
            last_label_x = x
            months_svg.append(
                f'<text x="{x:.1f}" y="{chart_y + chart_h + 17:.1f}" '
                f'class="mono" font-size="10.5" fill="{t["fg_subtle"]}">'
                f'{MONTH_ABBR[dt.month - 1]}</text>'
            )

    # Language proportion bar
    langs = metrics["languages"]
    ordered_keys = ["Python", "TypeScript", "HCL", "Apex"]
    lang_entries: list[tuple[str, int]] = []
    other_bytes = 0
    for name, size in langs.items():
        if name in ordered_keys:
            lang_entries.append((name, size))
        else:
            other_bytes += size
    lang_entries.sort(key=lambda item: -item[1])
    if other_bytes > 0:
        lang_entries.append(("Other", other_bytes))

    total_bytes = sum(sz for _, sz in lang_entries) or 1
    lang_rects: list[str] = []
    lang_legend: list[str] = []
    cur_x = 0.0
    seg_gap = 2.0
    usable_w = w - seg_gap * max(len(lang_entries) - 1, 0)

    for idx, (name, sz) in enumerate(lang_entries):
        if cur_x >= w:
            break
        pct = (sz / total_bytes) * 100
        if idx == len(lang_entries) - 1:
            seg_w = max(0.0, w - cur_x)
        else:
            remaining_slots = (len(lang_entries) - 1 - idx) * (3.0 + seg_gap)
            seg_w = min(max(3.5, (sz / total_bytes) * usable_w), max(3.5, w - cur_x - remaining_slots))
        if seg_w <= 0.5:
            continue
        color = t["lang_colors"].get(name, t["lang_colors"]["Other"])
        lang_rects.append(
            f'<rect x="{cur_x:.1f}" y="318" width="{seg_w:.1f}" height="5.5" '
            f'rx="2" fill="{color}"/>'
        )
        cur_x += seg_w + seg_gap
        if name != "Other" or pct >= 1.0:
            label = "Terraform / HCL" if name == "HCL" else name
            lang_legend.append((label, pct, color))

    legend_svg: list[str] = []
    lx = 0
    for label, pct, color in lang_legend[:4]:
        text_str = f"{label} {pct:.1f}%"
        legend_svg.append(
            f'<circle cx="{lx + 4}" cy="338" r="3.5" fill="{color}"/>'
            f'<text x="{lx + 13}" y="342" class="mono" font-size="11" fill="{t["fg_muted"]}">'
            f'{text_str}</text>'
        )
        lx += len(text_str) * 7 + 34

    # KPIs
    kpis = [
        ("REPOSITORIES", f"{metrics['total_repos']}", f"{metrics['original_repos']} original"),
        ("COMMITS", f"{metrics['all_time_commits']:,}", "public + private"),
        ("CONTRIBUTIONS", f"{metrics['all_time_contribs']:,}", "total activity"),
        ("PULL REQUESTS", f"{metrics['all_time_prs']:,}", "authored"),
    ]
    kpi_svg: list[str] = []
    col_w = w / len(kpis)
    for idx, (label, val, sub) in enumerate(kpis):
        kx = idx * col_w
        if idx > 0:
            kpi_svg.append(
                f'<line x1="{kx - 16:.1f}" y1="138" x2="{kx - 16:.1f}" y2="196" '
                f'stroke="{t["line"]}" stroke-width="1"/>'
            )
        kpi_svg.append(
            f'<text x="{kx:.1f}" y="149" class="mono" font-size="10.5" '
            f'fill="{t["fg_subtle"]}" letter-spacing="1">{label}</text>'
            f'<text x="{kx:.1f}" y="180" class="sans" font-size="27" font-weight="600" '
            f'fill="{t["fg"]}" letter-spacing="-0.8">{val}</text>'
            f'<text x="{kx:.1f}" y="196" class="mono" font-size="10.5" '
            f'fill="{t["fg_subtle"]}">{sub}</text>'
        )

    stack_rows = [
        (
            "CORE &amp; DOMAIN",
            ["Python", "Apex", "TypeScript", "Salesforce", "CPQ", "RevOps"],
        ),
        (
            "AI &amp; AGENTS",
            ["OpenClaw", "Gas City", "LangGraph", "LangSmith", "Claude", "MCP"],
        ),
        (
            "SYSTEMS &amp; INFRA",
            ["Temporal", "FastAPI", "gRPC", "Terraform / HCL", "GitHub Actions"],
        ),
    ]
    stack_svg: list[str] = []
    for idx, (cat, items) in enumerate(stack_rows):
        sy = 394 + idx * 32
        stack_svg.append(
            f'<text x="0" y="{sy}" class="mono" font-size="10.5" '
            f'fill="{t["fg_subtle"]}" letter-spacing="1">{cat}</text>'
            f'<text x="164" y="{sy}" class="mono" font-size="12.5">'
            f'{render_tokens(items, t["fg"], t["sep"])}</text>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="Boljo — Engineer building CPQ, RevOps, Python, Apex and AI systems">
  <defs>
    <style>
      .sans {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }}
      .mono {{ font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace; }}
    </style>
  </defs>

  <!-- Header & Direct Engineer Bio -->
  <text x="0" y="26" class="sans" font-size="26" font-weight="600" fill="{t["fg"]}" letter-spacing="-0.7">Boljo</text>
  <text x="72" y="25" class="mono" font-size="12" fill="{t["fg_subtle"]}">·&#160;&#160;Berlin&#160;&#160;·&#160;&#160;Moss</text>

  <circle cx="{w - 66}" cy="21" r="3.5" fill="{t["dot_live"]}"/>
  <text x="{w}" y="25" text-anchor="end" class="mono" font-size="11.5" fill="{t["fg_muted"]}">shipping</text>

  <text x="0" y="58" class="sans" font-size="14.5" fill="{t["fg_muted"]}">I build <tspan fill="{t["fg"]}" font-weight="500">CPQ</tspan>, <tspan fill="{t["fg"]}" font-weight="500">RevOps</tspan>, and <tspan fill="{t["fg"]}" font-weight="500">Salesforce</tspan> systems at Moss in Berlin — mostly in Python and Apex.</text>
  <text x="0" y="81" class="sans" font-size="14.5" fill="{t["fg_muted"]}">Outside of work, I build whatever pulls me in: AI agents, durable workflows, MCP servers, gRPC tooling,</text>
  <text x="0" y="104" class="sans" font-size="14.5" fill="{t["fg_muted"]}">and infrastructure experiments across the stack. I just love technology.</text>

  <line x1="0" y1="122" x2="{w}" y2="122" stroke="{t["line"]}" stroke-width="1"/>

  <!-- Live Telemetry -->
  <g>
    {"".join(kpi_svg)}
  </g>

  <!-- Commits & Activity Over Time -->
  <text x="0" y="218" class="mono" font-size="10.5" fill="{t["fg_subtle"]}" letter-spacing="1">COMMITS &amp; ACTIVITY · LAST 52 WEEKS</text>
  <text x="{w}" y="218" text-anchor="end" class="mono" font-size="10.5" fill="{t["fg_subtle"]}">PEAK {max_wk}/WK  ·  {updated_date}</text>

  <line x1="0" y1="{chart_y:.1f}" x2="{w}" y2="{chart_y:.1f}" stroke="{t["grid"]}" stroke-width="1" stroke-dasharray="2 4"/>
  <line x1="0" y1="{chart_y + chart_h / 2:.1f}" x2="{w}" y2="{chart_y + chart_h / 2:.1f}" stroke="{t["grid"]}" stroke-width="1" stroke-dasharray="2 4"/>

  <g>
    {"".join(bars_svg)}
  </g>
  <g>
    {"".join(months_svg)}
  </g>

  <!-- Codebase Language Share -->
  <g>
    {"".join(lang_rects)}
    {"".join(legend_svg)}
  </g>

  <line x1="0" y1="364" x2="{w}" y2="364" stroke="{t["line"]}" stroke-width="1"/>

  <!-- Stack Matrix -->
  <g>
    {"".join(stack_svg)}
  </g>
</svg>
"""


def main() -> None:
    username = os.environ.get("GITHUB_USERNAME", "Boljo")
    out_dir = Path(os.environ.get("OUTPUT_DIR", "dist"))
    out_dir.mkdir(parents=True, exist_ok=True)

    input_json = os.environ.get("INPUT_JSON")
    if input_json:
        raw = json.loads(Path(input_json).read_text(encoding="utf-8"))
        metrics = collect_from_snapshot(raw)
    else:
        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            sys.exit("GITHUB_TOKEN or INPUT_JSON must be set")
        metrics = collect_live_metrics(username, token)

    require_private = os.environ.get("REQUIRE_PRIVATE_SCOPE", "0") == "1"
    if require_private and not metrics["has_private_scope"]:
        print(
            "Skipping overwrite: token lacks private repo/contribution scope "
            "(set STATS_TOKEN repo secret with read:user & repo read access)."
        )
        return

    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for theme in ("dark", "light"):
        svg = render_svg(metrics, theme, updated)
        (out_dir / f"profile-{theme}.svg").write_text(svg, encoding="utf-8")

    (out_dir / "metrics.json").write_text(
        json.dumps(
            {
                "updated": updated,
                "has_private_scope": metrics["has_private_scope"],
                "total_repos": metrics["total_repos"],
                "original_repos": metrics["original_repos"],
                "all_time_commits": metrics["all_time_commits"],
                "all_time_contribs": metrics["all_time_contribs"],
                "all_time_prs": metrics["all_time_prs"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Generated unified profile SVGs in {out_dir}")


if __name__ == "__main__":
    main()
