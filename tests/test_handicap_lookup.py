import io
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd
from openpyxl import load_workbook

from apps.handicap_lookup import (
    _batch_columns,
    _batch_row,
    _course_handicap,
    _spreadsheet_rows,
    show_batch_lookup,
    show_single_lookup,
)
from utils.handicap_scraper import HandicapLookupError, lookup_handicap


def search_page(records):
    page = MagicMock()
    page.expect_response.return_value.__enter__.return_value.value.ok = True
    page.expect_response.return_value.__enter__.return_value.value.url = "https://www.handicaps.co.za/api/member/FindPotentialFriends?clubId="
    page.expect_response.return_value.__enter__.return_value.value.json.return_value = {
        "Records": records,
        "IsError": False,
    }
    page.locator.return_value.is_visible.return_value = False
    return page


class HandicapScraperTests(unittest.TestCase):
    def test_extracts_zero_and_pending_indexes(self):
        for value, expected in (("0.0", 0.0), ("Pending", None)):
            with self.subTest(value=value):
                page = search_page([{"Name": "Smith, Jane", "HandicapIndexText": value}])
                self.assertEqual(lookup_handicap(page, "123456"), ("Jane Smith", expected))

    def test_rejects_missing_or_ambiguous_results(self):
        for records, message in (([], "No player"), ([{}, {}], "multiple players")):
            with self.subTest(records=records):
                with self.assertRaisesRegex(HandicapLookupError, message):
                    lookup_handicap(search_page(records), "123456")

    def test_retries_without_club_without_changing_session_filter(self):
        page = search_page([])
        page.expect_response.return_value.__enter__.return_value.value.url = (
            "https://www.handicaps.co.za/api/member/FindPotentialFriends?clubId=123&searchName=123456"
        )
        response = page.context.request.get.return_value
        response.ok = True
        response.json.return_value = {
            "Records": [{"Name": "Smith, Jane", "HandicapIndexText": "4"}],
            "IsError": False,
        }
        self.assertEqual(lookup_handicap(page, "123456"), ("Jane Smith", 4.0))
        url = page.context.request.get.call_args.args[0]
        self.assertIn("clubId=&", url)

    def test_repeated_search_waits_for_hna_debounce(self):
        page = search_page([{"Name": "Jane", "HandicapIndexText": "4"}])
        page.locator.return_value.input_value.return_value = "123456"
        self.assertEqual(lookup_handicap(page, "123456"), ("Jane", 4.0))
        page.wait_for_timeout.assert_called_once_with(2200)

    def test_rejects_website_errors_and_invalid_index(self):
        page = search_page([])
        page.expect_response.return_value.__enter__.return_value.value.json.return_value["IsError"] = True
        with self.assertRaisesRegex(HandicapLookupError, "reported an error"):
            lookup_handicap(page, "123456")
        with self.assertRaisesRegex(HandicapLookupError, "invalid handicap"):
            lookup_handicap(search_page([{"Name": "Jane", "HandicapIndexText": "NaN"}]), "123456")


