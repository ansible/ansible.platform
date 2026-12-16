# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for empty platform_api query filters."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient


def test_none_filter_is_serialized_instead_of_dropped():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.get_api_version = MagicMock(return_value="1")

    url = client._build_url("users", {"username": None})

    assert "username=None" in url


def test_empty_list_filter_is_serialized_instead_of_dropped():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.get_api_version = MagicMock(return_value="1")

    url = client._build_url("jobs", {"id__in": []})

    assert "id__in=%5B%5D" in url
