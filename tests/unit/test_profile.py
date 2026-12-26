import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".github/scripts"))
import render_profile as card


class ProfileTests(unittest.TestCase):
    def test_best_streak_counts_across_years_but_not_gaps(self):
        days = {date(2026, 1, 1): 9, date(2025, 12, 31): 1, date(2026, 1, 3): 1,
                date(2026, 1, 4): 0, date(2026, 1, 5): 1}
        self.assertEqual(card.best_streak(days), 2)
        self.assertEqual(card.best_streak({date(2026, 1, 1): 0}), 0)

    def test_achievement_thresholds(self):
        for key, target, title in [
            ("best_streak", 100, "Touch Grass"),
            ("best_day", 500, "No Sleep"),
            ("commits", 10000, "Keyboard Destroyer"),
            ("languages", 30, "Multilingual"),
            ("best_streak", 365, "Unemployed Behavior"),
        ]:
            for offset in [-1, 0, 1]:
                with self.subTest(title=title, offset=offset):
                    metrics = dict(best_streak=0, best_day=0, commits=0, languages=0)
                    metrics[key] = target + offset
                    lines = []
                    card.render_achievements(lines, lambda *args, **kwargs: None, metrics)
                    panel = ElementTree.fromstring('<svg xmlns:xlink="http://www.w3.org/1999/xlink">'
                                                   + "".join(lines) + "</svg>")
                    badge = panel.find(f".//g[@data-name='{title}']")
                    self.assertEqual(badge.get("data-state"), "locked" if offset < 0 else "unlocked")
                    self.assertEqual("#award-lock" in ElementTree.tostring(badge, encoding="unicode"), offset < 0)

    def test_streak_crosses_year_and_allows_unfinished_today(self):
        today = date(2026, 1, 2)
        days = {date(2025, 12, 31): 1, date(2026, 1, 1): 2, today: 0}
        self.assertEqual(card.streak(days, today), 2)
        days[today] = 1
        self.assertEqual(card.streak(days, today), 3)
        days[date(2026, 1, 1)] = 0
        self.assertEqual(card.streak(days, today), 1)
        days[today] = 0
        self.assertEqual(card.streak(days, today), 0)

    def test_language_pages_and_render(self):
        def page(size, more):
            edge = {"size": size, "node": {"name": "A&B"}}
            return {"user": {"repositories": {
                "nodes": [{"languages": {"totalSize": size, "edges": [edge]}}],
                "pageInfo": {"hasNextPage": more, "endCursor": "next"},
            }}}

        fields = "followers following repositoriesContributedTo issues issueComments pullRequests"
        user = {field: {"totalCount": 2} for field in fields.split()}
        user["contributionsCollection"] = {"contributionYears": [2026, 2023]}
        user["projects"] = {"nodes": [
            {"name": "Unagys", "visibility": "PUBLIC", "pushedAt": "2026-02-10"},
            {"name": "hidden-repo", "visibility": "PRIVATE"},
            {"name": "demo-project", "visibility": "PUBLIC", "pushedAt": "2026-02-09", "primaryLanguage": None},
        ]}
        week = {"contributionDays": [{"date": "2026-02-10", "contributionCount": 1}]}
        previous = {"contributionDays": [{"date": "2025-12-31", "contributionCount": 8},
                                         {"date": "2025-12-30", "contributionCount": 0}]}
        old = {"contributionDays": [{"date": "2023-07-01", "contributionCount": 500},
                                    {"date": "2023-07-02", "contributionCount": 1}]}
        responses = [
            {"user": user, "search": {"issueCount": 4}},
            {"user": {"contributionsCollection": {"contributionCalendar": {"weeks": [week]}}}},
            {"user": {"contributionsCollection": {"contributionCalendar": {"weeks": [previous]}}}},
            {"user": {"contributionsCollection": {"contributionCalendar": {"weeks": [old]}}}},
            page(4, True), page(6, False),
        ]
        with (
            patch.object(card, "query", side_effect=responses) as api,
            patch.object(card, "commit_count", return_value=1234),
        ):
            stats, totals = card.collect("unagys", date(2026, 2, 10))
        self.assertEqual(api.call_args.kwargs["after"], "next")
        self.assertEqual(totals, {"A&B": 10})
        self.assertEqual(stats["activity"][0][0].weekday(), 0)
        self.assertEqual(len(stats["activity"]), 177)
        self.assertEqual(sum(count for _, count in stats["activity"]), 9)
        self.assertEqual((stats["streak"], stats["best_streak"], stats["best_day"]), (1, 2, 500))
        source = card.profile.read_text()
        output = card.render(source, stats, totals)
        self.assertIn("A&amp;B", output)
        self.assertIn("1,234", output)
        self.assertIn("100.00%", output)
        self.assertEqual([repo["name"] for repo in stats["projects"]], ["demo-project"])
        self.assertIn("demo-project", output)
        self.assertNotIn("hidden-repo", output)
        self.assertEqual(output.split(card.marker)[0], source.split(card.marker)[0])
        self.assertEqual(card.render(output, stats, totals), output)

        names = ["MacHooSDK", "lua-aegis", "an-extra-long-project-name"]
        stats["projects"] = [dict(stats["projects"][0], name=name) for name in names]
        svg = ElementTree.fromstring(card.render(source, stats, totals))
        panel = svg.find(".//*[@id='achievements']")
        self.assertEqual(len(panel.findall(".//*[@data-state='unlocked']")), 1)
        self.assertEqual(len(panel.findall(".//*[@data-state='locked']")), 4)
        self.assertIn("1 / 5", list(panel.itertext()))
        cells = svg.findall(".//*[@id='calendar']/{*}rect")
        self.assertEqual(len(cells), len(stats["activity"]))
        inventory = svg.findall(".//*[@id='inventory']/{*}text")
        self.assertIn("A&B", [item.text for item in inventory])
        labels = svg.findall(".//*[@id='projects']/{*}text[@text-anchor='start']")
        self.assertEqual("".join(t.text for t in labels if t.text != "—"), "".join(names))
        self.assertFalse(any("textLength" in t.attrib for t in labels[:4]))

    def test_project_portrait_fits_panel(self):
        panel = ElementTree.parse(card.profile).find(".//*[@id='repos']")
        photo = panel.find(".//{*}image")
        for pos, size in [("x", "width"), ("y", "height")]:
            edge = float(photo.get(pos, 0)) + float(photo.get(size))
            self.assertLessEqual(edge, float(panel.find("{*}rect").get(size)))

    def test_empty_week_uses_neutral_cells_without_future_dates(self):
        lines = []
        activity = [(date(2026, 2, 9), 0), (date(2026, 2, 10), 0)]
        card.render_activity(lines, lambda *args, **kwargs: None, activity)
        cells = [line for line in lines if 'rx="2"' in line]
        self.assertEqual(len(cells), 2)
        self.assertTrue(all("#d7d7df" in cell for cell in cells))

    def test_missing_artwork_is_rejected(self):
        with self.assertRaises(ValueError):
            card.render("<svg/>", {}, {})

    def test_language_breakdown_groups_tail_and_preserves_total(self):
        labels = []
        ranked = [(f"lang{index}", size) for index, size in enumerate([40, 20, 10, 9, 8, 6, 4, 2, 1])]
        lines = []
        card.render_languages(lines, lambda x, y, text, *args, **kwargs: labels.append(text), ranked, 100)
        self.assertEqual(labels[0], "9 LANGUAGES")
        self.assertEqual(labels[-2:], ["Other", "3.00%"])
        self.assertEqual(sum("#equipped" in line for line in lines), 3)
        self.assertEqual(sum("#reserve" in line for line in lines), 5)
        self.assertEqual(sum("#skill-sheet" in line for line in lines), 8)
        self.assertEqual(sum(float(value[:-1]) for value in labels if value.endswith("%")), 100)

    def test_skill_icons_follow_languages_when_order_changes(self):
        ranked = [("Swift", 50), ("Rust", 25), ("Python", 15), ("TypeScript", 10)]
        with patch.object(card, "skill_icon") as icon:
            card.render_languages([], lambda *args, **kwargs: None, ranked, 100)
        self.assertEqual([call.args[1] for call in icon.call_args_list], [1, 2, 8, 0])
