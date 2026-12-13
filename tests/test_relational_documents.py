import unittest

from utils.relational_documents import read_relational_document, write_relational_document


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class RecordingConnection:
    def __init__(self):
        self.calls = []

    def execute(self, statement, params=None):
        self.calls.append((statement, params))
        return Result([])


class CourseConnection:
    def execute(self, statement, params=None):
        if "FROM goam_courses" in statement:
            return Result([
                ("Example", -33.9, 18.4, False, {"latitude": 1.0})
            ])
        if "FROM goam_course_tees" in statement:
            return Result([
                ("Example", "Blue", 120.0, 71.2, 72, {
                    "slope": 1,
                    "rating": 1.0,
                    "par": 1,
                })
            ])
        raise AssertionError(f"Unexpected query: {statement}")


class RelationalDocumentTests(unittest.TestCase):
    def test_course_data_is_written_to_course_and_tee_tables(self):
        connection = RecordingConnection()
        document = {
            "Example": {
                "latitude": -33.9,
                "longitude": 18.4,
                "tees": {"Blue": {"slope": 120, "rating": 71.2, "par": 72}},
            }
        }

        write_relational_document(connection, "data/course_data.json", document)

        statements = [statement for statement, _ in connection.calls]
        self.assertIn("DELETE FROM goam_courses", statements)
        self.assertTrue(any("INSERT INTO goam_courses" in sql for sql in statements))
        self.assertTrue(any("INSERT INTO goam_course_tees" in sql for sql in statements))
        self.assertFalse(any("INSERT INTO goam_documents" in sql for sql in statements))

    def test_player_data_is_written_as_individual_rows(self):
        connection = RecordingConnection()

        write_relational_document(
            connection,
            "data/players.json",
            [{
                "membership": "00123",
                "name": "Example Player",
                "team": "A",
                "source_fields": {"Division": "A"},
            }],
        )

        insert = next(
            params
            for statement, params in connection.calls
            if "INSERT INTO goam_players" in statement
        )
        self.assertEqual(insert[1], "00123")
        self.assertEqual(insert[2], "Example Player")
        self.assertEqual(insert[-1].obj["source_fields"]["Division"], "A")

    def test_course_data_reads_from_relational_course_and_tee_rows(self):
        result = read_relational_document(
            CourseConnection(), "data/course_data.json"
        )

        self.assertEqual(result["Example"]["latitude"], -33.9)
        self.assertEqual(
            result["Example"]["tees"]["Blue"],
            {"slope": 120, "rating": 71.2, "par": 72},
        )


if __name__ == "__main__":
    unittest.main()
