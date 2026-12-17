# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for feature flag read-only result metadata."""

from dataclasses import asdict
from unittest.mock import MagicMock, patch

from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.feature_flag import ActionModule
from ansible_collections.ansible.platform.plugins.plugin_utils.api.gateway.v1.feature_flag import FeatureFlagTransformMixin_v1

FEATURE_FLAG_ALIASES = {
    "id": 7,
    "name": "FEATURE_EXAMPLE_ENABLED",
    "value": "False",
}

FEATURE_FLAG_METADATA = {
    "ui_name": "Example Feature",
    "condition": "boolean",
    "required": False,
    "support_level": "DEVELOPER_PREVIEW",
    "visibility": False,
    "state": False,
    "toggle_type": "run-time",
    "description": "Enables example functionality",
    "support_url": "https://docs.example.com/feature",
    "labels": ["experimental", "ui"],
}

FEATURE_FLAG_API_DATA = {**FEATURE_FLAG_ALIASES, **FEATURE_FLAG_METADATA}


def _feature_flag_result_from_api(api_data):
    """Return the manager's Ansible-shaped result using the real feature flag transform."""
    return asdict(FeatureFlagTransformMixin_v1.from_api(api_data, {"operation": "find"}))


def _make_feature_flag_action(args, *, check_mode=False):
    action = ActionModule.__new__(ActionModule)
    action._task = MagicMock(args=args, check_mode=check_mode)
    action._display = MagicMock()
    action._display.verbosity = 0
    manager = MagicMock()
    action._client = manager
    return action, manager


def _run_feature_flag(action, manager):
    with (
        patch.object(ActionBase, "run", return_value={}),
        patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)),
    ):
        return action.run()


def test_exists_returns_api_read_only_metadata_nested():
    """Expose the feature flag in the nested read result."""
    action, manager = _make_feature_flag_action({"name": FEATURE_FLAG_API_DATA["name"], "state": "exists"})
    manager.execute.return_value = _feature_flag_result_from_api(FEATURE_FLAG_API_DATA)

    result = _run_feature_flag(action, manager)

    assert not result["failed"]
    assert result["exists"] and not result["changed"]
    assert result["feature_flag"] == FEATURE_FLAG_API_DATA
    assert result["feature_flag"]["state"] is False
    assert not (FEATURE_FLAG_API_DATA.keys() & result.keys())


def test_present_noop_returns_api_read_only_metadata():
    """An idempotent present task still returns the complete current flag."""
    action, manager = _make_feature_flag_action({"name": FEATURE_FLAG_API_DATA["name"], "value": "False", "state": "present"})
    manager.execute.return_value = _feature_flag_result_from_api(FEATURE_FLAG_API_DATA)

    result = _run_feature_flag(action, manager)

    assert not result["failed"]
    assert not result["changed"]
    assert result["feature_flag"]["state"] is False
    assert {key: result["feature_flag"][key] for key in FEATURE_FLAG_METADATA} == FEATURE_FLAG_METADATA
    assert not (FEATURE_FLAG_ALIASES.keys() & result.keys())
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find"]


def test_successful_patch_returns_api_read_only_metadata():
    """The update response, rather than only the lookup response, populates metadata."""
    updated_api_data = {**FEATURE_FLAG_API_DATA, "value": "True", "state": True}
    action, manager = _make_feature_flag_action({"name": FEATURE_FLAG_API_DATA["name"], "value": "True", "state": "present"})
    manager.execute.side_effect = [
        _feature_flag_result_from_api(FEATURE_FLAG_API_DATA),
        {**_feature_flag_result_from_api(updated_api_data), "changed": True},
    ]

    result = _run_feature_flag(action, manager)

    assert not result["failed"]
    assert result["changed"]
    assert result["feature_flag"] == updated_api_data
    assert {key: result[key] for key in FEATURE_FLAG_ALIASES} == {key: updated_api_data[key] for key in FEATURE_FLAG_ALIASES}
    assert not (FEATURE_FLAG_METADATA.keys() & result.keys())
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find", "update"]


def test_missing_exists_lookup_returns_empty_nested_resource():
    """A missing lookup retains the existing empty-resource result shape."""
    action, manager = _make_feature_flag_action({"name": FEATURE_FLAG_API_DATA["name"], "state": "exists"})
    manager.execute.return_value = {}

    result = _run_feature_flag(action, manager)

    assert not result["failed"]
    assert not result["exists"]
    assert not result["changed"]
    assert result["feature_flag"] == {}


def test_check_mode_update_keeps_existing_prediction_shape_and_does_not_patch():
    """Check mode predicts an update using its existing name/id result shape."""
    action, manager = _make_feature_flag_action(
        {"name": FEATURE_FLAG_API_DATA["name"], "value": "True", "state": "present"},
        check_mode=True,
    )
    manager.execute.return_value = _feature_flag_result_from_api(FEATURE_FLAG_API_DATA)

    result = _run_feature_flag(action, manager)

    assert not result["failed"]
    assert result["changed"]
    assert result["feature_flag"] == {"name": FEATURE_FLAG_API_DATA["name"], "id": 7}
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find"]


def test_from_api_maps_computed_state_without_losing_false():
    """The API's boolean ``state`` is retained in the internal model field."""
    converted = _feature_flag_result_from_api(FEATURE_FLAG_API_DATA)

    assert converted["flag_state"] is False
