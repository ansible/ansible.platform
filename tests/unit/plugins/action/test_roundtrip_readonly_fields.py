# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for feeding registered resource results back to modules."""

from unittest.mock import MagicMock, patch

from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.team import ActionModule


def test_team_result_can_be_fed_back_as_module_arguments():
    registered_team = {
        "id": 42,
        "name": "Platform",
        "organization": "Engineering",
        "description": "Platform team",
        "created": "2026-01-02T03:04:05Z",
        "modified": "2026-01-03T03:04:05Z",
        "url": "/api/gateway/v1/teams/42/",
    }
    action = ActionModule.__new__(ActionModule)
    action._task = MagicMock(args=registered_team, check_mode=False)
    action._task.environment = []
    action._display = MagicMock(verbosity=0)
    manager = MagicMock()
    manager.execute.return_value = {
        "id": 42,
        "name": "Platform",
        "organization": "Engineering",
        "description": "Platform team",
        "created": "2026-01-02T03:04:05Z",
        "modified": "2026-01-03T03:04:05Z",
        "url": "/api/gateway/v1/teams/42/",
    }

    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run(task_vars={})

    assert result["changed"] is False
    assert "id" not in result
    assert result["team"]["id"] == 42
    assert result["team"]["name"] == "Platform"
    assert "created" not in result["team"]
    assert "modified" not in result["team"]
    assert "url" not in result["team"]
    manager.execute.assert_called_once()
    assert manager.execute.call_args.kwargs["operation"] == "find"
    lookup = manager.execute.call_args.kwargs["ansible_data"]
    assert lookup["name"] == "Platform"
    assert lookup["organization"] == "Engineering"
    assert not {"id", "created", "modified", "url"}.intersection(lookup)
