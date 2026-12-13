import unittest
from unittest.mock import patch

import pandas as pd

from admin.data_manager_page import (
    convert_course_excel_to_json,
    delta_load_course_data,
    full_load_course_data,
)
from apps.course_map import build_course_markers


def course_rows(latitude=None, longitude=None):
    data = {
        "Course Name": ["Example Golf Club"],
        "Tee Name": ["Blue"],
        "Slope Rating": [120],
        "Course Rating": [71.2],
        "Par": [72],
    }
    if latitude is not None:
        data["Latitude"] = [latitude]
    if longitude is not None:
        data["Longitude"] = [longitude]
    return pd.DataFrame(data)


class CourseMapTests(unittest.TestCase):
    def test_course_coordinates_are_optional_and_saved_with_course(self):
        with_coordinates = convert_course_excel_to_json(course_rows(-33.9, 18.4))
        self.assertEqual(with_coordinates["Example Golf Club"]["latitude"], -33.9)
        self.assertEqual(with_coordinates["Example Golf Club"]["longitude"], 18.4)
        self.assertNotIn(
            "latitude",
            convert_course_excel_to_json(course_rows())["Example Golf Club"],
        )

    def test_course_coordinates_must_be_a_valid_pair(self):
        with self.assertRaisesRegex(ValueError, "both Latitude and Longitude"):
            convert_course_excel_to_json(course_rows(-33.9))
        with self.assertRaisesRegex(ValueError, "between -90 and 90"):
            convert_course_excel_to_json(course_rows(91, 18.4))

    def test_course_coordinates_must_match_across_tee_rows(self):
        data = {
            "Course Name": ["Example Golf Club", "Example Golf Club"],
            "Tee Name": ["Blue", "White"],
            "Slope Rating": [120, 118],
            "Course Rating": [71.2, 69.5],
            "Par": [72, 72],
            "Latitude": [-33.9, -34.0],
            "Longitude": [18.4, 18.4],
        }
        with self.assertRaisesRegex(ValueError, "must match across all tee rows"):
            convert_course_excel_to_json(pd.DataFrame(data))

    def test_course_marker_builder_counts_missing_and_invalid_locations(self):
        courses = {
            "Located": {"latitude": -33.9, "longitude": 18.4},
            "No coordinates": {"tees": {}},
            "Invalid": {"latitude": 95, "longitude": 18.4},
            "Archived": {"archived": True},
        }
        markers, missing, invalid = build_course_markers(courses)

        self.assertEqual(markers, [{
            "course": "Located",
            "latitude": -33.9,
            "longitude": 18.4,
        }])
        self.assertEqual(missing, 1)
        self.assertEqual(invalid, 1)

    def test_selecting_a_marker_displays_course_tee_details(self):
        from streamlit.testing.v1 import AppTest
        from apps import course_map

        data = {
            "Example Golf Club": {
                "latitude": -33.9,
                "longitude": 18.4,
                "tees": {"Blue": {"slope": 120, "rating": 71.2, "par": 72}},
            }
        }
        selection = {
            "selection": {
                "objects": {"course-markers": [{"course": "Example Golf Club"}]}
            }
        }
        with patch.object(course_map, "load_json", return_value=data), patch.object(
            course_map.st, "pydeck_chart", return_value=selection
        ):
            app = AppTest.from_string(
                "from apps.course_map import show_course_map\nshow_course_map()"
            ).run()

        self.assertFalse(app.exception)
        self.assertEqual([item.value for item in app.subheader], ["Example Golf Club"])

    def test_full_reload_preserves_existing_course_locations(self):
        existing = {
            "Example Golf Club": {
                "latitude": -33.9,
                "longitude": 18.4,
                "tees": {},
            }
        }
        with patch(
            "admin.data_manager_page.read_document", return_value=(existing, 4)
        ), patch("admin.data_manager_page.save_versioned") as save:
            full_load_course_data(course_rows())

        saved = save.call_args.args[1]["Example Golf Club"]
        self.assertEqual(saved["latitude"], -33.9)
        self.assertEqual(saved["longitude"], 18.4)

    def test_delta_load_preserves_existing_course_locations(self):
        existing = {
            "Example Golf Club": {
                "latitude": -33.9,
                "longitude": 18.4,
                "tees": {},
            }
        }
        with patch(
            "admin.data_manager_page.read_document", return_value=(existing, 4)
        ), patch("admin.data_manager_page.save_versioned") as save:
            delta_load_course_data(course_rows())

        saved = save.call_args.args[1]["Example Golf Club"]
        self.assertEqual(saved["latitude"], -33.9)
        self.assertEqual(saved["longitude"], 18.4)
