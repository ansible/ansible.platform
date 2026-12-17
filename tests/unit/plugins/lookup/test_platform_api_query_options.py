# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for platform_api query options."""

from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient


def test_direct_search_keeps_or_and_plain_lists_and_joins_membership_lists():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client._authenticated = True
    client.base_url = "https://gateway.example"
    client.api_versions = {"controller": "2", "gateway": "1"}
    client._make_request = MagicMock()
    client._make_request.return_value.read.return_value = b'{"results": []}'
    filters = {"id__in": [10, 117], "or__status": ["failed", "error"], "name": ["first", "second"]}

    client.search_api("jobs", query_params=filters, service="controller")

    url = client._make_request.call_args.args[1]
    assert parse_qs(urlsplit(url).query) == {"id__in": ["10,117"], "or__status": ["failed", "error"], "name": ["first", "second"]}
    assert filters["id__in"] == [10, 117]
