"""Direct-client operation logs omit request payload values."""

import threading
from unittest.mock import MagicMock

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.api.controller.v2.subscriptions import APISubscriptions_v2
from ansible_collections.ansible.platform.plugins.plugin_utils.api.gateway.v1.settings import APISettings_v1
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.retry import RetryConfig
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import EndpointOperation, TransformContext


def _direct_client_with_transport_responses(*responses):
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.api_versions = {"gateway": "1"}
    client._authenticated = True
    client.request_timeout = 10
    client.verify_ssl = True
    client.retry_config = None
    client._ansible_tls_kwargs = MagicMock(return_value={})
    client.session = MagicMock()
    client.session.open.side_effect = list(responses)
    client._make_request = MagicMock(wraps=client._make_request)
    return client


def test_operation_logging_omits_payload_values(caplog):
    """Send credentials to the API without including them in INFO logs."""
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.api_versions = {"controller": "2"}
    client._lock = threading.Lock()
    client._http_request_count = 0
    client._make_request = MagicMock()
    client._make_request.return_value.read.return_value = b'{"subscriptions": []}'
    client._invalidate_resource_lookup_cache = MagicMock()
    payload = APISubscriptions_v2(subscriptions_client_secret="dummy-subscription-secret")
    operations = {
        "get": EndpointOperation(path="/api/controller/v2/config/subscriptions/", method="POST", fields=["subscriptions_client_secret"], required_for="find")
    }
    context = TransformContext(manager=client, session=None, cache={}, service="controller", api_version="2")

    with caplog.at_level("INFO", logger=DirectHTTPClient.__module__):
        client._execute_operations(operations, payload, context, required_for="find")

    entry = next(record for record in caplog.records if "Executing operations" in record.getMessage())
    assert entry.args == (["get"],)
    assert "dummy-subscription-secret" not in caplog.text
    assert client._make_request.call_args.kwargs["json"] == {"subscriptions_client_secret": "dummy-subscription-secret"}


def test_gateway_settings_api_error_log_omits_exception_text(caplog):
    """Avoid logging API errors that may echo Gateway setting values."""
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.base_url = "https://gateway.example"
    client.api_versions = {"gateway": "1"}
    client._lock = threading.Lock()
    client._http_request_count = 0
    error = APIError(
        "server echoed private-setting-value",
        operation="update",
        resource="settings",
        details={"status_code": 400, "response_body": "private-setting-value"},
        status_code=400,
        response_body="private-setting-value",
    )
    client._make_request = MagicMock(side_effect=error)
    client._invalidate_resource_lookup_cache = MagicMock()
    operations = {
        "update": EndpointOperation(
            path="/api/gateway/v1/settings/all/",
            method="PUT",
            fields=["settings"],
            required_for="update",
            flatten_body=True,
        )
    }
    context = TransformContext(manager=client, session=None, cache={}, service="gateway", api_version="1", operation="update")

    with caplog.at_level("ERROR", logger=DirectHTTPClient.__module__):
        with pytest.raises(APIError, match="private-setting-value"):
            client._execute_operations(operations, APISettings_v1(settings={"jwt_private_key": "private-setting-value"}), context, required_for="update")

    assert "private-setting-value" not in caplog.text
    assert "400" in caplog.text
    assert client._make_request.call_args.kwargs["json"] == {"jwt_private_key": "private-setting-value"}
    assert client._make_request.call_args.kwargs["resource"] == "settings"


def test_gateway_settings_transport_log_omits_exception_text(caplog):
    """Direct transport failures are logged without their potentially sensitive text."""
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.request_timeout = 10
    client.verify_ssl = True
    client.retry_config = None
    client._ansible_tls_kwargs = MagicMock(return_value={})
    client.session = MagicMock()
    client.session.open.side_effect = RuntimeError("transport echoed private-setting-value")

    with caplog.at_level("ERROR", logger=DirectHTTPClient.__module__):
        with pytest.raises(RuntimeError, match="private-setting-value"):
            client._make_request(
                "PUT",
                "https://gateway.example/api/gateway/v1/settings/all/",
                resource="settings",
                json={"jwt_private_key": "private-setting-value"},
            )

    assert "private-setting-value" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_gateway_settings_retry_warning_omits_exception_text(caplog):
    """Retrying a settings request keeps the exception type but hides its text."""
    private_value = "private-setting-value"
    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.request_timeout = 10
    client.verify_ssl = True
    client.retry_config = RetryConfig(max_attempts=2, initial_delay=0, jitter=False)
    client._ansible_tls_kwargs = MagicMock(return_value={})
    client.session = MagicMock()
    response = MagicMock(status=200)
    client.session.open.side_effect = [ConnectionError(f"transport failed: {private_value}"), response]

    with caplog.at_level("WARNING"):
        result = client._make_request(
            "PUT",
            "https://gateway.example/api/gateway/v1/settings/all/",
            resource="settings",
            json={"jwt_private_key": private_value},
        )

    assert result is response
    assert client.session.open.call_count == 2
    assert "Retrying _request_with_auth_recovery" in caplog.text
    assert "ConnectionError" in caplog.text
    assert private_value not in caplog.text


