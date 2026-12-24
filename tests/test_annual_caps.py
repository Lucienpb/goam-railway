import unittest
from datetime import date
from unittest.mock import MagicMock, call, patch

from streamlit.testing.v1 import AppTest

from admin.annual_caps_page import _pending_players, _prepare_preview
from utils.annual_caps import (
    apply_cap_updates, confirmed_cap, player_caps_by_membership, preserve_cap_metadata,
)
from utils.handicap_scraper import HandicapLookupError


class AnnualCapTests(unittest.TestCase):
    def test_january_caps_are_provisional_before_31_january(self):
        app = AppTest.from_string(
            "from admin.annual_caps_page import show_annual_caps_page\n"
            "show_annual_caps_page()\n"
        )
        with patch("admin.annual_caps_page.current_goam_date", return_value=date(2027, 1, 30)), \
             patch("admin.annual_caps_page.read_document", return_value=(
                 [{"name": "Jane", "membership": "001", "handicap_index": 12.5}], 1
             )):
            app.run()
        self.assertIn("provisional", app.info[0].value)
        self.assertEqual(len(app.text_input), 2)

    def test_draft_refresh_does_not_change_current_cap_or_confirm_next_year(self):
        players = [{
            "name": "Jane", "membership": "001", "handicap_index": 12.5,
            "handicap_cap_year": 2026,
        }]
        first = apply_cap_updates(players, [(0, 10.1, "hna")], 2027, "first", "admin", provisional=True)
        refreshed = apply_cap_updates(first, [(0, 11.2, "hna")], 2027, "second", "admin", provisional=True)
        self.assertEqual(confirmed_cap(refreshed[0], 2026), 12.5)
        self.assertIsNone(confirmed_cap(refreshed[0], 2027))
        self.assertEqual(refreshed[0]["handicap_cap_drafts"]["2027"]["cap"], 11.2)
        final = apply_cap_updates(refreshed, [(0, 11.5, "hna")], 2027, "final", "admin")
        self.assertEqual(confirmed_cap(final[0], 2027), 11.5)
        self.assertNotIn("handicap_cap_drafts", final[0])
        self.assertEqual(final[0]["handicap_cap_history"][0]["cap"], 12.5)
        self.assertEqual(players[0]["handicap_index"], 12.5)

    def test_partial_save_preserves_previous_caps_and_skips_confirmed_on_retry(self):
        players = [
            {"name": "Jane", "membership": "001", "handicap_index": 12.5},
            {"name": "John", "membership": "002", "handicap_index": 14.0},
        ]
        updated = apply_cap_updates(players, [(0, 0.0, "hna")], 2027, "time", "admin")
        self.assertEqual(confirmed_cap(updated[0], 2027), 0.0)
        self.assertIsNone(confirmed_cap(updated[1], 2027))
        self.assertEqual(updated[1]["handicap_index"], 14.0)
        self.assertEqual([p["name"] for _, p in _pending_players(updated, 2027)], ["John"])
        self.assertEqual(updated[0]["handicap_cap_history"][0]["cap"], 12.5)
        self.assertEqual(players[0]["handicap_index"], 12.5)

    def test_changed_cap_is_unconfirmed_but_history_is_retained(self):
        previous = {
            "membership": "001", "handicap_index": 10.0, "handicap_cap_year": 2027,
            "handicap_cap_history": [{"year": 2027, "cap": 10.0}],
            "handicap_cap_drafts": {"2028": {"cap": 9.0}},
        }
        same = preserve_cap_metadata(previous, {"membership": "001", "handicap_index": 10.0})
        changed = preserve_cap_metadata(previous, {"membership": "001", "handicap_index": 11.0})
        changed_member = preserve_cap_metadata(previous, {"membership": "002", "handicap_index": 10.0})
        self.assertEqual(confirmed_cap(same, 2027), 10.0)
        self.assertIsNone(confirmed_cap(changed, 2027))
        self.assertIsNone(confirmed_cap(changed_member, 2027))
        self.assertEqual(changed["handicap_cap_history"], previous["handicap_cap_history"])
        self.assertEqual(changed["handicap_cap_drafts"]["2028"]["cap"], 9.0)
        self.assertNotIn("handicap_cap_drafts", changed_member)

    def test_lookup_failures_and_ambiguous_members_remain_pending(self):
        players = [
            {"name": "Jane", "membership": "001"},
            {"name": "John", "membership": "002"},
            {"name": "Duplicate", "membership": "002"},
            {"name": "Pending", "membership": "003"},
        ]
        with patch("admin.annual_caps_page.lookup_handicap", side_effect=[
            ("Jane Smith", 0.0), HandicapLookupError("HNA failed.")
        ]) as lookup:
            progress = MagicMock()
            preview = _prepare_preview(players, 7, 2027, page=object(), on_progress=progress)
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(preview["rows"][0]["cap"], 0.0)
        self.assertIn("Duplicate", preview["rows"][1]["status"])
        self.assertEqual(preview["rows"][3]["status"], "HNA failed.")
        self.assertIsNone(player_caps_by_membership(players, 2027)["002"])
        self.assertEqual(progress.call_args_list, [
            call(1, 4), call(2, 4), call(3, 4), call(4, 4),
        ])

    def test_nonfinite_cap_is_rejected(self):
        with self.assertRaises(ValueError):
            apply_cap_updates([{}], [(0, float("nan"), "manual")], 2027, "time", "admin")

    def test_admin_can_refresh_draft_then_retrieve_a_fresh_final_cap(self):
        state = {
            "players": [{"name": "Jane", "membership": "001", "handicap_index": 12.5}],
            "version": 1,
            "date": date(2026, 12, 24),
        }

        def save_players(_path, players, sha):
            self.assertEqual(sha, state["version"])
            state["players"] = players
            state["version"] += 1

        app = AppTest.from_string(
            "from admin.annual_caps_page import show_annual_caps_page\n"
            "show_annual_caps_page()\n"
        )
        app.session_state.username = "admin"
        with patch("admin.annual_caps_page.current_goam_date", side_effect=lambda: state["date"]), \
             patch("admin.annual_caps_page.read_document",
                   side_effect=lambda _: (state["players"], state["version"])), \
             patch("admin.annual_caps_page.save_versioned", side_effect=save_players), \
             patch("admin.annual_caps_page.handicap_session", return_value=MagicMock()), \
             patch("admin.annual_caps_page.lookup_handicap", side_effect=[
                 ("Jane", 10.1), ("Jane", 11.2), ("Jane", 11.5)
             ]):
            app.run()
            for expected in (10.1, 11.2):
                app.text_input[0].set_value("member")
                app.text_input[1].set_value("password")
                app.button[0].click().run()
                app.button[-1].click().run()
                self.assertEqual(len(app.exception), 0)
                self.assertEqual(state["players"][0]["handicap_index"], 12.5)
                self.assertIsNone(confirmed_cap(state["players"][0], 2027))
                self.assertEqual(state["players"][0]["handicap_cap_drafts"]["2027"]["cap"], expected)

            state["date"] = date(2027, 1, 31)
            app.run()
            app.text_input[0].set_value("member")
            app.text_input[1].set_value("password")
            app.button[0].click().run()
            app.button[-1].click().run()
            self.assertEqual(len(app.exception), 0)

        self.assertEqual(confirmed_cap(state["players"][0], 2027), 11.5)
        self.assertNotIn("handicap_cap_drafts", state["players"][0])
        self.assertNotIn("password", str(state["players"]))

    def test_january_draft_preview_cannot_be_confirmed_after_date_changes(self):
        state = {"date": date(2027, 1, 30)}
        app = AppTest.from_string(
            "from admin.annual_caps_page import show_annual_caps_page\n"
            "show_annual_caps_page()\n"
        )
        players = [{"name": "Jane", "membership": "001", "handicap_index": 12.5}]
        with patch("admin.annual_caps_page.current_goam_date", side_effect=lambda: state["date"]), \
             patch("admin.annual_caps_page.read_document", return_value=(players, 1)), \
             patch("admin.annual_caps_page.handicap_session", return_value=MagicMock()), \
             patch("admin.annual_caps_page.lookup_handicap", return_value=("Jane", 10.1)), \
             patch("admin.annual_caps_page.save_versioned") as save:
            app.run()
            app.text_input[0].set_value("member")
            app.text_input[1].set_value("password")
            app.button[0].click().run()
            self.assertEqual(len(app.button), 3)
            state["date"] = date(2027, 1, 31)
            app.run()
            self.assertEqual(len(app.button), 2)
            self.assertIn("changed", app.warning[0].value)
            save.assert_not_called()

    def test_admin_can_review_and_save_successful_hna_caps(self):
        state = {
            "players": [
                {"name": "Jane", "membership": "001", "handicap_index": 12.5},
                {"name": "John", "membership": "002", "handicap_index": 14.0},
            ],
            "version": 1,
        }

        def read_players(_path):
            return state["players"], state["version"]

        def save_players(_path, players, sha):
            self.assertEqual(sha, state["version"])
            state["players"] = players
            state["version"] += 1

        app = AppTest.from_string(
            "from admin.annual_caps_page import show_annual_caps_page\n"
            "show_annual_caps_page()\n"
        )
        app.session_state.username = "admin"
        session = MagicMock()
        with patch("admin.annual_caps_page.current_goam_date", return_value=date(2027, 1, 31)), \
             patch("admin.annual_caps_page.read_document", side_effect=read_players), \
             patch("admin.annual_caps_page.save_versioned", side_effect=save_players), \
             patch("admin.annual_caps_page.handicap_session", return_value=session), \
             patch("admin.annual_caps_page.lookup_handicap", side_effect=[
                 ("Jane", 10.1), HandicapLookupError("Unavailable.")
             ]):
            app.run()
            app.text_input[0].set_value("member")
            app.text_input[1].set_value("password")
            app.button[0].click().run()
            self.assertEqual(len(app.exception), 0)
            app.button[-1].click().run()
            self.assertEqual(len(app.exception), 0)

            self.assertEqual(confirmed_cap(state["players"][0], 2027), 10.1)
            self.assertIsNone(confirmed_cap(state["players"][1], 2027))
            self.assertEqual(state["players"][1]["handicap_index"], 14.0)

            app.button[1].click().run()
            app.session_state["annual_cap_editor"] = {
                "edited_rows": {0: {"Proposed cap": 0.0}},
                "added_rows": [],
                "deleted_rows": [],
            }
            app.button[-1].click().run()
            self.assertEqual(len(app.exception), 0)

        self.assertEqual(confirmed_cap(state["players"][1], 2027), 0.0)
        self.assertEqual(state["players"][1]["handicap_cap_history"][-1]["source"], "manual")


if __name__ == "__main__":
    unittest.main()
