import base64
import json
import os
import subprocess
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from string import Template
from xml.etree import ElementTree


profile = Path(__file__).resolve().parents[2] / "profile.svg"
marker = "<!-- live stats -->"
overlay_marker = "<!-- foreground artwork -->"
weeks_visible = 26


def first_monday(today):
    return today - timedelta(weeks=weeks_visible - 1, days=today.weekday())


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


def best_streak(days):
    previous = None
    longest = run = 0
    for day in sorted(day for day, count in days.items() if count):
        run = run + 1 if previous and (day - previous).days == 1 else 1
        longest = max(longest, run)
        previous = day
    return longest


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
            projects: repositories(first:6, privacy:PUBLIC, isFork:false, isArchived:false,
                ownerAffiliations:[OWNER], orderBy:{field:PUSHED_AT, direction:DESC}) {
              nodes { name visibility pushedAt primaryLanguage { name } }
            }
          }
          search(query:$search, type:ISSUE) { issueCount }
        }
    """, login=login, search=f"is:pr reviewed-by:{login}")
    user = result["user"]
    values = {key: field["totalCount"] for key, field in user.items() if "totalCount" in field}
    # Skip the profile itself so automated refreshes never occupy a project slot.
    values["projects"] = [
        repo for repo in user["projects"]["nodes"]
        if repo["visibility"] == "PUBLIC" and repo["name"].lower() != login.lower() and repo["pushedAt"]
    ][:5]
    values["reviews"] = result["search"]["issueCount"]
    values["commits"] = commit_count(login)
    days = {}
    years = user["contributionsCollection"]["contributionYears"]
    start = first_monday(today)
    # Achievement records cover all contribution years, even outside the visible calendar.
    for year in sorted(set(years) | {today.year, start.year}, reverse=True):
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
                if key.year == year and key <= today:
                    days[key] = day["contributionCount"]
    values["streak"] = streak(days, today)
    values["best_streak"] = best_streak(days)
    values["best_day"] = max(days.values(), default=0)
    values["activity"] = [
        (day, days.get(day, 0))
        for day in (start + timedelta(days=i) for i in range((today - start).days + 1))
    ]

    # The language query can include private repos. Only publish aggregate byte counts from it.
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


def render_achievements(lines, label, metrics):
    awards = [
        ("sprout", "Touch Grass", "best_streak", 100, "day streak"),
        ("moon", "No Sleep", "best_day", 500, "contributions in a day"),
        ("keyboard", "Keyboard Destroyer", "commits", 10000, "commits"),
        ("globe", "Multilingual", "languages", 30, "languages"),
        ("crown", "Unemployed Behavior", "best_streak", 365, "day streak"),
    ]
    earned = sum(metrics[key] >= goal for _, _, key, goal, _ in awards)
    lines.append('<g id="achievements" transform="translate(25 95)">')
    lines.append('<use xlink:href="#award-header"/>')
    label(46, 28, "ACHIEVEMENTS", 20, 154, "white", "start")
    label(257, 21, f"{earned} / {len(awards)}", 20, 46, "#ffcf55")
    label(257, 34, "UNLOCKED", 11, 57, "white")
    for index, (icon, title, key, goal, unit) in enumerate(awards):
        value = metrics[key]
        unlocked = value >= goal
        state = "unlocked" if unlocked else "locked"
        lines.append(f'<g transform="translate(0 {61 + index * 72})" data-name="{title}" data-state="{state}">')
        lines.append(f'<title>{title} — {state} ({value:,} / {goal:,} {unit})</title>')
        lines.append('<use xlink:href="#award-row"/>')
        sprite = icon if unlocked else "lock"
        lines.append(f'<use xlink:href="#award-{sprite}" transform="translate(5 7) scale(3)"/>')
        label(66, 24, title, 20, min(205, len(title) * 10), "#25252e" if unlocked else "#585865", "start")
        if unlocked:
            separator = "-" if key == "best_streak" else " "
            caption = f"{goal:,}{separator}{unit}"
            lines.append('<use xlink:href="#award-check" x="272" y="19"/>')
        else:
            progress_unit = "days" if key == "best_streak" else unit
            caption = f"{value:,} / {goal:,} {progress_unit}"
            lines.append('<path d="M66 55H290" stroke="#c4c4ce" stroke-width="4"/>')
            lines.append(f'<path d="M66 55h{224 * value / goal:.2f}" stroke="#ee438b" stroke-width="4"/>')
        label(66, 44, caption, 15, min(221, len(caption) * 7.4), "#54545e", "start")
        lines.append("</g>")
    lines.append("</g>")


# Minimum daily count, then poses in rotation. Clips use the original photo coordinates.
reaction_tiers = [
    (51, [
        ("smirk", (799, 695, .68, 736, 810), ("touch grass.", "i’ll wait.")),
        ("sleepy", (844, 701, .615, 736, 736), ("bro, did u", "even sleep?")),
    ]),
    (31, [
        ("fighter", (811, 685, .64, 736, 736), ("merge conflict?", "square up.")),
        ("proud", (751, 622, .636, 736, 980), ("yes chef,", "keep cookin’")),
    ]),
    (11, [
        ("smile", (547, 659, .97, 732, 509), ("that's my", "developer!")),
    ]),
    (1, [
        ("side-eye", (824, 689, .385, 1080, 1208), ("all that for", "a typo?")),
        ("calm", (760, 674, .72, 736, 752), ("ok, i see u", "warming up")),
    ]),
    (0, [
        ("confused", (792, 695, .625, 736, 736), ("where’s the", "green square?")),
        ("pout", (903, 690, .74, 523, 671), ("did u forget", "about me?")),
    ]),
]


def reaction_image(mood):
    photo = Path(__file__).resolve().parents[1] / "reactions" / f"{mood}.png"
    return base64.b64encode(photo.read_bytes()).decode("ascii")


def render_reaction(lines, day, count):
    # Use the calendar date so scheduled and manual runs agree, including across New Year.
    variants = next(poses for minimum, poses in reaction_tiers if count >= minimum)
    mood, pose, message = variants[day.toordinal() % len(variants)]
    x, y, scale, width, height = pose
    encoded = reaction_image(mood)
    lines.extend([
        f'<g id="ian-reaction" data-mood="{mood}">',
        f'<title>Ian reacts to {count:,} GitHub contributions today (UTC)</title>',
        '<g clip-path="url(#portrait)">',
        f'<g transform="translate({x} {y}) scale({scale})">',
        f'<image width="{width}" height="{height}" clip-path="url(#ian-{mood})" '
        f'xlink:href="data:image/png;base64,{encoded}"/>',
        '</g>',
    ])
    if mood not in ("calm", "pout"):
        lines.append(f'<use xlink:href="#effect-{mood}"/>')
    lines.extend([
        '</g>',
        '<g transform="translate(719 908) rotate(-4 99 48)">',
        '<g class="reaction" text-anchor="middle">',
        '<use xlink:href="#ian-bubble"/>',
        f'<use xlink:href="#mood-{mood}" x="34" y="-12"/>',
        f'<text x="110" y="2" font-size="16" fill="white">{count:,} TODAY</text>',
        f'<text x="98" y="43" font-size="22" fill="#282830">{escape(message[0])}</text>',
        f'<text x="98" y="70" font-size="23" fill="#c61760">{escape(message[1])}</text>',
        '</g></g>',
        '<use xlink:href="#activity-overlay"/>',
        '</g>',
    ])


def render_activity(lines, label, activity):
    colors = ["#d7d7df", "#ffb9d5", "#ff81b4", "#ed4088", "#981451"]
    counts = [count for _, count in activity]
    render_reaction(lines, *activity[-1])
    # Square-root scaling keeps lighter days visible even with a single large spike.
    peak = max(counts)
    lines.append('<g id="calendar" transform="translate(78 856)">')
    for index, (day, count) in enumerate(activity):
        week, weekday = divmod(index, 7)
        level = 0 if not count else 1 + min(3, int(4 * (count / peak) ** 0.5))
        lines.append(f'<rect x="{week * 24}" y="{weekday * 24}" width="20" height="20" '
                     f'rx="2" fill="{colors[level]}"/>')
        if weekday == 0 and day.day <= 7 and week < weeks_visible - 1:
            label(week * 24, -13, day.strftime("%b").upper(), 16, 33, "#51515c", "start")
    lines.append("</g>")
    for index, color in enumerate(colors):
        lines.append(f'<rect x="{546 + index * 22}" y="721" width="18" height="18" fill="{color}"/>')
    period = f'{activity[0][0]:%d %b %Y} — {activity[-1][0]:%d %b %Y}'.upper()
    label(30, 794, period, 18, 252, "#50505b", "start")
    for x, value, caption in [
        (30, sum(counts), "CONTRIBUTIONS"),
        (281, sum(count > 0 for count in counts), "ACTIVE DAYS"),
        (512, peak, "BEST DAY"),
    ]:
        text = f"{value:,}"
        label(x, 1096, text, 39, len(text) * 19, anchor="start")
        label(x, 1121, caption, 17, len(caption) * 10, "#555461", "start")


skill_cells = {"TypeScript": 0, "Swift": 1, "Rust": 2, "Luau": 3, "Lua": 4, "MDX": 5, "JavaScript": 6}


def skill_icon(lines, cell, x, y, size):
    # The artwork has irregular gutters. Clip each sprite before scaling it into its slot.
    row, column = divmod(cell, 3)
    left = (0, 412, 840)[column]
    top, height = ((0, 428), (432, 388), (820, 434))[row]
    scale = size / max(412, height)
    width_px, height_px = 412 * scale, height * scale
    x += (size - width_px) / 2
    y += (size - height_px) / 2
    lines.append(
        f'<svg x="{x:.2f}" y="{y:.2f}" width="{width_px:.2f}" height="{height_px:.2f}" '
        f'viewBox="{left} {top} 412 {height}" '
        f'overflow="hidden"><use xlink:href="#skill-sheet"/></svg>'
    )


def render_languages(lines, label, ranked, total):
    rows = ranked[:7]
    if len(ranked) > 7:
        rows.append(("Other", sum(size for _, size in ranked[7:])))
    lines.append('<g id="inventory" transform="translate(487 1150)">')
    label(680, 68, f"{len(ranked)} LANGUAGES", 18, 131, "#51515c", "end")
    for index, (name, size) in enumerate(rows):
        cell = 7 if index == 7 else skill_cells.get(name, 8)
        percent = f"{size / total:.2%}"
        if index < 3:
            x = index * 234
            lines.append(f'<use xlink:href="#equipped" x="{x}" y="110"/>')
            skill_icon(lines, cell, x + 6, 119, 85)
            label(x + 97, 167, name, 22, min(102, len(name) * 11), "white", "start")
            label(x + 97, 209, percent, 24, 85, "#ffbfda", "start")
            label(x + 48, 223, "★★★", 17, 56, "#ffca46")
        else:
            if index == 3:
                label(0, 284, "SUB SKILLS", 19, 104, anchor="start")
                lines.append('<path d="M118 277H680" stroke="#afafb9"/>')
            x = 60 + (index - 3) * 140
            lines.append(f'<use xlink:href="#reserve" x="{x - 44}" y="301"/>')
            skill_icon(lines, cell, x - 34, 306, 68)
            label(x, 408, name, 19, min(130, len(name) * 10))
            label(x, 434, percent, 18, 62, "#555461")
    lines.append("</g>")


def render_projects(lines, label, projects):
    # Keep normal labels at their natural width. Only constrain unusually wide strings.
    def column_width(text, size, limit):
        units = sum(1 if c in "WMwm" else .8 if c.isupper() else .65 for c in text)
        return limit if units * size > limit else None

    lines.append('<g id="projects" transform="translate(30 1625)">')
    if not projects:
        label(0, 180, "No public projects yet", 22, 214, anchor="start")
    for index, project in enumerate(projects):
        y = 130 + 65 * index
        name = project["name"]
        language = (project["primaryLanguage"] or {}).get("name", "—")
        pushed = project["pushedAt"][:10]
        lines.append(f'<use xlink:href="#project-slot" y="{y}"/>')
        if column_width(name, 21, 230):
            middle = len(name) // 2
            breaks = [i + 1 for i, c in enumerate(name) if c in "-_." and abs(i + 1 - middle) <= 3]
            split = min(breaks, key=lambda i: abs(i - middle), default=middle)
            for offset, part in [(22, name[:split]), (42, name[split:])]:
                label(59, y + offset, part, 18, column_width(part, 18, 230), anchor="start")
        else:
            label(59, y + 33, name, 21, anchor="start")
        label(310, y + 33, language, 19, column_width(language, 19, 134), "#525260", "start")
        label(568, y + 33, pushed, 19, color="#454551", anchor="end")
    lines.append("</g>")


def render_boss(activity):
    today = activity[-1][0]
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    count = sum(amount for day, amount in activity if monday <= day <= today)
    hp = max(0, 1000 - count)
    start = monday.strftime("%d" if monday.month == sunday.month else "%d %b")
    week = f"{start} – {sunday:%d %b}".upper()

    # Right-align the five-pixel glyphs, with half-width spaces.
    digits = []
    x = 1
    for char in reversed(f"{hp} / 1000 HP"):
        if char == " ":
            x -= 3
            continue
        x -= 6
        glyph = "slash" if char == "/" else char
        digits.append(f'<use x="{x}" xlink:href="#digit-{glyph}"/>')

    template = Path(__file__).with_name("weekly-boss.svg.tmpl")
    output = Template(template.read_text()).substitute(
        fighter=reaction_image("fighter"),
        state="cleared" if hp == 0 else "fighting",
        start=monday.isoformat(),
        week=week,
        hp=hp,
        hp_digits="\n".join(digits),
        hp_width=f"{hp * 520 / 1000:g}",
        count=f"{count:,}",
        count_size=23 if count < 10000 else 19,
        unit="CONTRIBUTION" if count == 1 else "CONTRIBUTIONS",
    )
    ElementTree.fromstring(output)
    return output


def render(source, stats, totals):
    if source.count(marker) != 1 or source.count(overlay_marker) != 1:
        raise ValueError("Missing artwork boundary")
    background, dynamic = source.split(marker)
    _, foreground = dynamic.split(overlay_marker)
    lines = [background + marker, '<g font-family="Arial,sans-serif" font-weight="bold">']

    def label(x, y, value, size, width=None, color="#24242b", anchor="middle"):
        fit = f' textLength="{width}" lengthAdjust="spacingAndGlyphs"' if width is not None else ""
        lines.append(
            f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" text-anchor="{anchor}"'
            f'{fit}>{escape(value)}</text>'
        )

    render_achievements(lines, label, {**stats, "languages": len(totals)})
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
    ranked = sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))
    for x, (name, size) in zip([868, 986, 1105], ranked):
        icon = initials.get(name, name[:3])
        label(x, 531, icon, 31, min(85, len(icon) * 19), "white")
        label(x, 555, f"{100 * size / total:.2f}%", 16, 55, "#ffdaea")
        label(x, 581, name, 16, min(100, len(name) * 8))
    label(897, 622, f"{len(totals)} LANGUAGES", 18, 124, "white")
    label(1075, 622, f'{stats["issueComments"]:,} COMMENTS', 18, 140, "white")
    render_activity(lines, label, stats["activity"])
    render_languages(lines, label, ranked, total)
    render_projects(lines, label, stats["projects"])
    lines.extend(["</g>", overlay_marker + foreground])
    output = "\n".join(lines)
    ElementTree.fromstring(output)
    return output


if __name__ == "__main__":
    today = datetime.now(timezone.utc).date()
    stats, languages = collect(os.environ["GITHUB_REPOSITORY_OWNER"], today)
    artwork = render(profile.read_text(), stats, languages)
    battle = render_boss(stats["activity"])
    profile.write_text(artwork)
    profile.with_name("weekly-boss.svg").write_text(battle)
