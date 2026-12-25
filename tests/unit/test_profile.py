import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / ".github/scripts"))
import render_profile as card


class ProfileTests(unittest.TestCase):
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
        user["contributionsCollection"] = {"contributionYears": [2026]}
        week = {"contributionDays": [{"date": "2026-02-10", "contributionCount": 1}]}
        responses = [
            {"user": user, "search": {"issueCount": 4}},
            {"user": {"contributionsCollection": {"contributionCalendar": {"weeks": [week]}}}},
            page(4, True), page(6, False),
        ]
        with (
            patch.object(card, "query", side_effect=responses) as api,
            patch.object(card, "commit_count", return_value=1234),
        ):
            stats, totals = card.collect("unagys", date(2026, 2, 10))
        self.assertEqual(api.call_args.kwargs["after"], "next")
        self.assertEqual(totals, {"A&B": 10})
        source = card.profile.read_text()
        output = card.render(source, stats, totals)
        self.assertIn("A&amp;B", output)
        self.assertIn("1,234", output)
        self.assertIn("100.00%", output)
        self.assertEqual(output.split(card.marker)[0], source.split(card.marker)[0])
        self.assertEqual(card.render(output, stats, totals), output)

    def test_missing_artwork_is_rejected(self):
        with self.assertRaises(ValueError):
            card.render("<svg/>", {}, {})
