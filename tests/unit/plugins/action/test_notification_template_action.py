"""Unit tests for notification-template action behavior."""

from unittest.mock import MagicMock, patch

import pytest
from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.notification_template import ActionModule


def _make_action():
    return ActionModule.__new__(ActionModule)


def test_notification_configuration_tolerates_api_defaults_and_encrypted_values():
    action = _make_action()

    assert not action._should_update(
        {
            "name": "Webhook",
            "notification_configuration": {
                "url": "https://example.invalid/webhook",
                "headers": {"Authorization": "$encrypted$"},
            },
        },
        {
            "name": "Webhook",
            "notification_configuration": {
                "url": "https://example.invalid/webhook",
                "http_method": "POST",
                "headers": {"Authorization": "$encrypted$"},
            },
        },
    )


def test_notification_configuration_detects_requested_value_changes():
    action = _make_action()

    assert action._should_update(
        {"name": "Webhook", "notification_configuration": {"url": "https://example.invalid/updated"}},
        {"name": "Webhook", "notification_configuration": {"url": "https://example.invalid/webhook"}},
    )


def test_notification_configuration_secret_replacement_forces_update():
    action = _make_action()

    assert action._should_update(
        {"name": "Webhook", "notification_configuration": {"password": "replacement"}},
        {"name": "Webhook", "notification_configuration": {"password": "$encrypted$"}},
    )


@pytest.mark.parametrize(
    "state,check_mode,stored_header,operations,changed",
    [
        pytest.param("exists", False, "previous", ["find"], False, id="exists"),
        pytest.param("present", False, "synthetic-notification-value", ["find"], False, id="unchanged"),
        pytest.param("present", False, None, ["find", "create"], True, id="create"),
        pytest.param("present", False, "previous", ["find", "update"], True, id="update"),
        pytest.param("present", True, "previous", ["find"], True, id="check-mode"),
    ],
)
def test_result_excludes_notification_configuration(state, check_mode, stored_header, operations, changed):
    configuration = {"headers": {"X-Test-Header": "synthetic-notification-value"}}
    args = {"name": "Webhook", "state": state}
    if state == "present":
        args.update(notification_type="webhook", notification_configuration=configuration)
    action = _make_action()
    action._task = MagicMock(args=args, check_mode=check_mode)
    action._display = MagicMock(verbosity=0)
    manager = MagicMock()
    template = {"id": 42, "name": "Webhook", "notification_type": "webhook"}
    found = dict(template, notification_configuration={"headers": {"X-Test-Header": stored_header}}) if stored_header is not None else {}
    manager.execute.side_effect = [found, dict(template, notification_configuration=configuration, changed=True)]

    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    assert not result["failed"], result
    assert result["changed"] is changed
    if state == "exists":
        assert result["exists"]
    resource = result["notification_template"]
    assert resource["id"] == 42
    assert resource["name"] == "Webhook"
    calls = [call.kwargs for call in manager.execute.call_args_list]
    assert [call["operation"] for call in calls] == operations
    if len(operations) == 2:
        assert calls[-1]["ansible_data"]["notification_configuration"] == configuration
    assert ("notification_configuration" in result, "notification_configuration" in resource) == (False, False)
