import io
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

from apps.handicap_lookup import _batch_columns, _batch_row, show_batch_lookup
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
    def test_requires_membership_and_cap_columns(self):
        with self.assertRaisesRegex(ValueError, "membership and cap"):
            _batch_columns(pd.DataFrame({"membership": ["1"]}))
        with self.assertRaisesRegex(ValueError, "no player rows"):
            _batch_columns(pd.DataFrame(columns=["Membership", "Cap"]))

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

    def test_batch_export_reports_failures_without_using_cap(self):
        uploaded = io.BytesIO()
        pd.DataFrame({"Membership": ["00123", "00456"], "Cap": [10, 12]}).to_excel(uploaded, index=False)
        uploaded.seek(0)
        ui = MagicMock()
        ui.text_input.side_effect = ["user", "password"]
        ui.file_uploader.return_value = uploaded
        ui.form_submit_button.return_value = True
        with patch("apps.handicap_lookup.st", ui), \
             patch("apps.handicap_lookup.handicap_session"), \
             patch("apps.handicap_lookup.lookup_handicap", side_effect=[("Jane", 0.0), HandicapLookupError("Search failed.")]):
            show_batch_lookup(None)
        output = pd.read_excel(io.BytesIO(ui.download_button.call_args.kwargs["data"]), dtype={"membership": str})
        self.assertEqual(output.loc[0, "membership"], "00123")
        self.assertEqual(output.loc[0, "final_index"], 0)
        self.assertTrue(pd.isna(output.loc[1, "final_index"]))
        self.assertEqual(output.loc[1, "status"], "Search failed.")
        ui.warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
