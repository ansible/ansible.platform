"""Feature flag PATCH response handling through the SDK clients."""

import json
import threading
import time
from unittest.mock import MagicMock

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.platform_manager import PlatformService
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.loader import DynamicClassLoader
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.registry import APIVersionRegistry

FEATURE_FLAG_ID = 17
FEATURE_FLAG_NAME = "FEATURE_EXAMPLE_ENABLED"
FEATURE_FLAG_URL = f"https://gateway.example/api/gateway/v1/feature_flags/{FEATURE_FLAG_ID}/"
CURRENT_FLAG = {
    "id": FEATURE_FLAG_ID,
    "name": FEATURE_FLAG_NAME,
    "value": "False",
    "ui_name": "Original Feature",
    "condition": "boolean",
    "required": False,
    "support_level": "DEVELOPER_PREVIEW",
    "visibility": False,
    "state": False,
    "toggle_type": "run-time",
    "description": "Enables example functionality",
    "support_url": "https://docs.example.com/feature",
    "labels": ["experimental", "ui"],
}
UPDATED_FLAG = {**CURRENT_FLAG, "value": "True", "state": True, "ui_name": "Updated Feature", "labels": ["updated", "ui"]}


@pytest.fixture(params=[DirectHTTPClient, PlatformService], ids=["direct", "persistent"])
def client_class(request):
    return request.param


def _response(data):
    response = MagicMock()
    body = json.dumps(data).encode()
    response.read.return_value = body
    response.content = body
    response.json.return_value = data
    response.ok = True
    return response


def _client(client_class, responses):
    client = client_class.__new__(client_class)
    client.registry = APIVersionRegistry()
    client.loader = DynamicClassLoader(client.registry)
    client.api_versions = {"gateway": "1"}
    client.cache = {}
    client.base_url = "https://gateway.example"
    client.verify_ssl = True
    client.request_timeout = 10
    client.session = MagicMock()
    client.session.headers = {}
    client._make_request = MagicMock(side_effect=[_response(item) for item in responses])

    if client_class is DirectHTTPClient:
        client._authenticated = True
        client._lock = threading.Lock()
        client._http_request_count = 0
    else:
        client._activity_lock = threading.Lock()
        client._last_activity_monotonic = time.monotonic()

    return client


@pytest.mark.parametrize("sparse", [True, False], ids=["sparse", "complete"])
def test_update_returns_complete_feature_flag(client_class, sparse):
    """Read back the updated flag only when Gateway returns a sparse PATCH response."""
    responses = [CURRENT_FLAG, {"value": "True"}, UPDATED_FLAG] if sparse else [CURRENT_FLAG, UPDATED_FLAG]
    client = _client(client_class, responses)

    result = client.execute(
        "update",
        "feature_flag",
        {"id": FEATURE_FLAG_ID, "name": FEATURE_FLAG_NAME, "value": "True"},
    )

    assert result == {**UPDATED_FLAG, "state": "exists", "flag_state": True, "changed": True}
    initial_lookup, *write_requests = client._make_request.call_args_list
    assert initial_lookup.args[0].upper() == "GET"
    expected_requests = [("PATCH", FEATURE_FLAG_URL)]
    if sparse:
        expected_requests.append(("GET", FEATURE_FLAG_URL))
    assert [(call.args[0].upper(), call.args[1]) for call in write_requests] == expected_requests
    assert write_requests[0].kwargs["json"] == {"value": "True"}
