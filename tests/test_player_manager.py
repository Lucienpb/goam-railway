import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from admin.annual_caps_page import _pending_players
from admin.data_manager_page import (
    delta_load_players, full_load_goam_scores, full_load_pairings, full_load_players,
)
from apps.scores_app import _blocked_archived_scores, _linked_score_names, _warn_ambiguous_score_names
from backend.goam_calculator import GOAMCalculator
from utils.name_utils import build_alias_map, normalize_name
from utils.player_records import (
    find_account_player, merge_player_record, validate_player_record,
)
from utils.storage import ConcurrentUpdateError


class PlayerManagerTests(unittest.TestCase):
    def test_create_edit_archive_and_restore_preserve_player_data(self):
        state = {"players": [], "version": 1}

        def save(_path, players, sha):
            self.assertEqual(sha, state["version"])
            state["players"] = players
            state["version"] += 1

        app = AppTest.from_string(
            "from admin.user_data_page import show_user_data_page\n"
            "show_user_data_page()\n"
        )
        with patch("admin.user_data_page.read_document",
                   side_effect=lambda _: (state["players"], state["version"])), \
             patch("admin.user_data_page.save_versioned", side_effect=save):
            app.run()
            app.text_input[0].set_value("Jane Smith")
            app.text_input[1].set_value("001")
            app.button[0].click().run()
            self.assertFalse(app.exception)
            self.assertEqual(state["players"][0]["name"], "Jane Smith")
            self.assertIsNone(state["players"][0]["handicap_index"])

            app.radio[0].set_value("Edit player").run()
            app.text_input[0].set_value("Jane Wright")
            app.button[0].click().run()
            self.assertFalse(app.exception)
            self.assertEqual(state["players"][0]["previous_names"], ["Jane Smith"])

            app.radio[0].set_value("Archive player").run()
            app.checkbox[0].check().run()
            app.button[0].click().run()
            self.assertTrue(state["players"][0]["archived"])
            self.assertEqual(state["players"][0]["previous_names"], ["Jane Smith"])

            app.radio[0].set_value("Restore player").run()
            app.checkbox[0].check().run()
            app.button[0].click().run()
            self.assertFalse(state["players"][0]["archived"])
            self.assertEqual(state["players"][0]["membership"], "001")
            self.assertFalse(app.exception)

    def test_player_identity_validation_includes_archived_and_former_names(self):
        other = {"name": "Jane Wright", "membership": "001", "archived": True,
                 "previous_names": ["Jane Smith"]}
        with self.assertRaisesRegex(ValueError, "name"):
            validate_player_record({"name": " jane   smith ", "membership": "002"}, [other])
        with self.assertRaisesRegex(ValueError, "membership"):
            validate_player_record({"name": "John Smith", "membership": "001"}, [other])
        with self.assertRaisesRegex(ValueError, "name"):
            validate_player_record({"name": "John Smith", "membership": "002", "Nick1": "Jane Wright"}, [other])
        edited = merge_player_record(other, {
            "name": "Jane Wright", "membership": "003", "handicap_index": None,
        })
        self.assertTrue(edited["archived"])
        self.assertEqual(edited["previous_names"], ["Jane Smith"])
        players = [other, {"name": "John Smith", "membership": "002"}]
        self.assertIsNone(find_account_player(players, {"name": "Jane Smith", "hna_number": "002"}))

    def test_archive_rejects_concurrent_changes_without_mutating_player(self):
        players = [{"name": "Jane Smith", "membership": "001", "handicap_index": 12}]
        app = AppTest.from_string(
            "from admin.user_data_page import show_user_data_page\n"
            "show_user_data_page()\n"
        )
        with patch("admin.user_data_page.read_document", return_value=(players, 1)), \
             patch("admin.user_data_page.save_versioned", side_effect=ConcurrentUpdateError("Changed")):
            app.run()
            app.radio[0].set_value("Archive player").run()
            app.checkbox[0].check().run()
            app.button[0].click().run()
        self.assertTrue(any("changed in another session" in error.value for error in app.error))
        self.assertNotIn("archived", players[0])

    def test_archived_player_keeps_linked_history_and_account(self):
        players = [{
            "name": "Jane Wright", "previous_names": ["Jane Smith"], "membership": "001",
            "archived": True, "Nick1": "Janey",
        }]
        recorded = pd.DataFrame([
            {"Name": "Jane Smith", "Strokes": 90, "IPS": 30, "Course": "A", "Month": "Feb'26", "Team": ""},
            {"Name": "Jane Wright", "Strokes": 85, "IPS": 35, "Course": "B", "Month": "Mar'26", "Team": ""},
            {"Name": "Janey", "Strokes": 86, "IPS": 33, "Course": "C", "Month": "Apr'26", "Team": ""},
        ])
        linked = _linked_score_names(recorded, players)
        self.assertEqual(recorded["Name"].tolist(), ["Jane Smith", "Jane Wright", "Janey"])
        self.assertEqual(linked["Name"].tolist(), ["Jane Wright", "Jane Wright", "Jane Wright"])
        self.assertEqual(GOAMCalculator.calculate_best_six_ips(linked)["Rounds_Played"].tolist(), [3])
        self.assertEqual(find_account_player(players, {"name": "Jane Smith"})["name"], "Jane Wright")
        aliases = build_alias_map(pd.DataFrame(players))
        self.assertEqual(normalize_name("Jane Smith", aliases), "Jane Wright")

    def test_changed_nickname_remains_linked_and_ambiguous_names_are_not_merged(self):
        previous = {"name": "Jane Smith", "membership": "001", "Nick1": "Janey"}
        renamed = merge_player_record(previous, {
            "name": "Jane Smith", "membership": "001", "Nick1": "J", "handicap_index": None,
        })
        self.assertEqual(renamed["previous_names"], ["Janey"])
        frame = pd.DataFrame({"Name": ["Janey", "Jane Smith"]})
        linked = _linked_score_names(frame, [renamed])
        self.assertEqual(linked["Name"].tolist(), ["Jane Smith", "Jane Smith"])
        other = {"name": "Joan Black", "Nick1": "Janey"}
        self.assertEqual(_linked_score_names(frame, [renamed, other])["Name"][0], "Janey")
        with patch("apps.scores_app.st.warning") as warning:
            _warn_ambiguous_score_names(frame, [renamed, other])
        warning.assert_called_once()

    def test_profile_links_former_name_and_shows_all_rounds_after_archive(self):
        user = {"name": "Jane Smith", "hna_number": "001", "role": "member",
                "username_display": "Jane.Smith", "verified": False}
        players = [{"name": "Jane Wright", "membership": "001", "previous_names": ["Jane Smith"],
                    "archived": True, "handicap_index": 12.5}]
        scores = {
            "Feb'26": {"course": "A", "players": [{"name": "Jane Smith", "strokes": 90, "ips": 30}]},
            "Mar'26": {"course": "B", "players": [{"name": "Jane Wright", "strokes": 85, "ips": 35}]},
        }
        with patch("auth.profile_page.get_user", return_value=user), \
             patch("auth.profile_page.get_photo", return_value=None), \
             patch("auth.profile_page.load_json",
                   side_effect=lambda path: players if path == "data/players.json" else scores):
            app = AppTest.from_string(
                "from auth.profile_page import show_profile_page\n"
                "show_profile_page('jane.smith')\n"
            ).run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Games Played:** 2" in item.value for item in app.markdown))

    def test_profile_does_not_show_stats_when_account_identifiers_conflict(self):
        user = {"name": "Jane Smith", "hna_number": "002", "role": "member",
                "username_display": "Jane.Smith", "verified": False}
        players = [{"name": "Jane Smith", "membership": "001"},
                   {"name": "John Brown", "membership": "002"}]
        with patch("auth.profile_page.get_user", return_value=user), \
             patch("auth.profile_page.get_photo", return_value=None), \
             patch("auth.profile_page.load_json", return_value=players) as load:
            app = AppTest.from_string(
                "from auth.profile_page import show_profile_page\n"
                "show_profile_page('jane.smith')\n"
            ).run()
        self.assertFalse(app.exception)
        self.assertTrue(any("No unique player" in warning.value for warning in app.warning))
        load.assert_called_once_with("data/players.json")

    def test_generator_excludes_archived_players_but_keeps_pairing_history(self):
        players = [
            {"name": "Jane Wright", "previous_names": ["Jane Smith"], "membership": "001",
             "archived": True, "team": "", "Nick1": ""},
            {"name": "John Brown", "membership": "002", "team": "", "Nick1": ""},
            {"name": "Alex Black", "membership": "003", "team": "", "Nick1": ""},
            {"name": "Kim Green", "membership": "004", "team": "", "Nick1": ""},
            {"name": "Lee White", "membership": "005", "team": "", "Nick1": "", "archived": True},
        ]
        pairings = {"Feb'26": {"course": "A", "fourballs": [
            {"fourball": 1, "players": ["Jane Smith", "John Brown"]}
        ]}}
        app = AppTest.from_string(
            "from apps.pairing_app import run\n"
            "run('generator')\n"
        )
        app.session_state["pairing_selected_players"] = ["Jane Wright", "John Brown"]
        app.session_state["pairing_generated_groups"] = [["Jane Wright", "John Brown", "Alex Black"]]
        with patch("apps.pairing_app.load_json", side_effect=lambda path: {
            "data/players.json": players,
            "data/pairings.json": pairings,
            "data/scorecard_template.json": [],
        }[path]):
            app.run()
            self.assertFalse(app.exception)
            self.assertNotIn("Jane Wright", app.multiselect[0].options)
            self.assertNotIn("Jane Wright", app.multiselect[0].value)
            self.assertNotIn("Lee White", app.multiselect[0].options)
            self.assertTrue(any("archived player" in item.value for item in app.warning))
            app.text_input[0].set_value("Jane Smith")
            next(button for button in app.button if button.label == "Add Guest").click().run()
            self.assertTrue(any("Archived players must be restored" in item.value for item in app.error))

    def test_archived_players_cannot_be_added_to_new_rounds_or_cap_updates(self):
        players = [
            {"name": "Jane Wright", "previous_names": ["Jane Smith"], "membership": "001",
             "archived": True, "archived_at": "2026-12-24T16:00:00+00:00"},
            {"name": "John Brown", "membership": "002"},
        ]
        self.assertEqual([p["name"] for _, p in _pending_players(players, 2027)], ["John Brown"])
        records = [{"name": "Jane Smith"}]
        self.assertEqual(_blocked_archived_scores(records, players, {}, "Mar'27"), ["Jane Smith"])
        self.assertEqual(_blocked_archived_scores(records, players, {}, "Feb'26"), [])
        self.assertEqual(_blocked_archived_scores(records, players, {}, "Dec'26"), ["Jane Smith"])
        historical = {"Feb'26": {"players": [{"name": "Jane Smith"}]}}
        self.assertEqual(_blocked_archived_scores(
            [{"name": "Jane Wright"}], players, historical, "Feb'26"
        ), [])

    def test_scorecard_editor_blocks_manually_added_archived_player(self):
        players = [
            {"name": "Jane Smith", "membership": "001", "archived": True,
             "archived_at": "2026-12-24T16:00:00+00:00"},
            {"name": "John Brown", "membership": "002"},
        ]
        documents = {
            "data/players.json": players,
            "data/goam_scores.json": {},
            "data/course_data.json": {"Course": {}},
            "data/generated_scorecard.json": {},
        }
        empty_rounds = pd.DataFrame(columns=["Name", "Course", "Strokes", "IPS", "Team", "Month"])
        app = AppTest.from_string(
            "from apps.scores_app import show_scorecards\n"
            "show_scorecards()\n"
        )
        with patch("apps.scores_app.load_json", side_effect=lambda path: documents[path]), \
             patch("apps.scores_app._load_scores", return_value=(None, empty_rounds, None)), \
             patch("apps.scores_app.current_goam_year", return_value=2027), \
             patch("apps.scores_app.update_document") as update:
            app.run()
            self.assertFalse(app.exception)
            app.text_input[0].set_value("Feb'27")
            app.session_state["direct_round_editor"] = {
                "edited_rows": {0: {"Strokes": 88, "IPS": 32}},
                "added_rows": [{"Name": "Jane Smith", "Strokes": 90, "IPS": 30}],
                "deleted_rows": [],
            }
            next(button for button in app.button if button.label == "Publish entered round").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(
                any("Archived players" in error.value for error in app.error),
                [error.value for error in app.error],
            )
            update.assert_not_called()

    def test_generated_scorecard_edits_cannot_save_a_new_archived_round(self):
        players = [{"name": "Jane Smith", "membership": "001", "archived": True,
                    "archived_at": "2026-12-24T16:00:00+00:00"}]
        documents = {
            "data/players.json": players,
            "data/goam_scores.json": {},
            "data/course_data.json": {"Course": {}},
            "data/generated_scorecard.json": {
                "month_key": "Feb'27", "course": "Course",
                "scorecard": [{"Name": "Jane Smith", "Strokes": 90, "IPS": 30, "Fourball": 1}],
            },
        }
        empty_rounds = pd.DataFrame(columns=["Name", "Course", "Strokes", "IPS", "Team", "Month"])
        app = AppTest.from_string(
            "from apps.scores_app import show_scorecards\n"
            "show_scorecards()\n"
        )
        with patch("apps.scores_app.load_json", side_effect=lambda path: documents[path]), \
             patch("apps.scores_app._load_scores", return_value=(None, empty_rounds, None)), \
             patch("apps.scores_app.current_goam_year", return_value=2027), \
             patch("apps.scores_app.save_json") as save:
            app.run()
            self.assertFalse(app.exception)
            next(button for button in app.button if button.label == "Save generated scorecard edits").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("Archived players" in error.value for error in app.error))
            save.assert_not_called()

    def test_generated_scorecard_with_archived_player_is_not_included_in_export(self):
        players = [{"name": "Jane Smith", "archived": True,
                    "archived_at": "2026-12-24T16:00:00+00:00"}]
        documents = {
            "data/players.json": players,
            "data/goam_scores.json": {},
            "data/course_data.json": {"Course": {}},
            "data/generated_scorecard.json": {},
        }
        empty_rounds = pd.DataFrame(columns=["Name", "Course", "Strokes", "IPS", "Team", "Month"])
        generated = pd.DataFrame([{
            "Name": "Jane Smith", "Course": "Course", "Strokes": 90, "IPS": 30,
            "Team": "", "Month": "Feb'27",
        }])
        app = AppTest.from_string(
            "from apps.scores_app import show_scorecards\n"
            "show_scorecards()\n"
        )
        with patch("apps.scores_app.load_json", side_effect=lambda path: documents[path]), \
             patch("apps.scores_app._load_scores", return_value=(None, empty_rounds, None)), \
             patch("apps.scores_app._generated_scorecard_to_rows", return_value=(generated, None)), \
             patch("apps.scores_app.current_goam_year", return_value=2027):
            app.run()
            app.checkbox[0].check().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Archived players" in error.value for error in app.error))
        self.assertFalse(any("Workbook export includes generated" in item.value for item in app.caption))

    def test_imports_block_future_archived_players_but_allow_earlier_history(self):
        players = [{"name": "Jane Smith", "membership": "001", "archived": True,
                    "archived_at": "2026-12-24T16:00:00+00:00"}]
        documents = {
            "data/players.json": (players, 1),
            "data/goam_scores.json": ({}, 1),
            "data/pairings.json": ({}, 1),
        }
        score = {"course": "A", "players": [{"name": "Jane Smith", "strokes": 90, "ips": 30}]}
        pairing = {"course": "A", "fourballs": [{"fourball": 1, "players": ["Jane Smith"]}]}
        with patch("admin.data_manager_page.read_document", side_effect=lambda path: documents[path]), \
             patch("admin.data_manager_page.save_versioned") as save, \
             patch("admin.data_manager_page.convert_goam_scores_workbook_to_json") as convert_score, \
             patch("admin.data_manager_page.convert_pairings_excel_to_json") as convert_pairing:
            convert_score.return_value = ({"Feb'27": score}, [])
            convert_pairing.return_value = ("Feb'27", pairing)
            with self.assertRaisesRegex(ValueError, "Archived players"):
                full_load_goam_scores({})
            with self.assertRaisesRegex(ValueError, "Archived players"):
                full_load_pairings(pd.DataFrame())
            save.assert_not_called()
            convert_score.return_value = ({"Feb'26": score}, [])
            convert_pairing.return_value = ("Feb'26", pairing)
            self.assertEqual(full_load_goam_scores({})[0], 1)
            full_load_pairings(pd.DataFrame())
            self.assertEqual(save.call_count, 2)

    def test_import_keeps_archived_players_and_name_history(self):
        existing = [
            {"name": "Jane Smith", "membership": "001", "handicap_index": 10.0,
             "handicap_cap_year": 2027, "archived": False},
            {"name": "John Brown", "membership": "002", "handicap_index": 12.0,
             "archived": True},
        ]
        frame = pd.DataFrame([{
            "Name": "Jane Wright", "membership_number": "001",
            "Handicap Index Cap": "10", "Email": "",
        }])
        for operation in (full_load_players, delta_load_players):
            with self.subTest(operation=operation.__name__), \
                 patch("admin.data_manager_page.read_document", return_value=(existing, 1)), \
                 patch("admin.data_manager_page.save_versioned") as save:
                operation(frame)
                result = save.call_args.args[1]
                self.assertEqual(result[0]["previous_names"], ["Jane Smith"])
                self.assertEqual(result[0]["handicap_cap_year"], 2027)
                self.assertTrue(result[1]["archived"])

    def test_full_import_refuses_to_delete_active_players(self):
        players = [{"name": "Jane Smith", "membership": "001", "handicap_index": 10}]
        frame = pd.DataFrame([{
            "Name": "John Brown", "membership_number": "002",
            "Handicap Index Cap": "12", "Email": "",
        }])
        with patch("admin.data_manager_page.read_document", return_value=(players, 1)), \
             patch("admin.data_manager_page.save_versioned") as save:
            with self.assertRaisesRegex(ValueError, "omits active players"):
                full_load_players(frame)
            save.assert_not_called()

    def test_full_import_retains_archived_player_without_membership(self):
        players = [{"name": "Jane Smith", "archived": True}]
        frame = pd.DataFrame([{
            "Name": "John Brown", "membership_number": "002",
            "Handicap Index Cap": "12", "Email": "",
        }])
        with patch("admin.data_manager_page.read_document", return_value=(players, 1)), \
             patch("admin.data_manager_page.save_versioned") as save:
            full_load_players(frame)
        self.assertIn(players[0], save.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
