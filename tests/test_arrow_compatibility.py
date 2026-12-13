import io
import unittest

import pandas as pd
import pyarrow as pa
from streamlit.elements.arrow import dataframe_util


class ArrowCompatibilityTests(unittest.TestCase):
    def test_streamlit_serializes_pandas_frames(self):
        serialized = dataframe_util.convert_pandas_df_to_arrow_bytes(
            pd.DataFrame({"score": [1, 2]})
        )
        table = pa.ipc.open_stream(io.BytesIO(serialized)).read_all()

        self.assertEqual(table.num_rows, 2)
        self.assertEqual(table.column_names, ["score"])
