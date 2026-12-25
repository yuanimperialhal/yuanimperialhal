#!/usr/bin/env python3
"""Generate a Nord-Dark 'Top Languages by Commit' SVG card from GitHub GraphQL data.

Weights each repository's commits proportionally across all code languages in the
repository (rather than only the single primaryLanguage), so multi-language repos
accurately reflect Python, Go, C++, TypeScript, JavaScript, Vue, etc.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from xml.sax.saxutils import escape

GRAPHQL_URL = "https://api.github.com/graphql"

DEFAULT_EXCLUDED = {
    "Makefile",
    "CMake",
    "HTML",
    "CSS",
    "SCSS",
    "TeX",
    "Roff",
    "PowerShell",
    "Batchfile",
    "Dockerfile",
    "PLpgSQL",
}

FALLBACK_COLORS = {
    "Python": "#3572A5",
    "Go": "#00ADD8",
    "JavaScript": "#f1e05a",
    "TypeScript": "#3178c6",
    "Vue": "#41b883",
    "C++": "#f34b7d",
    "C": "#555555",
    "Rust": "#dea584",
    "Shell": "#89e051",
}

PUBLIC_QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
      nodes {
        name
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
        defaultBranchRef {
          target {
            ... on Commit {
              history(first: 1) {
                totalCount
              }
            }
          }
        }
      }
    }
  }
}
"""

VIEWER_QUERY = """
query {
  viewer {
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
      nodes {
        name
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
        defaultBranchRef {
          target {
            ... on Commit {
              history(first: 1) {
                totalCount
              }
            }
          }
        }
      }
    }
  }
}
"""


def fetch_repositories(username: str, token: str, include_private: bool) -> list[dict]:
    query = VIEWER_QUERY if include_private else PUBLIC_QUERY
    variables = {} if include_private else {"login": username}
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "yuanimperialhal-profile-card-generator",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL HTTP {exc.code}: {detail}") from exc

    if body.get("errors"):
        raise RuntimeError(f"GitHub GraphQL errors: {body['errors']}")

    root = body["data"]["viewer"] if include_private else body["data"]["user"]
    if not root or not root.get("repositories"):
        return []
    return root["repositories"].get("nodes") or []


def compute_top_languages(
    repos: list[dict],
    excluded: set[str],
    max_langs: int,
) -> list[tuple[str, float, str]]:
    scores: dict[str, float] = defaultdict(float)
    colors: dict[str, str] = {}

    for repo in repos:
        if not repo:
            continue
        branch = repo.get("defaultBranchRef") or {}
        target = branch.get("target") or {}
        commits = (target.get("history") or {}).get("totalCount") or 0
        if commits <= 0:
            continue

        edges = (repo.get("languages") or {}).get("edges") or []
        code_edges = [
            e for e in edges
            if e and e.get("node") and e["node"].get("name") not in excluded and (e.get("size") or 0) > 0
        ]
        total_bytes = sum(e["size"] for e in code_edges)
        if total_bytes <= 0:
            continue

        for edge in code_edges:
            name = edge["node"]["name"]
            color = edge["node"].get("color") or FALLBACK_COLORS.get(name, "#88c0d0")
            colors[name] = color
            scores[name] += commits * (edge["size"] / total_bytes)

    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:max_langs]
    return [(name, score, colors[name]) for name, score in ranked]


def donut_arc_path(start_frac: float, frac: float, outer_r: float, inner_r: float) -> str:
    if frac >= 0.9999:
        # Draw full ring using two 180-degree arcs.
        return (
            f"M0.00,{-outer_r:.2f}"
            f"A{outer_r},{outer_r},0,1,1,0.00,{outer_r:.2f}"
            f"A{outer_r},{outer_r},0,1,1,0.00,{-outer_r:.2f}Z"
            f"M0.00,{-inner_r:.2f}"
            f"A{inner_r},{inner_r},0,1,0,0.00,{inner_r:.2f}"
            f"A{inner_r},{inner_r},0,1,0,0.00,{-inner_r:.2f}Z"
        )

    a0 = -math.pi / 2.0 + start_frac * 2.0 * math.pi
    a1 = -math.pi / 2.0 + (start_frac + frac) * 2.0 * math.pi
    large_arc = 1 if frac > 0.5 else 0

    x1, y1 = outer_r * math.cos(a0), outer_r * math.sin(a0)
    x2, y2 = outer_r * math.cos(a1), outer_r * math.sin(a1)
    x3, y3 = inner_r * math.cos(a1), inner_r * math.sin(a1)
    x4, y4 = inner_r * math.cos(a0), inner_r * math.sin(a0)

    return (
        f"M{x1:.2f},{y1:.2f}"
        f"A{outer_r},{outer_r},0,{large_arc},1,{x2:.2f},{y2:.2f}"
        f"L{x3:.2f},{y3:.2f}"
        f"A{inner_r},{inner_r},0,{large_arc},0,{x4:.2f},{y4:.2f}Z"
    )


