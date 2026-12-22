"""Run the completeness entry point against stubbed service responses."""

import json
import runpy
import shutil
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests


@pytest.fixture
def run_check(tmp_path, monkeypatch):
    # Keep the Gateway checks empty and exercise one real EDA action module.
    root = tmp_path / "collection"
    (root / "tests").mkdir(parents=True)
    script = root / "tests/test_completeness.py"
    shutil.copyfile(Path(__file__).resolve().parents[1] / "test_completeness.py", script)
    (root / "meta").mkdir()
    (root / "meta/runtime.yml").write_text("action_groups: {eda: [rulebook_activation_copy]}")
    (root / "plugins/modules").mkdir(parents=True)
    module_file = Path(__file__).resolve().parents[2] / "plugins/modules/rulebook_activation_copy.py"
    shutil.copyfile(module_file, root / "plugins/modules" / module_file.name)
    (tmp_path / "container-startup.yml").write_text("gateway_host: https://gateway\ngateway_admin_username: admin\ngateway_admin_password: test\n")
    monkeypatch.setattr(sys, "path", sys.path.copy())  # The script appends its collection root.
    session = Mock()
    monkeypatch.setattr(requests, "Session", lambda: session)
    session.options.return_value.json.return_value = {}

    def run(
        controller=200,
        eda=200,
        schema_status=200,
        fields=("name",),
        *,
        controller_body='{"jobs": "/api/controller/v2/jobs/"}',
        eda_status_body='{"status": "good"}',
    ):
        spec = {
            "paths": {
                "/activations/": {"get": {}},
                "/activations/{id}/copy/": {"post": {"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Copy"}}}}}},
            },
            "components": {"schemas": {"Copy": {"type": "object", "properties": {key: {"type": "string"} for key in fields}}}},
        }
        responses = {
            "https://gateway/api/gateway/v1/": (200, "{}"),
            "https://gateway/api/controller/v2/": (controller, controller_body),
            "https://gateway/api/eda/v1/status/": (eda, eda_status_body),
            "https://gateway/api/eda/v1/openapi.json": (schema_status, json.dumps(spec)),
        }

        def get(url, **kwargs):
            status, body = responses[url]
            if isinstance(status, Exception):
                raise status
            response = Mock(status_code=status, json=lambda: json.loads(body))
            if status >= 400:
                response.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status}")
            return response

        session.get.side_effect = get
        with pytest.raises(SystemExit) as result:
            runpy.run_path(str(script))
        return result.value.code

    return run


@pytest.mark.parametrize(("controller", "eda"), [(200, 200), (404, 404), (200, 503), (404, 200), (200, requests.Timeout("timed out"))])
def test_completeness_checks_available_services(run_check, controller, eda):
    assert run_check(controller, eda) == 0


def test_reachable_eda_requires_a_valid_schema_even_without_controller(run_check, capsys):
    assert run_check(schema_status=404) == "Cannot read EDA OpenAPI schema: HTTP 404"
    assert run_check(controller=404, fields=("replacement",)) == 255
    output = capsys.readouterr().out
    assert "rulebook_activation_copy: POST /api/eda/v1/activations/{id}/copy/: not writable in API: name" in output
    assert "writable in API but not declared by module: replacement" in output


@pytest.mark.parametrize("body", ["", "not JSON", "null"])
def test_eda_status_probe_uses_only_http_status(run_check, body):
    assert run_check(eda_status_body=body, fields=("replacement",)) == 255


@pytest.mark.parametrize("body", ["", "not JSON", "{}", "[]", "null"])
def test_reachable_controller_requires_an_endpoint_map(run_check, body):
    assert run_check(controller_body=body).startswith("Cannot read Controller API endpoints")
