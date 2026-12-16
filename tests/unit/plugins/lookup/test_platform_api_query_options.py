# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for platform_api query options."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.lookup.platform_api import LookupModule
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient


def test_max_objects_zero_is_preserved():
    lookup = LookupModule()
    lookup.get_option = MagicMock(side_effect=lambda name: 0 if name == "max_objects" else None)
    assert lookup._to_plain(lookup.get_option("max_objects")) == 0


def test_direct_client_encodes_list_query_values_as_repeated_parameters():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.get_api_version = MagicMock(return_value="1")

    url = client._build_url("users", {"id": [1, 2]})

    assert "id=1" in url and "id=2" in url
    assert "%5B1%2C+2%5D" not in url
