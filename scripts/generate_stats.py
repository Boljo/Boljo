#!/usr/bin/env python3
"""Generate minimalist dark/light SVG GitHub activity & stats graphics."""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(privacy: PUBLIC, ownerAffiliations: OWNER, first: 100) {
      totalCount
      nodes {
        stargazerCount
      }
    }
    contributionsCollection {
      totalCommitContributions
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

THEMES = {
    "dark": {
        "text_primary": "#e6edf3",
        "text_secondary": "#8b949e",
        "text_muted": "#6e7681",
        "divider": "#21262d",
        "bar_zero": "#21262d",
        "bar_low": "#2f3a47",
        "bar_mid": "#58a6ff",
        "bar_high": "#3fb950",
    },
    "light": {
        "text_primary": "#1f2328",
        "text_secondary": "#57606a",
        "text_muted": "#6e7781",
        "divider": "#d0d7de",
        "bar_zero": "#eaeef2",
        "bar_low": "#b6c2cf",
        "bar_mid": "#0969da",
        "bar_high": "#1a7f37",
    },
}

MONTH_ABBR = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]


def fetch_stats(username: str, token: str) -> dict:
    payload = json.dumps({
        "query": GRAPHQL_QUERY,
        "variables": {"login": username},
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "boljo-profile-stats",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "errors" in data:
        raise RuntimeError(f"GraphQL error: {data['errors']}")
    return data["data"]["user"]


def render_svg(user: dict, theme_name: str, updated_date: str) -> str:
    t = THEMES[theme_name]
    repos_count = user["repositories"]["totalCount"]
    contrib = user["contributionsCollection"]
    total_contribs = contrib["contributionCalendar"]["totalContributions"]
    total_commits = contrib["totalCommitContributions"]
    total_prs = contrib["totalPullRequestContributions"]

    weeks = contrib["contributionCalendar"]["weeks"][-52:]
    weekly_totals = [
        (w["firstDay"], sum(d["contributionCount"] for d in w["contributionDays"]))
        for w in weeks
    ]
    max_week = max((c for _, c in weekly_totals), default=1) or 1

    # Layout constants
    width = 1200
    height = 248
    chart_x = 8
    chart_y = 128
    chart_w = 1184
    chart_h = 80
    n_bars = len(weekly_totals)
    gap = 5
    bar_w = (chart_w - gap * (n_bars - 1)) / max(n_bars, 1)

    bars_svg: list[str] = []
    month_labels: list[str] = []
    seen_months: set[tuple[int, int]] = set()

    for idx, (first_day, count) in enumerate(weekly_totals):
        x = chart_x + idx * (bar_w + gap)
        if count == 0:
            h = 3.0
            fill = t["bar_zero"]
        else:
            ratio = count / max_week
            h = max(6.0, ratio * chart_h)
            if ratio >= 0.6:
                fill = t["bar_high"]
            elif ratio >= 0.25:
                fill = t["bar_mid"]
            else:
                fill = t["bar_low"]
        y = chart_y + chart_h - h
        bars_svg.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{h:.1f}" '
            f'rx="2" fill="{fill}"/>'
        )

        dt = datetime.strptime(first_day, "%Y-%m-%d")
        key = (dt.year, dt.month)
        if key not in seen_months and idx < n_bars - 1:
            seen_months.add(key)
            month_labels.append(
                f'<text x="{x:.1f}" y="{chart_y + chart_h + 20}" '
                f'class="mono" font-size="11" fill="{t["text_muted"]}">'
                f'{MONTH_ABBR[dt.month - 1]}</text>'
            )

    kpis = [
        ("PUBLIC REPOS", f"{repos_count:,}"),
        ("CONTRIBUTIONS (12M)", f"{total_contribs:,}"),
        ("COMMITS (12M)", f"{total_commits:,}"),
        ("PULL REQUESTS", f"{total_prs:,}"),
    ]

    kpi_svg: list[str] = []
    col_w = width / len(kpis)
    for idx, (label, value) in enumerate(kpis):
        x = 8 + idx * col_w
        if idx > 0:
            kpi_svg.append(
                f'<line x1="{x - 16:.1f}" y1="12" x2="{x - 16:.1f}" y2="72" '
                f'stroke="{t["divider"]}" stroke-width="1"/>'
            )
        kpi_svg.append(
            f'<text x="{x:.1f}" y="24" class="mono" font-size="11" '
            f'fill="{t["text_muted"]}" letter-spacing="1.2">{label}</text>'
        )
        kpi_svg.append(
            f'<text x="{x:.1f}" y="66" class="sans" font-size="36" font-weight="600" '
            f'fill="{t["text_primary"]}" letter-spacing="-1">{value}</text>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="GitHub activity stats for Boljo">
  <defs>
    <style>
      .sans {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }}
      .mono {{ font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace; }}
    </style>
  </defs>

  <!-- KPI Row -->
  <g>
    {"".join(kpi_svg)}
  </g>

  <line x1="0" y1="88" x2="{width}" y2="88" stroke="{t["divider"]}" stroke-width="1"/>

  <!-- Weekly Activity Header -->
  <text x="8" y="112" class="mono" font-size="11" fill="{t["text_muted"]}" letter-spacing="1.2">WEEKLY ACTIVITY · LAST 12 MONTHS</text>
  <text x="{width - 8}" y="112" text-anchor="end" class="mono" font-size="11" fill="{t["text_muted"]}">PEAK {max_week}/WK · UPDATED {updated_date}</text>

  <!-- Bars -->
  <g>
    {"".join(bars_svg)}
  </g>

  <!-- Month Axis -->
  <g>
    {"".join(month_labels)}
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
        user = raw["data"]["user"] if "data" in raw else raw
    else:
        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            sys.exit("GITHUB_TOKEN or INPUT_JSON must be set")
        user = fetch_stats(username, token)

    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for theme in ("dark", "light"):
        svg = render_svg(user, theme, updated)
        (out_dir / f"stats-{theme}.svg").write_text(svg, encoding="utf-8")

    print(f"Generated stats SVGs in {out_dir}")


if __name__ == "__main__":
    main()