class BatchLookupTests(unittest.TestCase):
    def test_single_lookup_uses_confirmed_cap_or_blocks_calculation(self):
        tee = {"Slope Rating": 113, "Course Rating": 72, "Par": 72}
        for cap_year, expected in ((2027, 10), (2026, None)):
            with self.subTest(cap_year=cap_year):
                ui = MagicMock()
                ui.text_input.side_effect = ["user", "password", "001"]
                ui.form_submit_button.return_value = True
                players = [{
                    "membership": "001", "handicap_index": 10.0,
                    "handicap_cap_year": cap_year,
                }]
                with patch("apps.handicap_lookup.st", ui), \
                     patch("apps.handicap_lookup._course_tee", return_value=tee), \
                     patch("apps.handicap_lookup.current_goam_year", return_value=2027), \
                     patch("apps.handicap_lookup.read_document", return_value=(players, 1)), \
                     patch("apps.handicap_lookup.handicap_session"), \
                     patch("apps.handicap_lookup.lookup_handicap", return_value=("Jane", 14.0)):
                    show_single_lookup(None)
                if expected is None:
                    ui.metric.assert_not_called()
                    ui.warning.assert_called_once()
                else:
                    ui.metric.assert_called_once_with("Course Handicap", expected)

    def test_course_handicap_rounds_half_up(self):
        tee = {"Slope Rating": 113, "Course Rating": 72.1, "Par": 72}
        self.assertEqual(_course_handicap(10.4, tee), 11)
        with patch("apps.handicap_lookup.lookup_handicap", return_value=("Jane", 10.4)):
            self.assertEqual(_batch_row(None, "123", "20", "", tee)["course_handicap"], 11)

    def test_requires_membership_and_cap_columns(self):
        with self.assertRaisesRegex(ValueError, "membership and cap"):
            _batch_columns(pd.DataFrame({"membership": ["1"]}))
        with self.assertRaisesRegex(ValueError, "no player rows"):
            _batch_columns(pd.DataFrame(columns=["Membership", "Cap"]))
        self.assertEqual(
            _batch_columns(pd.DataFrame({"Membership": ["1"]}), require_cap=False),
            ("Membership", None, None),
        )

    def test_caps_results_including_zero(self):
        with patch("apps.handicap_lookup.lookup_handicap", return_value=("Jane", 0.0)):
            result = _batch_row(None, "00123", "10", "", None)
        self.assertEqual(result["membership"], "00123")
        self.assertEqual(result["final_index"], 0.0)
        self.assertEqual(result["status"], "OK")

    def test_failed_or_pending_lookup_does_not_silently_use_cap(self):
        for outcome in (HandicapLookupError("Search failed."), ("Jane", None)):
            with self.subTest(outcome=outcome):
                with patch("apps.handicap_lookup.lookup_handicap") as lookup:
                    if isinstance(outcome, Exception):
                        lookup.side_effect = outcome
                    else:
                        lookup.return_value = outcome
                    result = _batch_row(None, "123", "10", "Fallback", None)
                self.assertIsNone(result["final_index"])
                self.assertNotEqual(result["status"], "OK")

    def test_invalid_cap_does_not_query_hna(self):
        with patch("apps.handicap_lookup.lookup_handicap") as lookup:
            result = _batch_row(None, "123", None, "", None)
        lookup.assert_not_called()
        self.assertEqual(result["status"], "Invalid or missing cap.")

    def test_batch_spreadsheet_rows_exclude_credential_columns(self):
        frame = pd.DataFrame({
            "Membership": ["00123"],
            "Cap": ["10"],
            "Name": ["Jane"],
            "Club": ["GOAM"],
            "HNA Password": ["must not persist"],
        })

        rows = _spreadsheet_rows(frame)

        self.assertEqual(rows, [{
            "Membership": "00123",
            "Cap": "10",
            "Name": "Jane",
            "Club": "GOAM",
        }])

    @patch("apps.handicap_lookup.current_goam_year", return_value=2026)
    def test_batch_export_persists_spreadsheet_and_results(self, _year):
        frame = pd.DataFrame({
            "Membership": ["00123", "00456"],
            "Cap": [10, 12],
            "Division": ["A", "B"],
            "HNA Password": ["must not persist", "must not persist"],
        })
        uploaded = io.BytesIO(b"spreadsheet")
        ui = MagicMock()
        ui.text_input.side_effect = ["user", "password"]
        ui.file_uploader.return_value = uploaded
        ui.form_submit_button.return_value = True
        with patch("apps.handicap_lookup.st", ui), \
             patch("apps.handicap_lookup.read_uploaded_table", return_value=frame), \
             patch("apps.handicap_lookup.handicap_session"), \
             patch("apps.handicap_lookup.lookup_handicap", side_effect=[("Jane", 0.0), HandicapLookupError("Search failed.")]), \
             patch("apps.handicap_lookup.create_handicap_lookup_run", return_value=42) as create_run, \
             patch("apps.handicap_lookup.complete_handicap_lookup_run") as complete_run:
            show_batch_lookup(None)

        source_rows = create_run.call_args.args[0]
        self.assertEqual(source_rows[0]["Membership"], "00123")
        self.assertEqual(source_rows[0]["Division"], "A")
        self.assertNotIn("HNA Password", source_rows[0])
        self.assertNotIn("password", str(source_rows).lower())
        self.assertEqual(complete_run.call_args.args[0], 42)
        self.assertEqual(complete_run.call_args.args[2], "completed")
        stored_results = complete_run.call_args.args[1]
        self.assertEqual(stored_results[0]["membership"], "00123")
        self.assertEqual(stored_results[0]["handicap_index_scraped"], 0.0)
        self.assertEqual(stored_results[1]["status"], "Search failed.")

        output_file = io.BytesIO(ui.download_button.call_args.kwargs["data"])
        sheet = load_workbook(output_file, read_only=True, data_only=True).active
        rows = list(sheet.values)
        columns = {name: index for index, name in enumerate(rows[0])}
        self.assertEqual(rows[1][columns["membership"]], "00123")
        self.assertEqual(rows[1][columns["final_index"]], 0)
        self.assertIsNone(rows[2][columns["final_index"]])
        self.assertEqual(rows[2][columns["status"]], "Search failed.")
        ui.warning.assert_called_once()

    @patch("apps.handicap_lookup.current_goam_year", return_value=2026)
    def test_batch_lookup_failure_is_retained_in_history(self, _year):
        uploaded = io.BytesIO(b"spreadsheet")
        frame = pd.DataFrame({"Membership": ["00123"], "Cap": [10]})
        ui = MagicMock()
        ui.text_input.side_effect = ["user", "password"]
        ui.file_uploader.return_value = uploaded
        ui.form_submit_button.return_value = True
        with patch("apps.handicap_lookup.st", ui), \
             patch("apps.handicap_lookup.read_uploaded_table", return_value=frame), \
             patch("apps.handicap_lookup.create_handicap_lookup_run", return_value=42), \
             patch("apps.handicap_lookup.complete_handicap_lookup_run") as complete_run, \
             patch("apps.handicap_lookup.handicap_session", side_effect=HandicapLookupError("Login failed.")):
            show_batch_lookup(None)

        complete_run.assert_called_once_with(42, [], "failed")
        ui.error.assert_called_once_with("Login failed.")

    def test_batch_uses_confirmed_current_year_cap_and_blocks_missing(self):
        frame = pd.DataFrame({"Membership": ["001", "002"], "Cap": [50, 50]})
        players = [
            {"name": "Jane", "membership": "001", "handicap_index": 10, "handicap_cap_year": 2027},
            {"name": "John", "membership": "002", "handicap_index": 12, "handicap_cap_year": 2026},
        ]
        ui = MagicMock()
        ui.text_input.side_effect = ["user", "password"]
        ui.file_uploader.return_value = io.BytesIO(b"spreadsheet")
        ui.form_submit_button.return_value = True
        with patch("apps.handicap_lookup.st", ui), \
             patch("apps.handicap_lookup.current_goam_year", return_value=2027), \
             patch("apps.handicap_lookup.read_uploaded_table", return_value=frame), \
             patch("apps.handicap_lookup.read_document", return_value=(players, 1)), \
             patch("apps.handicap_lookup.handicap_session"), \
             patch("apps.handicap_lookup.lookup_handicap", return_value=("Jane", 14.0)) as lookup, \
             patch("apps.handicap_lookup.create_handicap_lookup_run", return_value=42), \
             patch("apps.handicap_lookup.complete_handicap_lookup_run") as complete:
            show_batch_lookup(None)
        results = complete.call_args.args[1]
        self.assertEqual(results[0]["cap"], 10)
        self.assertEqual(results[0]["final_index"], 10)
        self.assertIsNone(results[1]["final_index"])
        self.assertIn("confirmed 2027 cap", results[1]["status"])
        lookup.assert_called_once()

    def test_batch_discards_results_when_player_caps_change_during_lookup(self):
        frame = pd.DataFrame({"Membership": ["001"]})
        players = [{"membership": "001", "handicap_index": 10, "handicap_cap_year": 2027}]
        ui = MagicMock()
        ui.text_input.side_effect = ["user", "password"]
        ui.file_uploader.return_value = io.BytesIO(b"spreadsheet")
        ui.form_submit_button.return_value = True
        with patch("apps.handicap_lookup.st", ui), \
             patch("apps.handicap_lookup.current_goam_year", return_value=2027), \
             patch("apps.handicap_lookup.read_uploaded_table", return_value=frame), \
             patch("apps.handicap_lookup.read_document", side_effect=[(players, 1), (players, 2)]), \
             patch("apps.handicap_lookup.handicap_session"), \
             patch("apps.handicap_lookup.lookup_handicap", return_value=("Jane", 14.0)), \
             patch("apps.handicap_lookup.create_handicap_lookup_run", return_value=42), \
             patch("apps.handicap_lookup.complete_handicap_lookup_run") as complete:
            show_batch_lookup(None)
        self.assertEqual(complete.call_args.args[2], "failed")
        ui.error.assert_called_once()
        ui.download_button.assert_not_called()


if __name__ == "__main__":
    unittest.main()
