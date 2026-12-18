# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Tests for structured platform error classification."""

import json
import pickle

import pytest
import requests
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import (
    MAX_ERROR_RESPONSE_BODY_BYTES,
    APIError,
    ResourceNotFoundError,
    ValidationError,
    classify_exception,
    format_error_response_body,
    get_error_response,
    get_error_response_body,
    normalize_error_response_body,
)


def test_resource_not_found_preserves_identity_through_rpc_pickling():
    """Keep the lookup error type and identity across multiprocessing serialization."""
    original = ResourceNotFoundError("No match", endpoint="labels", lookup_field="name", lookup_value="Label", service="controller")
    restored = pickle.loads(pickle.dumps(original))

    assert isinstance(restored, ResourceNotFoundError)
    assert isinstance(restored, ValueError)
    assert isinstance(restored, ValidationError)
    assert str(restored) == "No match"
    assert (restored.endpoint, restored.lookup_field, restored.lookup_value, restored.service) == ("labels", "name", "Label", "controller")
    assert restored.to_dict()["details"] == original.details
    assert classify_exception(restored) is restored


def test_http_error_preserves_status_code_for_action_plugins():
    response = requests.Response()
    response.status_code = 404
    response.url = "https://gateway.example.com/api/controller/v2/jobs/42/"
    response._content = b"not found"
    error = requests.exceptions.HTTPError("404 Client Error", response=response)

    classified = classify_exception(error, operation="find", resource="job_wait")

    assert isinstance(classified, APIError)
    assert classified.status_code == 404
    assert classified.details["status_code"] == 404


def test_http_error_preserves_validation_json_over_500_bytes():
    """Regression for AAP-105981: do not truncate Controller validation bodies at 500 bytes."""
    payload = {"hosts": {str(i): {"name": [f"Host with this Name already exists for index {i}."]} for i in range(12)}}
    body = json.dumps(payload)
    assert len(body) > 500

    response = requests.Response()
    response.status_code = 400
    response.url = "https://gateway.example.com/api/controller/v2/bulk/host_create/"
    response._content = body.encode("utf-8")
    error = requests.exceptions.HTTPError("400 Client Error", response=response)

    classified = classify_exception(error, operation="create", resource="bulk_host_create")

    assert isinstance(classified, APIError)
    assert classified.details["response_body"] == payload
    assert classified.response_body == body
    assert get_error_response(classified) == {"status_code": 400, "json": payload}


def test_normalize_error_response_body_keeps_bodies_over_500_bytes():
    body = "x" * 685
    assert normalize_error_response_body(body) == body
    assert normalize_error_response_body(body.encode("utf-8")) == body.encode("utf-8")


def test_normalize_error_response_body_none():
    assert normalize_error_response_body(None) is None


def test_normalize_error_response_body_caps_oversized_bytes():
    oversized = b"y" * (MAX_ERROR_RESPONSE_BODY_BYTES + 50)
    capped = normalize_error_response_body(oversized)
    assert isinstance(capped, bytes)
    assert len(capped) == MAX_ERROR_RESPONSE_BODY_BYTES
    assert capped == oversized[:MAX_ERROR_RESPONSE_BODY_BYTES]


def test_normalize_error_response_body_caps_oversized_str():
    oversized = "z" * (MAX_ERROR_RESPONSE_BODY_BYTES + 50)
    capped = normalize_error_response_body(oversized)
    assert isinstance(capped, str)
    assert len(capped.encode("utf-8")) <= MAX_ERROR_RESPONSE_BODY_BYTES
    assert capped == oversized[:MAX_ERROR_RESPONSE_BODY_BYTES]


def test_normalize_error_response_body_passes_through_other_types():
    payload = {"hosts": {"0": {"name": ["already exists"]}}}
    assert normalize_error_response_body(payload) is payload
    assert normalize_error_response_body(42) == 42


def test_normalize_error_response_body_parses_json_before_byte_cap():
    """Oversized JSON must be parsed whole; truncating first would break the payload."""
    payload = {"hosts": {str(i): {"name": ["err " + ("x" * 200)]} for i in range(400)}}
    body = json.dumps(payload)
    assert len(body.encode("utf-8")) > MAX_ERROR_RESPONSE_BODY_BYTES

    assert normalize_error_response_body(body) == payload
    assert normalize_error_response_body(body.encode("utf-8")) == payload


def test_normalize_error_response_body_utf8_cap_stays_within_byte_limit():
    """Cutting inside a multibyte character must not re-encode past the cap."""
    body = ("a" * (MAX_ERROR_RESPONSE_BODY_BYTES - 1)) + "€"
    assert len(body.encode("utf-8")) > MAX_ERROR_RESPONSE_BODY_BYTES

    capped = normalize_error_response_body(body)
    assert isinstance(capped, str)
    assert len(capped.encode("utf-8")) <= MAX_ERROR_RESPONSE_BODY_BYTES

    ascii_only = "b" * (MAX_ERROR_RESPONSE_BODY_BYTES + 10)
    ascii_capped = normalize_error_response_body(ascii_only)
    assert len(ascii_capped.encode("utf-8")) <= MAX_ERROR_RESPONSE_BODY_BYTES


def test_http_error_without_response_returns_api_error_with_no_status():
    error = requests.exceptions.HTTPError("request failed without a response")

    classified = classify_exception(error, operation="find", resource="job_wait")

    assert isinstance(classified, APIError)
    assert classified.status_code is None
    assert classified.details["status_code"] is None


def test_http_error_preserves_complete_body_for_classification_without_500_byte_trim():
    detail = "x" * 1000
    body = json.dumps({"detail": detail})
    response = requests.Response()
    response.status_code = 404
    response._content = body.encode()
    error = requests.exceptions.HTTPError("404 Client Error", response=response)

    classified = classify_exception(error, operation="find", resource="job_wait")

    assert classified.response_body == body
    assert classified.details["response_body"] == {"detail": detail}


def test_get_error_response_body_decodes_bytes_from_details_and_response_body():
    error = Exception("request failed")
    error.details = {"response_body": b"\xffdetails"}
    assert get_error_response_body(error) == "�details"

    error.response_body = b"\xffresponse"
    assert get_error_response_body(error) == "�response"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"detail": "Not found."}, '{"detail": "Not found."}'),
        ([{"detail": "Not found."}], '[{"detail": "Not found."}]'),
    ],
)
def test_get_error_response_body_serializes_json_containers(body, expected):
    error = Exception("request failed")
    error.details = {"response_body": body}

    assert get_error_response_body(error) == expected


@pytest.mark.parametrize(
    "body",
    [
        {"detail": "x" * 1100},
        ["x" * 1100],
        '{"detail": "' + "x" * 1100 + '"}',
        b'{"detail": "' + b"x" * 1100 + b'"}',
        "x" * 1100,
    ],
)
def test_format_error_response_body_preserves_long_values_after_string_conversion(body):
    error = Exception("request failed")
    error.details = {"response_body": body}

    formatted_body = format_error_response_body(error)

    assert len(formatted_body) > 1000
    assert "x" * 1100 in formatted_body
