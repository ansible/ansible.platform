# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for resource IDs in check-mode results."""

from unittest.mock import MagicMock, patch

from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.team import ActionModule


def _run_check_mode(args, manager):
    action = ActionModule.__new__(ActionModule)
    action._task = MagicMock(args=args, check_mode=True)
    action._task.environment = []
    action._display = MagicMock(verbosity=0)
    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        return action.run(task_vars={})


def test_check_mode_update_returns_existing_resource_id():
    manager = MagicMock()
    manager.execute.return_value = {"id": 296, "name": "example", "organization": "Engineering", "description": "Current"}

    result = _run_check_mode(
        {"name": "example", "organization": "Engineering", "description": "Desired"},
        manager,
    )

    assert result["changed"] is True
    assert result["failed"] is False
    assert result["id"] == 296
    assert result["team"]["id"] == 296
    assert result["team"]["name"] == "example"
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find"]


def test_check_mode_create_does_not_invent_a_flat_resource_id():
    manager = MagicMock()
    manager.execute.side_effect = ValueError("Resource with name=new team not found")

    result = _run_check_mode({"name": "new team", "organization": "Engineering"}, manager)

    assert result["changed"] is True
    assert result["failed"] is False
    assert "id" not in result
    assert result["team"]["name"] == "new team"
    assert result["team"]["id"] is None
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find"]
