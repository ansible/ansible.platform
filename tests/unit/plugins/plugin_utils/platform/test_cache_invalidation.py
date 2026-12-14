# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Verify non-organization mutations preserve organization lookup cache entries."""

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(DirectHTTPClient, "_authenticate", lambda self: None)
    monkeypatch.setattr(DirectHTTPClient, "get_api_version", lambda self, service: "2")
    return DirectHTTPClient(GatewayConfig(base_url="https://gw.example"))


def test_non_org_mutation_leaves_org_cache_intact(client):
    client.cache["org_name:controller:5"] = "Acme"

    client._invalidate_resource_lookup_cache("controller", "/api/controller/v2/users/99/")

    assert client.cache["org_name:controller:5"] == "Acme"
