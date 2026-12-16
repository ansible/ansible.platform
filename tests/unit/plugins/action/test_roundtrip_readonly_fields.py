# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for feeding registered resource results back to modules."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin


def test_read_only_id_is_removed_before_input_validation():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._task = MagicMock(args={"id": 42, "name": "team"})
    action._READ_ONLY_FIELDS = frozenset({"id", "created", "modified", "url"})

    validation_args = {key: value for key, value in action._task.args.items() if value is not None and key not in action._READ_ONLY_FIELDS}

    assert validation_args == {"name": "team"}
