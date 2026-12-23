# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Unit tests for shared association reconcile helpers."""

from __future__ import absolute_import, division, print_function

import unittest

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.associations import (
    associate_target_ids,
    build_association_operations,
    restore_ordered_association_operations,
)

__metaclass__ = type


class TestBuildAssociationOperations(unittest.TestCase):
    def test_ordered_reorder_clears_then_adds(self):
        ops = build_association_operations(
            [2, 1],
            lambda item: int(item),
            [{"id": 1}, {"id": 2}],
            ordered=True,
        )
        self.assertEqual(
            ops,
            [
                ("disassociate", 1),
                ("disassociate", 2),
                ("associate", 2),
                ("associate", 1),
            ],
        )

    def test_unordered_adds_before_removes(self):
        ops = build_association_operations(
            [1, 3],
            lambda item: int(item),
            [{"id": 1}, {"id": 2}],
            ordered=False,
        )
        self.assertEqual(ops, [("associate", 3), ("disassociate", 2)])

    def test_blank_entry_rejected(self):
        with self.assertRaisesRegex(ValueError, "must not be blank"):
            build_association_operations([""], lambda item: 1, [{"id": 1}], ordered=True)

    def test_unresolved_entry_rejected(self):
        with self.assertRaisesRegex(ValueError, "Could not resolve"):
            build_association_operations(["missing"], lambda item: None, [], ordered=False)

    def test_explicit_empty_list_clears(self):
        ops = build_association_operations([], lambda item: int(item), [{"id": 1}], ordered=True)
        self.assertEqual(ops, [("disassociate", 1)])

    def test_associate_target_ids_preserves_order(self):
        self.assertEqual(
            associate_target_ids(
                [
                    ("disassociate", 1),
                    ("associate", 2),
                    ("associate", 1),
                    ("associate", 2),
                ]
            ),
            [2, 1],
        )

    def test_restore_ordered_association_operations(self):
        self.assertEqual(
            restore_ordered_association_operations([2, 1], [1, 2]),
            [
                ("disassociate", 2),
                ("disassociate", 1),
                ("associate", 1),
                ("associate", 2),
            ],
        )
        self.assertEqual(restore_ordered_association_operations([1, 2], [1, 2]), [])


if __name__ == "__main__":
    unittest.main()
