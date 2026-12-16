# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for association IDs hidden by Controller permissions."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient


def _client():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client._authenticated = True
    client.base_url = "https://gateway.example"
    client.api_versions = {"controller": "2"}
    client.api_version = "2"
    client.lookup_resource_id = MagicMock()
    client.search_api = MagicMock()
    client._make_request = MagicMock()
    return client


def test_check_mode_uses_parent_summary_associations():
    client = _client()
    client.search_api.side_effect = [
        {"results": []},
        {"summary_fields": {"input_inventories": {"results": [{"id": 42}]}}},
    ]

    changed = client.manage_associations(
        "/api/controller/v2/inventories", 7, "input_inventories", [42], "inventories", "id", service="controller", check_mode=True
    )

    assert changed is False
    client._make_request.assert_not_called()


def test_forbidden_association_is_ignored_when_parent_reports_it_present():
    client = _client()
    client.search_api.side_effect = [
        {"results": []},
        {"summary_fields": {"input_inventories": {"results": [{"id": 42}]}}},
    ]
    client._make_request.side_effect = Exception("403")

    # The direct client catches APIError specifically; use a lightweight APIError.
    from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError

    client._make_request.side_effect = APIError("forbidden", status_code=403)
    assert client.manage_associations("/api/controller/v2/inventories", 7, "input_inventories", [42], "inventories", "id", service="controller") is False
