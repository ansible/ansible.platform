# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for association IDs hidden by Controller permissions."""

from unittest.mock import MagicMock

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.platform_manager import PlatformService
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError, NetworkError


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


def _service():
    service = PlatformService.__new__(PlatformService)
    service.record_activity = MagicMock()
    service.base_url = "https://gateway.example"
    service.request_timeout = 30
    service.verify_ssl = True
    service.ca_bundle = None
    service.session = MagicMock()
    service.search_api = MagicMock()
    service._lookup_resource_ids = MagicMock(return_value={})
    return service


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


def test_parent_summary_association_is_not_posted_again():
    client = _client()
    client.search_api.side_effect = [
        {"results": []},
        {"summary_fields": {"input_inventories": {"results": [{"id": 42}]}}},
    ]
    assert client.manage_associations("/api/controller/v2/inventories", 7, "input_inventories", [42], "inventories", "id", service="controller") is False
    client._make_request.assert_not_called()


def test_apply_mode_reconciles_parent_summary_associations_for_both_clients():
    for client in (_client(), _service()):
        client.search_api.side_effect = [
            {"results": []},
            {"summary_fields": {"input_inventories": {"results": [{"id": 42}]}}},
        ]
        transport = client._make_request if isinstance(client, DirectHTTPClient) else client.session.post

        changed = client.manage_associations("/api/controller/v2/inventories", 7, "input_inventories", [], "inventories", "id", service="controller")

        assert changed is True
        assert transport.call_args.kwargs["json"] == {"id": 42, "disassociate": True}


def test_preserve_existing_keeps_parent_summary_only_associations_for_both_clients():
    for client in (_client(), _service()):
        client.search_api.side_effect = [
            {"results": []},
            {"summary_fields": {"input_inventories": {"results": [{"id": 42}]}}},
        ]
        transport = client._make_request if isinstance(client, DirectHTTPClient) else client.session.post

        changed = client.manage_associations(
            "/api/controller/v2/inventories", 7, "input_inventories", [], "inventories", "id", service="controller", preserve_existing=True
        )

        assert changed is False
        transport.assert_not_called()


def test_parent_summary_transport_errors_propagate_for_both_clients():
    for factory in (_client, _service):
        client = factory()
        client.search_api.side_effect = [{"results": []}, NetworkError("parent request failed")]
        if isinstance(client, DirectHTTPClient):
            client._lookup_resource_ids = MagicMock(return_value={})

        with pytest.raises(NetworkError, match="parent request failed"):
            client.manage_associations("/api/controller/v2/inventories", 7, "input_inventories", [], "inventories", "id", service="controller")


def test_parent_summary_server_errors_propagate_for_both_clients():
    for factory in (_client, _service):
        client = factory()
        client.search_api.side_effect = [{"results": []}, APIError("server error", status_code=503)]
        if isinstance(client, DirectHTTPClient):
            client._lookup_resource_ids = MagicMock(return_value={})

        with pytest.raises(APIError) as error:
            client.manage_associations("/api/controller/v2/inventories", 7, "input_inventories", [], "inventories", "id", service="controller")

        assert error.value.status_code == 503


@pytest.mark.parametrize("status_code", [403, 404])
def test_parent_summary_403_and_404_preserve_fallback_for_both_clients(status_code):
    for factory in (_client, _service):
        client = factory()
        client.search_api.side_effect = [{"results": []}, APIError("parent inaccessible", status_code=status_code)]
        transport = client._make_request if isinstance(client, DirectHTTPClient) else client.session.post

        changed = client.manage_associations("/api/controller/v2/inventories", 7, "input_inventories", [], "inventories", "id", service="controller")

        assert changed is False
        transport.assert_not_called()
