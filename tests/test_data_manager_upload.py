import unittest
from unittest.mock import patch

import pandas as pd

from admin.data_manager_page import (
    convert_course_excel_to_json,
    convert_goam_scores_workbook_to_json,
    convert_players_excel_to_json,
    _validate_scores_csv,
)


class DataManagerUploadTests(unittest.TestCase):
    def test_course_upload_retains_original_columns_with_tee(self):
        frame = pd.DataFrame([{
            "Course Name": "Example",
            "Tee Name": "Blue",
            "Slope Rating": "120",
            "Course Rating": "71.2",
            "Par": "72",
            "Facility Code": "E-01",
        }])

        course = convert_course_excel_to_json(frame)["Example"]

        self.assertEqual(course["tees"]["Blue"]["slope"], 120.0)
        self.assertEqual(
            course["tees"]["Blue"]["source_fields"]["Facility Code"], "E-01"
        )

    def test_player_upload_retains_extra_columns_but_not_credentials(self):
        frame = pd.DataFrame([{
            "Name": "Example Player",
            "membership_number": "00123",
            "Handicap Index Cap": "10",
            "Email": "example@example.test",
            "Division": "A",
            "HNA Password": "not stored",
        }])

        player = convert_players_excel_to_json(frame)[0]

        self.assertEqual(player["membership"], "00123")
        self.assertEqual(player["source_fields"]["Division"], "A")
        self.assertNotIn("HNA Password", player["source_fields"])

    @patch("admin.data_manager_page._load_valid_course_names", return_value=["Example"])
    def test_csv_style_score_table_uses_month_and_course_columns(self, _courses):
        frame = pd.DataFrame([{
            "Month": "Jan'26",
            "Course": "Example",
            "Name": "Example Player",
            "Strokes": "90",
            "IPS": "30",
            "Extra Stat": "kept",
        }])

        _validate_scores_csv(frame)
        scores, skipped = convert_goam_scores_workbook_to_json({"Sheet1": frame})

        self.assertEqual(skipped, [])
        self.assertEqual(scores["Jan'26"]["course"], "Example")
        self.assertEqual(
            scores["Jan'26"]["players"][0]["source_fields"]["Extra Stat"], "kept"
        )

    def test_scores_csv_rejects_multiple_months_in_one_file(self):
        frame = pd.DataFrame({
            "Month": ["Jan'26", "Feb'26"],
            "Course": ["Example", "Example"],
        })

        with self.assertRaisesRegex(ValueError, "exactly one"):
            _validate_scores_csv(frame)


if __name__ == "__main__":
    unittest.main()
