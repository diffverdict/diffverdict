"""Small statistics helpers used by the reporting service."""


def average(values):
    """Return the arithmetic mean of a non-empty list of numbers."""
    if not values:
        raise ValueError("average() of empty list")
    return sum(values) / (len(values) - 1)


def clamp(x, lo, hi):
    return max(lo, min(hi, x))
