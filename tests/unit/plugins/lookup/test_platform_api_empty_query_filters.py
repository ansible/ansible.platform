# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for empty platform_api query filters."""

from unittest.mock import MagicMock

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient


def test_none_filter_raises_value_error():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.get_api_version = MagicMock(return_value="1")

    with pytest.raises(ValueError, match="username"):
        client._build_url("users", {"username": None})


def test_empty_list_filter_raises_value_error():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.get_api_version = MagicMock(return_value="1")

    with pytest.raises(ValueError, match="id__in"):
        client._build_url("jobs", {"id__in": []})


def test_list_filter_with_none_item_raises_value_error():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.get_api_version = MagicMock(return_value="1")

    with pytest.raises(ValueError, match="id__in"):
        client._build_url("jobs", {"id__in": [1, None]})


def test_direct_search_api_rejects_list_filter_with_none_before_request():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client._authenticated = True
    client.api_versions = {"gateway": "1"}
    client.base_url = "https://gateway.example"
    client._make_request = MagicMock()

    with pytest.raises(ValueError, match="id__in"):
        client.search_api("/api/gateway/v1/jobs/", query_params={"id__in": [1, None]})

    client._make_request.assert_not_called()


def test_valid_filters_are_preserved():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.get_api_version = MagicMock(return_value="1")

    url = client._build_url("users", {"username": "admin"})

    assert "username=admin" in url
