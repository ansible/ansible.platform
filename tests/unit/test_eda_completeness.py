"""EDA schema comparisons use the checkout's real declared wire operations."""

from copy import deepcopy

import yaml

from plugins.modules.event_stream import DOCUMENTATION
from tools.eda_completeness import check_eda_module


def test_event_stream_field_aliases_read_only_and_per_operation_drift():
    options = yaml.safe_load(DOCUMENTATION)["options"]
    fields = dict.fromkeys(("name", "organization_id", "eda_credential_id", "uuid", "test_mode", "additional_data_headers"), {"type": "string"})
    fields["id"] = {"readOnly": True}
    schema = {"type": "object", "properties": fields}
    body = {"requestBody": {"content": {"application/json": {"schema": schema}}}}
    update = deepcopy(body)
    detail = "/event-streams/{id}/"
    spec = {"paths": {"/event-streams/": {"post": body, "get": {}}, detail: {"patch": update, "get": {}, "delete": {}}}}
    assert check_eda_module("event_stream", options, spec) == []

    # POST still accepts test_mode. That must not conceal a read-only PATCH field.
    update["requestBody"]["content"]["application/json"]["schema"]["properties"]["test_mode"] = {"readOnly": True}
    del spec["paths"][detail]["delete"]
    errors = check_eda_module("event_stream", {**options, "made_up_option": {}}, spec)
    assert set(errors) == {
        "PATCH /api/eda/v1/event-streams/{id}/: not writable in API: test_mode",
        "DELETE /api/eda/v1/event-streams/{id}/: operation missing from EDA schema",
        "documented but not sent by a module operation: made_up_option",
    }


def test_copy_checks_the_detail_action_not_the_list_or_a_concrete_id():
    name = "rulebook_activation_copy"
    options = {"copy_from", "name", "state"}
    spec = {"paths": {"/activations/": {"get": {}, "post": {}}}}
    assert check_eda_module(name, options, spec) == ["POST /api/eda/v1/activations/{id}/copy/: operation missing from EDA schema"]

    path = "/activations/{id}/copy/"
    spec["paths"][path] = {"post": {"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Missing"}}}}}}
    assert "invalid request schema" in check_eda_module(name, options, spec)[0]


def test_schema_exceptions_do_not_hide_the_same_field_on_another_operation():
    def body(*fields):
        return {"requestBody": {"content": {"application/json": {"schema": {"properties": {field: {} for field in fields}}}}}}

    fields = ("name", "description", "organization_id", "inputs")
    create = body(*fields)
    update = body(*fields, "unexpected")
    spec = {"paths": {"/eda-credentials/": {"post": create}, "/eda-credentials/{id}/": {"patch": update}}}
    errors = check_eda_module("eda_credential", {}, spec)
    assert "POST /api/eda/v1/eda-credentials/: not writable in API: credential_type_id" in errors
    assert not any(error.startswith("PATCH") and "credential_type_id" in error for error in errors)
    assert "PATCH /api/eda/v1/eda-credentials/{id}/: writable in API but not declared by module: unexpected" in errors

    project = body("scm_type", "unexpected")
    spec = {"paths": {"/projects/": {"post": project}, "/projects/{id}/": {"patch": project}}}
    errors = check_eda_module("eda_project", {}, spec)
    assert "POST /api/eda/v1/projects/: writable in API but not declared by module: unexpected" in errors
    assert "PATCH /api/eda/v1/projects/{id}/: writable in API but not declared by module: scm_type, unexpected" in errors