def render_svg(items: list[tuple[str, float, str]]) -> str:
    bg = "#2e3440"
    border = "#eceff4"
    title_color = "#eceff4"
    text_color = "#e5e9f0"

    if not items:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" width="340" height="200" viewBox="0 0 340 200">'
            '<style>* { font-family: "Segoe UI", Ubuntu, "Helvetica Neue", Sans-Serif; }</style>'
            f'<rect x="1" y="1" rx="5" ry="5" width="338" height="198" stroke="{border}" stroke-width="1" fill="{bg}"/>'
            f'<text x="28" y="38" style="font-size: 22px; fill: {title_color};">Top Languages by Commit</text>'
            f'<text x="28" y="108" style="font-size: 14px; fill: {text_color};">No language data available</text>'
            '</svg>\n'
        )

    n = len(items)
    step = 21.5 if n >= 6 else 24.5
    start_y = 14.0 if n >= 6 else 18.0
    swatch = 13 if n >= 6 else 14
    font_size = 13.5 if n >= 6 else 14.0

    legend_rects = []
    legend_texts = []
    for idx, (name, _score, color) in enumerate(items):
        y = start_y + idx * step
        legend_rects.append(
            f'<rect y="{y:.1f}" width="{swatch}" height="{swatch}" '
            f'fill="{escape(color)}" stroke="{bg}" stroke-width="1"/>'
        )
        legend_texts.append(
            f'<text x="{swatch + 7}" y="{y + swatch - 1.5:.1f}" '
            f'style="fill: {text_color}; font-size: {font_size}px;">{escape(name)}</text>'
        )

    total = sum(score for _, score, _ in items)
    outer_r = 57
    inner_r = 33
    cumulative = 0.0
    arcs = []
    for _name, score, color in items:
        frac = score / total
        path_d = donut_arc_path(cumulative, frac, outer_r, inner_r)
        arcs.append(
            f'<path d="{path_d}" fill="{escape(color)}" stroke="{bg}" stroke-width="2"/>'
        )
        cumulative += frac

    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="340" height="200" viewBox="0 0 340 200">\n'
        '  <style>* { font-family: \'Segoe UI\', Ubuntu, "Helvetica Neue", Sans-Serif; }</style>\n'
        '  <g>\n'
        f'    <rect x="1" y="1" rx="5" ry="5" width="338" height="198" stroke="{border}" stroke-width="1" fill="{bg}"/>\n'
        f'    <text x="28" y="38" style="font-size: 22px; fill: {title_color};">Top Languages by Commit</text>\n'
        '    <g transform="translate(0, 44)">\n'
        '      <g transform="translate(32, 0)">\n'
        '        ' + '\n        '.join(legend_rects) + '\n'
        '        ' + '\n        '.join(legend_texts) + '\n'
        '      </g>\n'
        '      <g transform="translate(232, 74)">\n'
        '        ' + '\n        '.join(arcs) + '\n'
        '      </g>\n'
        '    </g>\n'
        '  </g>\n'
        '</svg>\n'
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", required=True, help="GitHub username")
    parser.add_argument("--out", required=True, help="Output SVG file path")
    parser.add_argument("--max-langs", type=int, default=6, help="Maximum languages to display")
    parser.add_argument(
        "--include-private",
        action="store_true",
        help="Include private owned repos (requires PAT with repo scope)",
    )
    parser.add_argument(
        "--input-json",
        help="Optional pre-fetched GitHub GraphQL JSON file path (or '-' for stdin)",
    )
    args = parser.parse_args()

    if args.input_json:
        raw = sys.stdin.read() if args.input_json == "-" else open(args.input_json, encoding="utf-8").read()
        body = json.loads(raw)
        data = body.get("data") or {}
        root = data.get("viewer") if args.include_private else (data.get("user") or data.get("viewer"))
        repos = ((root or {}).get("repositories") or {}).get("nodes") or []
    else:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            print("Error: GITHUB_TOKEN or GH_TOKEN environment variable is required.", file=sys.stderr)
            return 1
        repos = fetch_repositories(args.username, token, include_private=args.include_private)
    items = compute_top_languages(repos, excluded=DEFAULT_EXCLUDED, max_langs=args.max_langs)
    svg = render_svg(items)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(svg)

    summary = ", ".join(f"{name} ({score:.2f})" for name, score, _ in items)
    print(f"Generated {args.out}: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
