import json
import os
import subprocess
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from xml.etree import ElementTree


profile = Path(__file__).resolve().parents[2] / "profile.svg"
marker = "<!-- live stats -->"


def query(document, **variables):
    args = ["gh", "api", "graphql", "-f", "query=" + document]
    for key, value in variables.items():
        args.extend(["-f", f"{key}={value}"])
    result = subprocess.run(args, capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise RuntimeError(result.stderr[:300] or "GitHub GraphQL failed")
    payload = json.loads(result.stdout)
    if payload.get("errors"):
        raise RuntimeError("Incomplete GitHub GraphQL response")
    return payload["data"]


def streak(days, today):
    # An unfinished day does not break yesterday's streak.
    cursor = today if days.get(today) else today - timedelta(days=1)
    count = 0
    while days.get(cursor):
        count += 1
        cursor -= timedelta(days=1)
    return count


def commit_count(login):
    response = subprocess.run(
        ["gh", "api", f"search/commits?q=author:{login}&per_page=1", "--jq",
         "if .incomplete_results then null else .total_count end"],
        capture_output=True, text=True, check=True, timeout=60,
    )
    return int(response.stdout)


def collect(login, today):
    result = query("""
        query($login:String!, $search:String!) {
          user(login:$login) {
            followers { totalCount }
            following { totalCount }
            repositoriesContributedTo(includeUserRepositories:true) { totalCount }
            issues { totalCount }
            issueComments { totalCount }
            pullRequests { totalCount }
            contributionsCollection { contributionYears }
          }
          search(query:$search, type:ISSUE) { issueCount }
        }
    """, login=login, search=f"is:pr reviewed-by:{login}")
    user = result["user"]
    values = {key: field["totalCount"] for key, field in user.items() if key != "contributionsCollection"}
    values["reviews"] = result["search"]["issueCount"]
    values["commits"] = commit_count(login)
    days = {}
    years = user["contributionsCollection"]["contributionYears"]
    for year in range(today.year, min(years, default=today.year) - 1, -1):
        data = query("""
            query($login:String!, $start:DateTime!, $end:DateTime!) {
              user(login:$login) {
                contributionsCollection(from:$start, to:$end) {
                  contributionCalendar { weeks { contributionDays { date contributionCount } } }
                }
              }
            }
        """, login=login, start=f"{year}-01-01T00:00:00Z", end=f"{year}-12-31T23:59:59Z")
        collection = data["user"]["contributionsCollection"]
        for week in collection["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:
                key = date.fromisoformat(day["date"])
                if key.year == year:
                    days[key] = day["contributionCount"]
        if any(not count for day, count in days.items() if day < today):
            break
    values["streak"] = streak(days, today)

    # Aggregate only language bytes. Never publish repository names or API responses.
    totals = Counter()
    variables = {"login": login}
    while True:
        page = query("""
            query($login:String!, $after:String) {
              user(login:$login) {
                repositories(first:40, after:$after, isFork:false, ownerAffiliations:[OWNER]) {
                  pageInfo { hasNextPage endCursor }
                  nodes { languages(first:100) { totalSize edges { size node { name } } } }
                }
              }
            }
        """, **variables)["user"]["repositories"]
        for repo in page["nodes"]:
            languages = repo["languages"]
            if sum(edge["size"] for edge in languages["edges"]) != languages["totalSize"]:
                raise ValueError("Incomplete language data")
            for edge in languages["edges"]:
                totals[edge["node"]["name"]] += edge["size"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        variables["after"] = page["pageInfo"]["endCursor"]
    if not totals or not days:
        raise ValueError("Missing profile data")
    return values, totals


def render(source, stats, totals):
    if source.count(marker) != 1:
        raise ValueError("Missing artwork boundary")
    lines = [source.split(marker)[0] + marker, '<g font-family="Arial,sans-serif" font-weight="bold">']

    def label(x, y, value, size, width, color="#24242b", anchor="middle"):
        lines.append(
            f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" text-anchor="{anchor}" '
            f'textLength="{width}" lengthAdjust="spacingAndGlyphs">{escape(value)}</text>'
        )

    for x, key in [(820, "followers"), (990, "following")]:
        label(x, 43, f"{stats[key]:,} {key.upper()}", 17, 114, "white")
    count = str(stats["streak"])
    width = min(80, len(count) * 24)
    label(815, 244, count, 46, width, anchor="start")
    unit = "DAY" if stats["streak"] == 1 else "DAYS"
    label(815 + width + 9, 244, unit, 18, len(unit) * 10, anchor="start")
    fields = ["commits", "repositoriesContributedTo", "pullRequests", "reviews", "issues"]
    for index, (key, y) in enumerate(zip(fields, [285, 328, 362, 396, 430])):
        value = f"{stats[key]:,}"
        width = sum(0.5 if char == "," else 1 for char in value) * (14 if index == 0 else 11)
        label(1148, y, value, 25 if index == 0 else 20, min(92, width), anchor="end")
    initials = {"TypeScript": "TS", "JavaScript": "JS", "Rust": "Rs", "Swift": "Swift"}
    total = sum(totals.values())
    for x, (name, size) in zip([868, 986, 1105], sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))):
        icon = initials.get(name, name[:3])
        label(x, 531, icon, 31, min(85, len(icon) * 19), "white")
        label(x, 555, f"{100 * size / total:.2f}%", 16, 55, "#ffdaea")
        label(x, 581, name, 16, min(100, len(name) * 8))
    label(897, 622, f"{len(totals)} LANGUAGES", 18, 124, "white")
    label(1075, 622, f'{stats["issueComments"]:,} COMMENTS', 18, 140, "white")
    lines.append("</g></svg>\n")
    output = "\n".join(lines)
    ElementTree.fromstring(output)
    return output


if __name__ == "__main__":
    today = datetime.now(timezone.utc).date()
    stats, languages = collect(os.environ["GITHUB_REPOSITORY_OWNER"], today)
    profile.write_text(render(profile.read_text(), stats, languages))
