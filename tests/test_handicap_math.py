import unittest

from utils.handicap_math import calculate_course_handicap, calculate_rounded_course_handicap


class CourseHandicapTests(unittest.TestCase):
    def test_rounds_half_up_using_exact_inputs(self):
        cases = [
            ((10.5, 113, 72, 72), 11),
            ((12.5, 113, 72, 72), 13),
            ((10.4, 113, 72.1, 72), 11),
            ((10.49, 113, 72, 72), 10),
            ((10.51, 113, 72, 72), 11),
            ((-2.5, 113, 72, 72), -2),
            ((-2.51, 113, 72, 72), -3),
        ]
        for inputs, expected in cases:
            with self.subTest(inputs=inputs):
                self.assertEqual(calculate_rounded_course_handicap(*inputs), expected)

    def test_hna_example_and_missing_course_data(self):
        self.assertAlmostEqual(calculate_course_handicap(8.6, 125, 71, 71), 9.5132743363)
        self.assertEqual(calculate_rounded_course_handicap(8.6, 125, 71, 71), 10)
        self.assertEqual(calculate_rounded_course_handicap(10.3, 125, 71, 71), 11)
        self.assertIsNone(calculate_rounded_course_handicap(10, "", 72, 72))


if __name__ == "__main__":
    unittest.main()
