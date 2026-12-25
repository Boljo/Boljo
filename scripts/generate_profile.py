#!/usr/bin/env python3
"""Generate minimalist, large-type animated dark/light SVG profile sheets for Boljo."""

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
    allPRs: pullRequests {
      totalCount
    }
    allIssues: issues {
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
      totalIssueContributions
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
      totalIssueContributions
      contributionCalendar {
        totalContributions
      }
    }
  }
}
"""

THEMES = {
    "dark": {
        "fg": "#f0f6fc",
        "fg_muted": "#8b949e",
        "fg_subtle": "#7d8590",
        "line": "#21262d",
        "shimmer": "#58a6ff",
        "beacon": "#3fb950",
        "bar_zero": "#161b22",
        "bar_low": "#263547",
        "bar_mid": "#388bfd",
        "bar_high": "#3fb950",
        "c_py": "#58a6ff",
        "c_ts": "#3178c6",
        "c_other": "#a371f7",
    },
    "light": {
        "fg": "#1f2328",
        "fg_muted": "#57606a",
        "fg_subtle": "#656d76",
        "line": "#d8dee4",
        "shimmer": "#0969da",
        "beacon": "#1a7f37",
        "bar_zero": "#eaeef2",
        "bar_low": "#b6c2cf",
        "bar_mid": "#0969da",
        "bar_high": "#1a7f37",
        "c_py": "#0969da",
        "c_ts": "#3178c6",
        "c_other": "#8250df",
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

    raw_commits_plus_restricted = 0
    all_time_contribs = 0
    public_prs = 0
    public_issues = 0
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
        raw_commits_plus_restricted += yd["totalCommitContributions"] + restricted
        all_time_contribs += yd["contributionCalendar"]["totalContributions"]
        public_prs += yd["totalPullRequestContributions"]
        public_issues += yd.get("totalIssueContributions", 0)

    # user.pullRequests.totalCount includes BOTH public and private PRs
    all_time_prs = max(user.get("allPRs", {}).get("totalCount", 0), public_prs)
    total_issues = max(user.get("allIssues", {}).get("totalCount", 0), public_issues)
    private_non_commit = max(0, all_time_prs - public_prs) + max(0, total_issues - public_issues)
    all_time_commits = max(0, raw_commits_plus_restricted - private_non_commit)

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

    raw_commits = 0
    contribs = 0
    public_prs = 0
    public_issues = 0
    year_keys = [k for k in u.keys() if k.startswith("y20")]
    if year_keys:
        for k in year_keys:
            yd = u[k]
            if yd.get("restrictedContributionsCount", 0) > 0:
                saw_private = True
            raw_commits += yd["totalCommitContributions"] + yd.get("restrictedContributionsCount", 0)
            contribs += yd["contributionCalendar"]["totalContributions"]
            public_prs += yd["totalPullRequestContributions"]
            public_issues += yd.get("totalIssueContributions", 0)
    else:
        yd = u["rolling"]
        raw_commits = yd["totalCommitContributions"] + yd.get("restrictedContributionsCount", 0)
        contribs = yd["contributionCalendar"]["totalContributions"]
        public_prs = yd["totalPullRequestContributions"]
        public_issues = yd.get("totalIssueContributions", 0)

    prs = max(u.get("allPRs", {}).get("totalCount", 0), public_prs)
    total_issues = max(u.get("allIssues", {}).get("totalCount", 0), public_issues)
    private_non_commit = max(0, prs - public_prs) + max(0, total_issues - public_issues)
    commits = max(0, raw_commits - private_non_commit)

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


def render_svg(metrics: dict, theme_name: str) -> str:
    t = THEMES[theme_name]
    w = 780
    h = 398

    # 3 Big, High-Contrast KPIs with staggered entrance
    kpis = [
        ("Repositories", f"{metrics['total_repos']:,}"),
        ("Commits", f"{metrics['all_time_commits']:,}"),
        ("Pull Requests", f"{metrics['all_time_prs']:,}"),
    ]
    kpi_svg: list[str] = []
    col_w = w / len(kpis)
    for idx, (label, val) in enumerate(kpis):
        kx = idx * col_w
        delay = 0.18 + idx * 0.09
        if idx > 0:
            kpi_svg.append(
                f'<line x1="{kx - 24:.1f}" y1="112" x2="{kx - 24:.1f}" y2="184" '
                f'stroke="{t["line"]}" stroke-width="1" class="fade" style="animation-delay:{delay:.2f}s"/>'
            )
        kpi_svg.append(
            f'<g class="rise" style="animation-delay:{delay:.2f}s">'
            f'<text x="{kx:.1f}" y="156" class="sans" font-size="44" font-weight="600" '
            f'fill="{t["fg"]}" letter-spacing="-1.5">{val}</text>'
            f'<text x="{kx:.1f}" y="182" class="sans" font-size="14" font-weight="500" '
            f'fill="{t["fg_muted"]}">{label}</text>'
            f'</g>'
        )

    # 52-week Commit / Activity Bars with wave rise + active-week pulse
    weeks = metrics["weeks"][-52:]
    weekly = [
        (wk["firstDay"], sum(d["contributionCount"] for d in wk["contributionDays"]))
        for wk in weeks
    ]
    max_wk = max((c for _, c in weekly), default=1) or 1

    chart_y = 242.0
    chart_w = float(w)
    chart_h = 74.0
    baseline_y = chart_y + chart_h  # 316.0
    n = len(weekly)
    gap = 4.0
    bar_w = (chart_w - gap * (n - 1)) / max(n, 1)

    bars_svg: list[str] = []
    months_svg: list[str] = []
    seen_months: set[tuple[int, int]] = set()
    last_label_x = -80.0

    # Find latest active bar index so it gets a gentle ambient live pulse
    last_active_idx = max((i for i, (_, c) in enumerate(weekly) if c > 0), default=-1)

    for idx, (first_day, count) in enumerate(weekly):
        x = idx * (bar_w + gap)
        if count == 0:
            bh = 3.5
            fill = t["bar_zero"]
        else:
            ratio = count / max_wk
            bh = max(8.0, ratio * chart_h)
            if ratio >= 0.6:
                fill = t["bar_high"]
            elif ratio >= 0.22:
                fill = t["bar_mid"]
            else:
                fill = t["bar_low"]
        y = baseline_y - bh
        delay = 0.28 + idx * 0.012

        rect_el = (
            f'<rect x="{x:.2f}" y="{y:.2f}" width="{bar_w:.2f}" height="{bh:.2f}" '
            f'rx="2.2" fill="{fill}" class="bar" style="animation-delay:{delay:.3f}s"/>'
        )
        if idx == last_active_idx:
            cx = x + bar_w / 2.0
            dot_y = max(chart_y - 7.0, y - 7.0)
            bars_svg.append(
                f'<g class="live-pulse">'
                f'{rect_el}'
                f'<circle cx="{cx:.2f}" cy="{dot_y:.2f}" r="2.3" fill="{fill}" '
                f'class="fade" style="animation-delay:{delay + 0.35:.2f}s"/>'
                f'</g>'
            )
        else:
            bars_svg.append(rect_el)

        dt = datetime.strptime(first_day, "%Y-%m-%d")
        key = (dt.year, dt.month)
        if dt.month % 2 == 1 and key not in seen_months and (x - last_label_x) >= 75 and x <= (chart_w - 36):
            seen_months.add(key)
            last_label_x = x
            months_svg.append(
                f'<text x="{x:.1f}" y="{baseline_y + 22:.1f}" '
                f'class="sans fade" style="animation-delay:{delay:.2f}s" font-size="13" fill="{t["fg_subtle"]}">'
                f'{MONTH_ABBR[dt.month - 1]}</text>'
            )

    # Clean 3-Bucket Language Bar with horizontal sweep reveal
    langs = metrics["languages"]
    py_bytes = langs.get("Python", 0)
    ts_bytes = langs.get("TypeScript", 0)
    other_bytes = sum(v for k, v in langs.items() if k not in ("Python", "TypeScript"))
    total_bytes = (py_bytes + ts_bytes + other_bytes) or 1

    buckets = [
        ("Python", py_bytes, t["c_py"]),
        ("TypeScript", ts_bytes, t["c_ts"]),
        ("Apex &amp; HCL", other_bytes, t["c_other"]),
    ]
    buckets = [(lbl, sz, col) for lbl, sz, col in buckets if sz > 0]

    seg_gap = 3.0
    usable_w = w - seg_gap * max(len(buckets) - 1, 0)
    cur_x = 0.0
    lang_rects: list[str] = []
    legend_svg: list[str] = []
    lx = 0

    for idx, (lbl, sz, col) in enumerate(buckets):
        pct = round((sz / total_bytes) * 100)
        if idx == len(buckets) - 1:
            seg_w = max(6.0, w - cur_x)
        else:
            rem = (len(buckets) - 1 - idx) * (8.0 + seg_gap)
            seg_w = min(max(8.0, (sz / total_bytes) * usable_w), max(8.0, w - cur_x - rem))
        lang_rects.append(
            f'<rect x="{cur_x:.1f}" y="358" width="{seg_w:.1f}" height="7" rx="3.5" fill="{col}"/>'
        )
        cur_x += seg_w + seg_gap

        pct_str = f"{max(1, pct)}%"
        leg_delay = 0.72 + idx * 0.08
        legend_svg.append(
            f'<g class="rise" style="animation-delay:{leg_delay:.2f}s">'
            f'<circle cx="{lx + 5}" cy="382" r="4.5" fill="{col}"/>'
            f'<text x="{lx + 16}" y="387" class="sans" font-size="13.5" font-weight="500" fill="{t["fg"]}">'
            f'{lbl} <tspan fill="{t["fg_muted"]}" font-weight="400">{pct_str}</tspan></text>'
            f'</g>'
        )
        plain_lbl = lbl.replace("&amp;", "&")
        lx += (len(plain_lbl) + len(pct_str) + 1) * 8 + 44

    beacon_x = w - 10

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="Boljo — Engineer building CPQ, RevOps and AI systems">
  <defs>
    <linearGradient id="shimmerGrad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t["shimmer"]}" stop-opacity="0"/>
      <stop offset="50%" stop-color="{t["shimmer"]}" stop-opacity="0.75"/>
      <stop offset="100%" stop-color="{t["shimmer"]}" stop-opacity="0"/>
    </linearGradient>

    <clipPath id="dividerClip">
      <rect x="0" y="89" width="{w}" height="3"/>
    </clipPath>

    <style>
      .sans {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }}

      @keyframes riseIn {{
        from {{ opacity: 0; transform: translateY(8px); }}
        to {{ opacity: 1; transform: translateY(0); }}
      }}
      @keyframes fadeIn {{
        from {{ opacity: 0; }}
        to {{ opacity: 1; }}
      }}
      @keyframes barGrow {{
        from {{ opacity: 0; transform: scaleY(0); }}
        to {{ opacity: 1; transform: scaleY(1); }}
      }}
      @keyframes wipeRight {{
        from {{ transform: scaleX(0); }}
        to {{ transform: scaleX(1); }}
      }}
      @keyframes radarPing {{
        0% {{ transform: scale(1); opacity: 0.65; }}
        75%, 100% {{ transform: scale(2.9); opacity: 0; }}
      }}
      @keyframes liveBreath {{
        0%, 100% {{ opacity: 1; }}
        50% {{ opacity: 0.68; }}
      }}
      @keyframes lineSweep {{
        0%, 15% {{ transform: translateX(-180px); opacity: 0; }}
        25% {{ opacity: 1; }}
        65% {{ opacity: 1; }}
        78%, 100% {{ transform: translateX({w + 40}px); opacity: 0; }}
      }}

      .rise {{
        animation: riseIn 0.7s cubic-bezier(0.16, 1, 0.3, 1) both;
      }}
      .fade {{
        animation: fadeIn 0.6s ease-out both;
      }}
      .bar {{
        transform-origin: 0px {baseline_y:.1f}px;
        animation: barGrow 0.68s cubic-bezier(0.16, 1, 0.3, 1) both;
      }}
      .wipe {{
        transform-origin: 0px 358px;
        animation: wipeRight 0.9s cubic-bezier(0.16, 1, 0.3, 1) 0.58s both;
      }}
      .radar {{
        transform-origin: {beacon_x}px 24px;
        animation: radarPing 2.8s cubic-bezier(0, 0, 0.2, 1) 1s infinite;
      }}
      .live-pulse {{
        animation: liveBreath 3.2s ease-in-out 1.4s infinite;
      }}
      .shimmer {{
        animation: lineSweep 6.5s cubic-bezier(0.4, 0, 0.2, 1) 1.1s infinite;
      }}

      @media (prefers-reduced-motion: reduce) {{
        .rise, .fade, .bar, .wipe, .radar, .live-pulse, .shimmer {{
          animation: none !important;
          opacity: 1 !important;
          transform: none !important;
        }}
      }}
    </style>
  </defs>

  <!-- Concise Large-Type Header + Subtle Live Radar Beacon -->
  <g class="rise" style="animation-delay:0.03s">
    <text x="0" y="32" class="sans" font-size="24" font-weight="600" fill="{t["fg"]}" letter-spacing="-0.5">Building CPQ, RevOps &amp; AI systems.</text>
    <circle cx="{beacon_x}" cy="24" r="4" fill="{t["beacon"]}" class="radar"/>
    <circle cx="{beacon_x}" cy="24" r="4" fill="{t["beacon"]}"/>
  </g>

  <text x="0" y="64" class="sans rise" style="animation-delay:0.10s" font-size="16" fill="{t["fg_muted"]}">Moss · Berlin&#160;&#160;—&#160;&#160;Python · Apex · Temporal · OpenClaw · Gas City · LangSmith</text>

  <!-- Divider + Ambient Telemetry Shimmer -->
  <line x1="0" y1="90" x2="{w}" y2="90" stroke="{t["line"]}" stroke-width="1"/>
  <g clip-path="url(#dividerClip)">
    <rect x="0" y="89.5" width="160" height="1.5" fill="url(#shimmerGrad)" class="shimmer"/>
  </g>

  <!-- Big Clear Stats -->
  <g>
    {"".join(kpi_svg)}
  </g>

  <!-- Commits & Activity Timeline -->
  <text x="0" y="224" class="sans rise" style="animation-delay:0.26s" font-size="14" font-weight="500" fill="{t["fg_muted"]}">Commits &amp; Activity</text>
  <g>
    {"".join(bars_svg)}
  </g>
  <g>
    {"".join(months_svg)}
  </g>

  <!-- Language Bar -->
  <g class="wipe">
    {"".join(lang_rects)}
  </g>
  <g>
    {"".join(legend_svg)}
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
        svg = render_svg(metrics, theme)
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
