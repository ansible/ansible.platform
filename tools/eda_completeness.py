"""Compare EDA module documentation and declared wire operations with live OpenAPI metadata."""

from importlib import import_module

EDA_PREFIX = "/api/eda/v1"
_WRITE_METHODS = {"POST", "PUT", "PATCH"}

# Public options that the transforms rename before building a request. None
# denotes a lookup, polling option or action selector, not a request body field.
_OPTION_FIELDS = {
    "decision_environment": {"credential": "eda_credential_id", "organization": "organization_id"},
    "eda_credential": {"credential_type": "credential_type_id", "organization": "organization_id"},
    "eda_credential_input_source": {"organization": "organization_id"},
    "eda_credential_type": {"test_inputs": "inputs", "test_metadata": "metadata"},
    "eda_project": {
        "credential": "eda_credential_id",
        "signature_validation_credential": "signature_validation_credential_id",
        "organization": "organization_id",
        "sync": None,
        "wait": None,
    },
    "event_stream": {"credential": "eda_credential_id", "organization": "organization_id", "headers": "additional_data_headers", "forward_events": "test_mode"},
    "rulebook_activation": {
        "project": None,  # scopes the rulebook lookup
        "restart": None,
        "rulebook": "rulebook_id",
        "extra_vars": "extra_var",
        "decision_environment": "decision_environment_id",
        "awx_token": "awx_token_id",
        "organization": "organization_id",
        "event_streams": "source_mappings",
        "rule_engine_credential": "rule_engine_credential_id",
        "enabled": "is_enabled",
    },
}


# Only ignore the indicated side of a field difference on this exact operation.
# EDA projects support only Git. The activation module exposes no pod
# overrides and uses the authenticated user.
_POD_FIELDS = {"k8s_pod_annotations", "k8s_pod_labels", "k8s_pod_node_selector", "k8s_pod_service_account_name", "k8s_pod_tolerations"}
_API_ONLY = {
    ("eda_project", "POST", "/projects/"): {"scm_type"},
    ("rulebook_activation", "POST", "/activations/"): _POD_FIELDS,
    ("rulebook_activation", "PATCH", "/activations/{id}/"): _POD_FIELDS | {"user"},
}
# The credential module sends credential_type_id on both POST and PATCH,
# but the update schema does not list it as writable.
_MODULE_ONLY = {("eda_credential", "PATCH", "/eda-credentials/{id}/"): {"credential_type_id"}}


def _resolve(spec, node):
    """Follow local OpenAPI references only; never fetch a URL from the schema."""
    seen = set()
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not ref.startswith("#/components/") or ref in seen:
            raise ValueError(f"unsupported or cyclic reference: {ref}")
        seen.add(ref)
        node = spec
        for key in ref[2:].split("/"):
            node = node[key]
    if not isinstance(node, dict):
        raise ValueError("expected a schema object")
    return node


def _properties(spec, schema, ancestors=()):
    schema = _resolve(spec, schema)
    if id(schema) in ancestors:
        raise ValueError("cyclic request schema")
    if "properties" not in schema and "allOf" not in schema:
        raise ValueError("expected an object request schema with named properties")
    fields = {}
    for part in schema.get("allOf", []):
        fields.update(_properties(spec, part, (*ancestors, id(schema))))
    fields.update(schema.get("properties", {}))
    return fields


def _differences(expected, actual, missing_label, extra_label, *, allowed_missing=(), allowed_extra=()):
    for names, label in (((expected - actual).difference(allowed_missing), missing_label), ((actual - expected).difference(allowed_extra), extra_label)):
        if names:
            yield f"{label}: {', '.join(sorted(names))}"


def check_eda_module(name, module_options, spec):
    """Return operation-specific completeness failures without issuing any API writes."""
    # Import from the checkout, not an installed collection: Tekton runs this
    # checker directly from a clone without installing ansible.platform.
    model = import_module(f"plugins.plugin_utils.api.eda.v1.{name}")
    mixin = getattr(model, "".join(part.capitalize() for part in name.split("_")) + "TransformMixin_v1")
    operations = mixin.get_endpoint_operations()
    if not operations:
        raise ValueError("no endpoint operations declared")

    errors = []
    declared = set()
    paths = spec["paths"]
    for op in operations.values():
        label = f"{op.method} {op.path}"
        if not op.path.startswith(EDA_PREFIX + "/"):
            errors.append(f"{label}: expected an EDA v1 operation")
            continue
        # EDA publishes paths relative to its OpenAPI server URL. Also accept
        # schemas that include the service prefix in each path.
        endpoint = paths.get(op.path, paths.get(op.path.removeprefix(EDA_PREFIX), {}))
        operation = endpoint.get(op.method.lower())
        if op.method in _WRITE_METHODS:
            declared.update(op.fields)
        if not isinstance(operation, dict):
            errors.append(f"{label}: operation missing from EDA schema")
            continue
        if op.method not in _WRITE_METHODS:
            continue
        try:
            fields = set()
            if "requestBody" in operation:
                body = _resolve(spec, operation["requestBody"])
                properties = _properties(spec, body["content"]["application/json"]["schema"])
                fields = {key for key, field in properties.items() if not _resolve(spec, field).get("readOnly")}
        except (KeyError, ValueError) as exc:
            errors.append(f"{label}: invalid request schema: {exc}")
            continue
        key = (name, op.method, op.path.removeprefix(EDA_PREFIX))
        for diff in _differences(
            set(op.fields),
            fields,
            "not writable in API",
            "writable in API but not declared by module",
            allowed_missing=_MODULE_ONLY.get(key, ()),
            allowed_extra=_API_ONLY.get(key, ()),
        ):
            errors.append(f"{label}: {diff}")

    aliases = _OPTION_FIELDS.get(name, {})
    documented = {aliases.get(key, key) for key in module_options if key not in {"state", "new_name", "copy_from", "update_secrets"}}
    documented.discard(None)
    errors.extend(_differences(documented, declared, "documented but not sent by a module operation", "module payload field without a documented option"))
    return errors
