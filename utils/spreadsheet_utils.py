"""Read uploaded Excel and CSV files without losing text identifiers."""

from pathlib import Path

import pandas as pd


def _upload_extension(uploaded):
    extension = Path(getattr(uploaded, "name", "")).suffix.lower()
    if extension not in {".csv", ".xlsx"}:
        raise ValueError("Upload a .csv or .xlsx file.")
    return extension


def read_uploaded_table(uploaded):
    extension = _upload_extension(uploaded)
    if extension == ".csv":
        return pd.read_csv(uploaded, dtype=str, encoding="utf-8-sig")
    return pd.read_excel(uploaded, dtype=str)


def read_uploaded_sheets(uploaded):
    extension = _upload_extension(uploaded)
    if extension == ".csv":
        return {"Sheet1": read_uploaded_table(uploaded)}
    return pd.read_excel(uploaded, sheet_name=None, dtype=str)
