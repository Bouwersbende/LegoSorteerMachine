"""Per-part quota routing (sort-by-bag) in JsonSortingProfile.

part_to_category entries may carry an ordered list of {category_id,
max_count} tiers instead of a bare category string: the first max_count
already-distributed pieces of that part+color go to the first tier's
category, the next max_count to the second tier, and so on. Overflow past
every tier falls back to default_category_id. See sorting_profile.py.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from sorting_profile import JsonSortingProfile


def _profile(data: dict) -> JsonSortingProfile:
    # Bypass __init__ (which reads a file off gc.sorting_profile_path) — the
    # parsing/resolution logic under test doesn't touch self._gc at all.
    profile = JsonSortingProfile.__new__(JsonSortingProfile)
    profile.part_to_category = {}
    profile.part_quotas = {}
    profile.default_category_id = "misc"
    profile._loadRuntimeSortingProfile(data)
    return profile


class PlainCategoryMappingTests(unittest.TestCase):
    def test_plain_string_mapping_is_unaffected(self) -> None:
        profile = _profile(
            {
                "part_to_category": {
                    "15-3001": "bricks",
                    "any_color-3002": "plates",
                }
            }
        )
        self.assertEqual("bricks", profile.getCategoryIdForPart("3001", "15"))
        self.assertEqual("plates", profile.getCategoryIdForPart("3002", "9"))
        self.assertEqual("misc", profile.getCategoryIdForPart("9999", "1"))


class QuotaTierTests(unittest.TestCase):
    def _quota_profile(self) -> JsonSortingProfile:
        return _profile(
            {
                "default_category_id": "overig",
                "part_to_category": {
                    "15-3001": [
                        {"category_id": "zakje1", "max_count": 4},
                        {"category_id": "zakje2", "max_count": 2},
                    ]
                },
            }
        )

    def test_parses_tiers_in_order(self) -> None:
        profile = self._quota_profile()
        self.assertEqual(
            [("zakje1", 4), ("zakje2", 2)], profile.part_quotas["15-3001"]
        )

    def test_first_tier_fills_before_second(self) -> None:
        profile = self._quota_profile()
        with patch("local_state.get_current_part_piece_count", return_value=0):
            self.assertEqual("zakje1", profile.getCategoryIdForPart("3001", "15"))
        with patch("local_state.get_current_part_piece_count", return_value=3):
            self.assertEqual("zakje1", profile.getCategoryIdForPart("3001", "15"))
        with patch("local_state.get_current_part_piece_count", return_value=4):
            self.assertEqual("zakje2", profile.getCategoryIdForPart("3001", "15"))
        with patch("local_state.get_current_part_piece_count", return_value=5):
            self.assertEqual("zakje2", profile.getCategoryIdForPart("3001", "15"))

    def test_overflow_past_every_tier_falls_back_to_default(self) -> None:
        profile = self._quota_profile()
        with patch("local_state.get_current_part_piece_count", return_value=6):
            self.assertEqual("overig", profile.getCategoryIdForPart("3001", "15"))

    def test_quota_count_is_scoped_to_the_matched_key(self) -> None:
        # Specific color_key matched -> count only that exact color.
        profile = self._quota_profile()
        with patch("local_state.get_current_part_piece_count") as mock_count:
            mock_count.return_value = 0
            profile.getCategoryIdForPart("3001", "15")
            mock_count.assert_called_once_with("3001", "15")

    def test_any_color_quota_counts_across_colors(self) -> None:
        profile = _profile(
            {
                "part_to_category": {
                    "any_color-3001": [{"category_id": "zakje1", "max_count": 4}]
                }
            }
        )
        with patch("local_state.get_current_part_piece_count") as mock_count:
            mock_count.return_value = 0
            profile.getCategoryIdForPart("3001", "15")
            # any_color quota pools every color together -> color_id is None.
            mock_count.assert_called_once_with("3001", None)

    def test_specific_color_quota_takes_precedence_over_any_color_plain_mapping(self) -> None:
        profile = _profile(
            {
                "part_to_category": {
                    "15-3001": [{"category_id": "zakje1", "max_count": 1}],
                    "any_color-3001": "overig",
                }
            }
        )
        with patch("local_state.get_current_part_piece_count", return_value=0):
            self.assertEqual("zakje1", profile.getCategoryIdForPart("3001", "15"))
        # A different color for the same part still falls through to the
        # any_color plain mapping, untouched by the color-15 quota.
        self.assertEqual("overig", profile.getCategoryIdForPart("3001", "9"))

    def test_malformed_tiers_are_dropped(self) -> None:
        profile = _profile(
            {
                "part_to_category": {
                    "15-3001": [
                        {"category_id": "zakje1", "max_count": 4},
                        {"category_id": "zakje2"},  # missing max_count -> dropped
                        {"max_count": 2},  # missing category_id -> dropped
                        "not-a-dict",
                    ]
                }
            }
        )
        self.assertEqual([("zakje1", 4)], profile.part_quotas["15-3001"])

    def test_empty_tier_list_is_not_registered_as_a_quota(self) -> None:
        profile = _profile({"part_to_category": {"15-3001": [{"bogus": True}]}})
        self.assertNotIn("15-3001", profile.part_quotas)
        self.assertEqual("misc", profile.getCategoryIdForPart("3001", "15"))


if __name__ == "__main__":
    unittest.main()
