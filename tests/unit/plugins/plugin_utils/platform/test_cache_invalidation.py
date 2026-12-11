# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Verify resource lookup cache invalidation across services."""

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(DirectHTTPClient, "_authenticate", lambda self: None)
    monkeypatch.setattr(DirectHTTPClient, "get_api_version", lambda self, service: "2")
    return DirectHTTPClient(GatewayConfig(base_url="https://gw.example"))


def test_controller_org_mutation_invalidates_controller_cache(client):
    """Controller org rename must clear org_name:controller: entries."""
    client.cache["org_name:controller:7"] = "OldName"
    client.cache["org_name:gateway:7"] = "GatewayOrg"

    client._invalidate_resource_lookup_cache("controller", "/api/controller/v2/organizations/7/")

    assert "org_name:controller:7" not in client.cache
    assert client.cache["org_name:gateway:7"] == "GatewayOrg"


def test_gateway_org_mutation_invalidates_gateway_cache(client):
    """Gateway org rename must clear org_name:gateway: entries."""
    client.cache["org_name:gateway:3"] = "OldGW"
    client.cache["org_name:controller:3"] = "ControllerOrg"

    client._invalidate_resource_lookup_cache("gateway", "/api/gateway/v1/organizations/3/")

    assert "org_name:gateway:3" not in client.cache
    assert client.cache["org_name:controller:3"] == "ControllerOrg"


def test_non_org_mutation_leaves_org_cache_intact(client):
    client.cache["org_name:controller:5"] = "Acme"

    client._invalidate_resource_lookup_cache("controller", "/api/controller/v2/users/99/")

    assert client.cache["org_name:controller:5"] == "Acme"