def test_gateway_settings_search_api_redacts_initial_failure(caplog):
    """Raw search requests classify Gateway settings for safe logging."""
    private_value = "private-setting-value"
    client = _direct_client_with_transport_responses(RuntimeError(f"transport echoed {private_value}"))

    with caplog.at_level("ERROR", logger=DirectHTTPClient.__module__):
        with pytest.raises(RuntimeError, match=private_value):
            client.search_api("/api/gateway/v1/settings/all/")

    assert private_value not in caplog.text
    assert "RuntimeError" in caplog.text
    assert client._make_request.call_args.kwargs["resource"] == "settings"


def test_gateway_settings_search_api_redacts_pagination_failure(caplog):
    """Raw paginated search requests classify settings for safe logging."""
    private_value = "private-setting-value"
    first_page = MagicMock(status=200)
    first_page.read.return_value = b'{"count": 2, "results": [{"id": 1}], "next": "/api/gateway/v1/settings/all/?page=2"}'
    client = _direct_client_with_transport_responses(first_page, RuntimeError(f"transport echoed {private_value}"))

    with caplog.at_level("ERROR", logger=DirectHTTPClient.__module__):
        with pytest.raises(RuntimeError, match=private_value):
            client.search_api("/api/gateway/v1/settings/all/", return_all=True)

    assert private_value not in caplog.text
    assert "RuntimeError" in caplog.text
    assert [call.kwargs["resource"] for call in client._make_request.call_args_list] == ["settings", "settings"]


def test_gateway_settings_direct_request_redacts_transport_failure(caplog):
    """Raw direct requests classify Gateway settings for safe logging."""
    private_value = "private-setting-value"
    client = _direct_client_with_transport_responses(RuntimeError(f"transport echoed {private_value}"))

    with caplog.at_level("ERROR", logger=DirectHTTPClient.__module__):
        with pytest.raises(RuntimeError, match=private_value):
            client.direct_request("PUT", "/api/gateway/v1/settings/all/", data={"private_key": private_value})

    assert private_value not in caplog.text
    assert "RuntimeError" in caplog.text
    assert client._make_request.call_args.kwargs["resource"] == "settings"


def test_gateway_settings_execute_log_omits_exception_text(caplog):
    """The client-level failure handler logs only the exception type for settings."""

    class SettingsModel:
        def __init__(self, settings=None):
            self.settings = settings

    class SettingsMixin:
        is_singleton = True
        plan_mutation = staticmethod(lambda *args: None)

    client = DirectHTTPClient.__new__(DirectHTTPClient)
    client.registry = MagicMock()
    client.registry.get_service_for_module.return_value = "gateway"
    client.cache = {}
    client.api_versions = {"gateway": "1"}
    client.get_api_version = MagicMock(return_value="1")
    client.loader = MagicMock()
    client.loader.load_classes_for_module.return_value = (SettingsModel, None, SettingsMixin)
    client.session = MagicMock()
    client.session.headers = {}
    client._authenticated = True
    client._execute_singleton_mutation = MagicMock(side_effect=RuntimeError("server echoed private-setting-value"))

    with caplog.at_level("ERROR", logger=DirectHTTPClient.__module__):
        with pytest.raises(RuntimeError, match="private-setting-value"):
            client.execute("update", "settings", {"settings": {"jwt_private_key": "private-setting-value"}})

    assert "private-setting-value" not in caplog.text
    assert "RuntimeError" in caplog.text
