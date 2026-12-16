# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for authentication setup errors."""

import base64

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient


def test_basic_auth_header_supports_utf8_password():
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client._auth_lock = __import__("threading").Lock()
    client.credential_store = type(
        "Store", (), {"get_auth_credentials": lambda self: ("admin", "päss", None)}
    )()
    client.session = type("Session", (), {"headers": {}})()
    client._last_auth_error = None

    client._authenticate()

    expected = base64.b64encode("admin:päss".encode("utf-8")).decode("ascii")
    assert client.session.headers["Authorization"] == f"Basic {expected}"
