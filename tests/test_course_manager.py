import unittest
from unittest.mock import patch

import pandas as pd

from admin.course_manager_page import build_course_record
from admin.data_manager_page import full_load_course_data
from utils.handicap_calculator import _flatten_course_json


class CourseManagerTests(unittest.TestCase):
    def test_edit_form_saves_updated_coordinates(self):
        from streamlit.testing.v1 import AppTest

        existing = {
            "Course": {
                "latitude": -33.9,
                "longitude": 18.4,
                "tees": {"Blue": {"slope": 120, "rating": 71.2, "par": 72}},
            }
        }
        with patch(
            "admin.course_manager_page.read_document", return_value=(existing, 1)
        ), patch("admin.course_manager_page.save_versioned") as save:
            app = AppTest.from_string(
                "from admin.course_manager_page import show_course_manager_page\n"
                "show_course_manager_page()"
            ).run()
            app.radio[0].set_value("Edit course").run()
            app.text_input[1].set_value("-34.1")
            app.text_input[2].set_value("18.5")
            app.button[0].click().run()

        self.assertFalse(app.exception)
        saved = save.call_args.args[1]["Course"]
        self.assertEqual(saved["latitude"], -34.1)
        self.assertEqual(saved["longitude"], 18.5)

    def test_archive_action_preserves_the_course_record(self):
        from streamlit.testing.v1 import AppTest

        existing = {
            "Course": {
                "latitude": -33.9,
                "longitude": 18.4,
                "tees": {"Blue": {"slope": 120, "rating": 71.2, "par": 72}},
            }
        }
        with patch(
            "admin.course_manager_page.read_document", return_value=(existing, 1)
        ), patch("admin.course_manager_page.save_versioned") as save:
            app = AppTest.from_string(
                "from admin.course_manager_page import show_course_manager_page\n"
                "show_course_manager_page()"
            ).run()
            app.radio[0].set_value("Archive course").run()
            app.checkbox[0].check().run()
            app.button[0].click().run()

        self.assertFalse(app.exception)
        saved = save.call_args.args[1]
        self.assertTrue(saved["Course"]["archived"])
        self.assertEqual(saved["Course"]["tees"], existing["Course"]["tees"])

    def test_course_manager_page_renders_empty_catalog(self):
        from streamlit.testing.v1 import AppTest

        with patch("admin.course_manager_page.read_document", return_value=(None, None)):
            app = AppTest.from_string(
                "from admin.course_manager_page import show_course_manager_page\n"
                "show_course_manager_page()"
            ).run()

        self.assertFalse(app.exception)

    def test_build_course_record_validates_and_preserves_existing_metadata(self):
        tees = pd.DataFrame([{
            "Tee": "Blue",
            "Slope": 120,
            "Rating": 71.2,
            "Par": 72,
        }])
        existing = {
            "archived": True,
            "website": "https://example.test",
            "latitude": -33.9,
            "longitude": 18.4,
        }

        name, record = build_course_record(
            " Example Golf Club ", "", "", tees, existing=existing
        )

        self.assertEqual(name, "Example Golf Club")
        self.assertEqual(record["tees"]["Blue"], {
            "slope": 120.0,
            "rating": 71.2,
            "par": 72,
        })
        self.assertTrue(record["archived"])
        self.assertEqual(record["website"], "https://example.test")
        self.assertNotIn("latitude", record)
        self.assertNotIn("longitude", record)

    def test_build_course_record_requires_complete_coordinates_and_unique_tees(self):
        tee = pd.DataFrame([{"Tee": "Blue", "Slope": 120, "Rating": 71.2, "Par": 72}])
        with self.assertRaisesRegex(ValueError, "both Latitude and Longitude"):
            build_course_record("Course", -33.9, "", tee)

        duplicate_tees = pd.concat([tee, tee], ignore_index=True)
        with self.assertRaisesRegex(ValueError, "Tee names must be unique"):
            build_course_record("Course", "", "", duplicate_tees)

    def test_archived_courses_are_hidden_from_handicap_selectors(self):
        course_data = {
            "Active": {
                "tees": {"Blue": {"slope": 120, "rating": 71.2, "par": 72}},
            },
            "Archived": {
                "archived": True,
                "tees": {"Blue": {"slope": 120, "rating": 71.2, "par": 72}},
            },
        }

        frame = _flatten_course_json(course_data)

        self.assertEqual(frame["Course Name"].tolist(), ["Active"])

    def test_full_workbook_load_preserves_archived_courses(self):
        existing = {
            "Archived Course": {
                "archived": True,
                "latitude": -33.9,
                "longitude": 18.4,
                "tees": {"Blue": {"slope": 120, "rating": 71.2, "par": 72}},
            }
        }
        incoming = pd.DataFrame({
            "Course Name": ["Current Course"],
            "Tee Name": ["Blue"],
            "Slope Rating": [120],
            "Course Rating": [71.2],
            "Par": [72],
        })
        with patch(
            "admin.data_manager_page.read_document", return_value=(existing, 4)
        ), patch("admin.data_manager_page.save_versioned") as save:
            full_load_course_data(incoming)

        saved = save.call_args.args[1]
        self.assertTrue(saved["Archived Course"]["archived"])
        self.assertEqual(saved["Archived Course"]["latitude"], -33.9)
        self.assertIn("Current Course", saved)


if __name__ == "__main__":
    unittest.main()
