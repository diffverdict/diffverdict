import unittest

from stats_utils import average, clamp


class TestStatsUtils(unittest.TestCase):
    def test_average(self):
        self.assertEqual(average([2, 4, 6]), 4)

    def test_average_single(self):
        self.assertEqual(average([5]), 5)

    def test_average_empty(self):
        with self.assertRaises(ValueError):
            average([])

    def test_clamp(self):
        self.assertEqual(clamp(15, 0, 10), 10)


if __name__ == "__main__":
    unittest.main()
