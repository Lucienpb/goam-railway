from fractions import Fraction
from math import floor


def _course_handicap(handicap_index, slope_rating, course_rating, par):
    try:
        index, slope, rating, par_value = (
            Fraction(str(value))
            for value in (handicap_index, slope_rating, course_rating, par)
        )
        return index * slope / 113 + rating - par_value
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None


def calculate_course_handicap(handicap_index, slope_rating, course_rating, par):
    value = _course_handicap(handicap_index, slope_rating, course_rating, par)
    return float(value) if value is not None else None


def calculate_rounded_course_handicap(handicap_index, slope_rating, course_rating, par):
    value = _course_handicap(handicap_index, slope_rating, course_rating, par)
    return floor(value + Fraction(1, 2)) if value is not None else None
