# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Tests for cache isolation, search error contract, and delete input validation."""

import json
from unittest.mock import Mock

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.base_client import BaseAPIClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_direct_client(monkeypatch):
    from ansible_collections.ansible.platform.plugins.plugin_utils.manager.platform_manager import PlatformService

    monkeypatch.setattr(PlatformService, "_authenticate", lambda self: None)
    monkeypatch.setattr(PlatformService, "get_api_version", lambda self, service: "2")

    config = GatewayConfig(base_url="https://gw.example")
    client = DirectHTTPClient(config)
    client._authenticated = True
    client.api_version = "1"
    return client


# ---------------------------------------------------------------------------
# Issue 1: Mixed-service org cache invalidation
# ---------------------------------------------------------------------------


class TestOrgCacheInvalidation:
    def test_controller_org_mutation_clears_controller_cache(self):
        """Mutating a controller org must clear org_name:controller: entries."""
        cache = {"org_name:controller:5": "ACME", "org_name:gateway:5": "ACME-GW"}
        config = GatewayConfig(base_url="https://gw.example")

        class FakeClient(BaseAPIClient):
            def _detect_api_version(self):
                return "1"

            def _probe_service_root(self, service):
                return {}, None

            def _authenticate(self):
                pass

            def execute(self, *a, **kw):
                return {}

            def _get_json(self, *a, **kw):
                return {}

            def _post_json(self, *a, **kw):
                return {}

            def search_api(self, *a, **kw):
                return {}

        client = FakeClient(config)
        client.cache = cache
        client._invalidate_resource_lookup_cache("controller", "/api/controller/v2/organizations/5/")
        assert "org_name:controller:5" not in cache
        assert "org_name:gateway:5" in cache

    def test_gateway_org_mutation_clears_gateway_cache(self):
        """Mutating a gateway org must clear org_name:gateway: entries."""
        cache = {"org_name:controller:5": "ACME", "org_name:gateway:5": "ACME-GW"}
        config = GatewayConfig(base_url="https://gw.example")

        class FakeClient(BaseAPIClient):
            def _detect_api_version(self):
                return "1"

            def _probe_service_root(self, service):
                return {}, None

            def _authenticate(self):
                pass

            def execute(self, *a, **kw):
                return {}

            def _get_json(self, *a, **kw):
                return {}

            def _post_json(self, *a, **kw):
                return {}

            def search_api(self, *a, **kw):
                return {}

        client = FakeClient(config)
        client.cache = cache
        client._invalidate_resource_lookup_cache("gateway", "/api/gateway/v1/organizations/5/")
        assert "org_name:gateway:5" not in cache
        assert "org_name:controller:5" in cache


# ---------------------------------------------------------------------------
# Issue 2: search_api raises on JSON parse errors
# ---------------------------------------------------------------------------


class TestSearchApiErrorContract:
    def test_search_api_raises_on_parse_error(self, monkeypatch):
        """search_api must raise when the response body is not valid JSON."""
        client = _make_direct_client(monkeypatch)
        response = Mock()
        response.read.return_value = b"not json"
        monkeypatch.setattr(client, "_make_request", Mock(return_value=response))

        with pytest.raises(json.JSONDecodeError):
            client.search_api("/api/gateway/v1/users/")


# ---------------------------------------------------------------------------
# Issue 3: _delete_resource rejects whitespace-only IDs
# ---------------------------------------------------------------------------


class TestDeleteResourceValidation:
    def test_whitespace_id_rejected(self, monkeypatch):
        """_delete_resource must reject whitespace-only string IDs."""
        from dataclasses import dataclass

        from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import EndpointOperation, TransformContext

        client = _make_direct_client(monkeypatch)

        @dataclass
        class FakeData:
            id: str = "   "

        class FakeMixin:
            @staticmethod
            def get_endpoint_operations():
                return {"delete": EndpointOperation(path="resources/{id}/", method="DELETE", fields=[], required_for="delete", order=1)}

        context = TransformContext(
            manager=client,
            session=client.session,
            cache={},
            api_version="1",
            service="gateway",
            operation="delete",
        )

        with pytest.raises(ValueError, match="Resource ID required"):
            client._delete_resource(FakeData(), FakeMixin, context)

    def test_none_id_rejected(self, monkeypatch):
        """_delete_resource must reject None IDs."""
        from dataclasses import dataclass

        from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import EndpointOperation, TransformContext

        client = _make_direct_client(monkeypatch)

        @dataclass
        class FakeData:
            id: object = None

        class FakeMixin:
            @staticmethod
            def get_endpoint_operations():
                return {"delete": EndpointOperation(path="resources/{id}/", method="DELETE", fields=[], required_for="delete", order=1)}

        context = TransformContext(
            manager=client,
            session=client.session,
            cache={},
            api_version="1",
            service="gateway",
            operation="delete",
        )

        with pytest.raises(ValueError, match="Resource ID required"):
            client._delete_resource(FakeData(), FakeMixin, context)
