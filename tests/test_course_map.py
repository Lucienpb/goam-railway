import unittest
from unittest.mock import patch

import pandas as pd

from admin.data_manager_page import (
    convert_course_excel_to_json,
    delta_load_course_data,
    full_load_course_data,
)
from apps.course_map import _course_score_summaries, build_course_markers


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
        documents = {
            "data/course_data.json": data,
            "data/players.json": [{"name": "Jane Smith", "membership": "001"}],
            "data/goam_scores.json": {},
        }
        with patch.object(course_map, "load_json", side_effect=lambda path: documents[path]), patch.object(
            course_map.st, "pydeck_chart", return_value=selection
        ):
            app = AppTest.from_string(
                "from apps.course_map import show_course_map\n"
                "show_course_map({'name': 'Jane Smith', 'hna_number': '001'})"
            ).run()

        self.assertFalse(app.exception)
        self.assertEqual([item.value for item in app.subheader], ["Example Golf Club"])

    def test_summaries_use_only_player_history_and_rank_metrics_independently(self):
        players = [
            {"name": "Jane Wright", "membership": "001", "previous_names": ["Jane Smith"]},
            {"name": "John Brown", "membership": "002"},
        ]
        scores = {
            "Feb'25": {"course": "Blue Valley Golf Country", "players": [
                {"name": "Jane Smith", "strokes": 90, "ips": 35},
                {"name": "John Brown", "strokes": 60, "ips": 50},
            ]},
            "Mar'25": {"course": "BlueValley", "players": [
                {"name": "Jane Wright", "strokes": 85, "ips": 30},
            ]},
            "Apr'26": {"course": "BlueValley", "players": [
                {"name": "Jane Wright", "strokes": 100, "ips": 40},
            ]},
            "May'26": {"course": "Other", "players": [
                {"name": "Jane Wright", "strokes": None, "ips": 33},
            ]},
            "Jun'26": {"course": "OTHER", "players": [
                {"name": "Jane Wright", "strokes": 100, "ips": None},
            ]},
        }
        summaries, invalid = _course_score_summaries(scores, players, players[0])
        self.assertEqual(invalid, 0)
        self.assertEqual(
            summaries["bluevalley"],
            "Best: 85 strokes / 40 IPS\n"
            "Worst: 100 strokes / 30 IPS\n"
            "Average: 91.7 strokes / 35.0 IPS\n"
            "Strokes and IPS ranked separately.",
        )
        self.assertEqual(
            summaries["other"],
            "Best: 100 strokes / 33 IPS\n"
            "Worst: 100 strokes / 33 IPS\n"
            "Average: 100.0 strokes / 33.0 IPS\n"
            "Strokes and IPS ranked separately.",
        )

    def test_ambiguous_names_and_invalid_values_are_not_counted(self):
        players = [
            {"name": "Jane Smith", "Nick1": "Jay"},
            {"name": "John Brown", "Nick1": "Jay"},
        ]
        scores = {
            "Feb'26": {"course": "Course", "players": [
                {"name": "Jay", "strokes": 60, "ips": 50},
                {"name": "Jane Smith", "strokes": "invalid", "ips": 30},
            ]},
        }
        summaries, invalid = _course_score_summaries(scores, players, players[0])
        self.assertEqual(invalid, 1)
        self.assertEqual(
            summaries["course"],
            "Best: N/A strokes / 30 IPS\n"
            "Worst: N/A strokes / 30 IPS\n"
            "Average: N/A strokes / 30.0 IPS\n"
            "Strokes and IPS ranked separately.",
        )

    def test_hover_contains_personal_stats_and_no_scores_message(self):
        from streamlit.testing.v1 import AppTest
        from apps import course_map

        documents = {
            "data/course_data.json": {
                "Blue Valley Golf Country": {"latitude": -33.9, "longitude": 18.4},
                "Other": {"latitude": -34.0, "longitude": 18.5},
            },
            "data/players.json": [{"name": "Jane Smith", "membership": "001"}],
            "data/goam_scores.json": {
                "Feb'26": {"course": "BlueValley", "players": [
                    {"name": "Jane Smith", "strokes": 90, "ips": 35},
                ]},
            },
        }
        with patch.object(course_map, "load_json", side_effect=lambda path: documents[path]), \
             patch.object(course_map.st, "pydeck_chart", return_value={}) as chart:
            app = AppTest.from_string(
                "from apps.course_map import show_course_map\n"
                "show_course_map({'name': 'Jane Smith', 'hna_number': '001'})"
            ).run()
        self.assertFalse(app.exception)
        deck = chart.call_args.args[0]
        self.assertEqual(deck._tooltip["text"], "{course}\n{score_summary}")
        markers = deck.layers[0].data
        self.assertIn("Best: 90 strokes / 35 IPS", markers[0]["score_summary"])
        self.assertEqual(markers[1]["score_summary"], "No recorded scores at this course.")

    def test_services_marker_links_historical_services_scores_without_matching_other_courses(self):
        from streamlit.testing.v1 import AppTest
        from apps import course_map

        documents = {
            "data/course_data.json": {
                "SERVICES GOLF CLUB": {"latitude": -25.8, "longitude": 28.1},
                "GLENCOE CORR SERVICES GC": {"latitude": -28.1, "longitude": 30.1},
            },
            "data/players.json": [{"name": "Jane Smith", "membership": "001"}],
            "data/goam_scores.json": {
                "Jun'25": {"course": "Services", "players": [
                    {"name": "Jane Smith", "strokes": 90, "ips": 35},
                ]},
                "Jun'26": {"course": "Services", "players": [
                    {"name": "Jane Smith", "strokes": 85, "ips": 38},
                ]},
            },
        }
        with patch.object(course_map, "load_json", side_effect=lambda path: documents[path]), \
             patch.object(course_map.st, "pydeck_chart", return_value={}) as chart:
            app = AppTest.from_string(
                "from apps.course_map import show_course_map\n"
                "show_course_map({'name': 'Jane Smith', 'hna_number': '001'})"
            ).run()
        self.assertFalse(app.exception)
        markers = chart.call_args.args[0].layers[0].data
        self.assertIn("Best: 85 strokes / 38 IPS", markers[0]["score_summary"])
        self.assertIn("Average: 87.5 strokes / 36.5 IPS", markers[0]["score_summary"])
        self.assertEqual(markers[1]["score_summary"], "No recorded scores at this course.")

    def test_pgc_links_pretoria_golf_club_not_pretoria_country_club(self):
        from streamlit.testing.v1 import AppTest
        from apps import course_map

        documents = {
            "data/course_data.json": {
                "PRETORIA GOLF CLUB": {"latitude": -25.8, "longitude": 28.1},
                "PRETORIA COUNTRY CLUB": {"latitude": -25.8, "longitude": 28.2},
            },
            "data/players.json": [{"name": "Jane Smith"}],
            "data/goam_scores.json": {
                "Jun'26": {"course": "PGC", "players": [
                    {"name": "Jane Smith", "strokes": 90, "ips": 35},
                ]},
            },
        }
        with patch.object(course_map, "load_json", side_effect=lambda path: documents[path]), \
             patch.object(course_map.st, "pydeck_chart", return_value={}) as chart:
            app = AppTest.from_string(
                "from apps.course_map import show_course_map\n"
                "show_course_map({'name': 'Jane Smith'})"
            ).run()
        self.assertFalse(app.exception)
        markers = chart.call_args.args[0].layers[0].data
        self.assertIn("Best: 90 strokes / 35 IPS", markers[0]["score_summary"])
        self.assertEqual(markers[1]["score_summary"], "No recorded scores at this course.")

    def test_ambiguous_course_names_are_not_linked_automatically(self):
        from streamlit.testing.v1 import AppTest
        from apps import course_map

        documents = {
            "data/course_data.json": {
                "Example Golf Club": {"latitude": -25.8, "longitude": 28.1},
                "Example Country Club": {"latitude": -28.1, "longitude": 30.1},
            },
            "data/players.json": [{"name": "Jane Smith"}],
            "data/goam_scores.json": {
                "Jun'26": {"course": "Example", "players": [
                    {"name": "Jane Smith", "strokes": 90, "ips": 35},
                ]},
            },
        }
        with patch.object(course_map, "load_json", side_effect=lambda path: documents[path]), \
             patch.object(course_map.st, "pydeck_chart", return_value={}) as chart:
            app = AppTest.from_string(
                "from apps.course_map import show_course_map\n"
                "show_course_map({'name': 'Jane Smith'})"
            ).run()
        self.assertFalse(app.exception)
        self.assertTrue(any("course names are ambiguous" in warning.value for warning in app.warning))
        markers = chart.call_args.args[0].layers[0].data
        self.assertEqual([marker["score_summary"] for marker in markers],
                         ["Course name is ambiguous.", "Course name is ambiguous."])

    def test_unlinked_account_never_shows_another_players_scores(self):
        from streamlit.testing.v1 import AppTest
        from apps import course_map

        documents = {
            "data/course_data.json": {"Course": {"latitude": -33.9, "longitude": 18.4}},
            "data/players.json": [
                {"name": "Jane Smith", "membership": "001"},
                {"name": "John Brown", "membership": "002"},
            ],
        }
        with patch.object(course_map, "load_json", side_effect=lambda path: documents[path]) as load, \
             patch.object(course_map.st, "pydeck_chart", return_value={}) as chart:
            app = AppTest.from_string(
                "from apps.course_map import show_course_map\n"
                "show_course_map({'name': 'Jane Smith', 'hna_number': '002'})"
            ).run()
        self.assertFalse(app.exception)
        self.assertTrue(any("No unique player" in warning.value for warning in app.warning))
        self.assertEqual(chart.call_args.args[0].layers[0].data[0]["score_summary"],
                         "Player account could not be linked.")
        self.assertNotIn("data/goam_scores.json", [call.args[0] for call in load.call_args_list])

    def test_map_remains_available_when_player_data_is_invalid(self):
        from streamlit.testing.v1 import AppTest
        from apps import course_map

        documents = {
            "data/course_data.json": {"Course": {"latitude": -33.9, "longitude": 18.4}},
            "data/players.json": {},
        }
        with patch.object(course_map, "load_json", side_effect=lambda path: documents[path]), \
             patch.object(course_map.st, "pydeck_chart", return_value={}) as chart:
            app = AppTest.from_string(
                "from apps.course_map import show_course_map\n"
                "show_course_map({'name': 'Jane Smith'})"
            ).run()
        self.assertFalse(app.exception)
        self.assertTrue(any("Player data is unavailable" in error.value for error in app.error))
        self.assertEqual(chart.call_args.args[0].layers[0].data[0]["score_summary"],
                         "Score statistics are unavailable.")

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
