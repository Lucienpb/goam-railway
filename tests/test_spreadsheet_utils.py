import io
import unittest

from utils.spreadsheet_utils import read_uploaded_sheets, read_uploaded_table


class UploadedFile(io.BytesIO):
    def __init__(self, content, name):
        super().__init__(content)
        self.name = name


class SpreadsheetUploadTests(unittest.TestCase):
    def test_csv_read_preserves_membership_number_text(self):
        uploaded = UploadedFile(
            b"Membership,Cap\n001234,10\n",
            "players.csv",
        )

        frame = read_uploaded_table(uploaded)

        self.assertEqual(frame.loc[0, "Membership"], "001234")

    def test_csv_scores_are_returned_as_one_sheet(self):
        uploaded = UploadedFile(
            b"Month,Course,Name\nJan'26,Example,Player\n",
            "scores.csv",
        )

        sheets = read_uploaded_sheets(uploaded)

        self.assertEqual(list(sheets), ["Sheet1"])
        self.assertEqual(sheets["Sheet1"].loc[0, "Course"], "Example")

    def test_rejects_unsupported_upload_type(self):
        with self.assertRaisesRegex(ValueError, "csv or .xlsx"):
            read_uploaded_table(UploadedFile(b"data", "players.xls"))


if __name__ == "__main__":
    unittest.main()
