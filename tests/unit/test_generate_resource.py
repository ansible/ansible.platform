"""Tests for the resource generator templates."""

from types import SimpleNamespace

from tools.generate_resource import ResourceSpec, gen_action, gen_module


def _spec_for(tag, path_prefix):
    return {
        "paths": {
            f"{path_prefix}/{tag}/": {
                "get": {"tags": [tag]},
                "post": {"tags": [tag]},
            },
            f"{path_prefix}/{tag}/{{id}}/": {
                "get": {"tags": [tag]},
                "patch": {"tags": [tag]},
                "delete": {"tags": [tag]},
            },
        }
    }


def test_resource_spec_scopes_enforced_capability_to_supported_gateway_names():
    supported = ResourceSpec("organizations", _spec_for("organizations", "/api/gateway/v1"))
    unsupported = ResourceSpec("applications", _spec_for("applications", "/api/gateway/v1"))
    controller = ResourceSpec("projects", _spec_for("projects", "/api/controller/v2"))

    assert supported.supports_enforced
    assert not unsupported.supports_enforced
    assert not controller.supports_enforced


def test_generated_module_uses_the_matching_state_fragment():
    common = {
        "name": "application",
        "class_prefix": "Application",
        "service_label": "gateway",
        "lookup_field": "name",
        "required_fields": [],
        "writable_fields": [],
        "properties": {},
    }

    crud_module = gen_module(SimpleNamespace(**common, supports_enforced=False))
    enforced_data = {**common, "name": "organization", "supports_enforced": True}
    enforced_module = gen_module(SimpleNamespace(**enforced_data))

    assert "ansible.platform.state_crud" in crud_module
    assert "ansible.platform.state\n" in enforced_module
    assert "ansible.platform.state_crud" not in enforced_module


def test_gateway_generated_action_resolves_enforced_resource_id_before_update():
    resource = SimpleNamespace(
        name="organization",
        class_prefix="Organization",
        service_label="gateway",
        supports_enforced=True,
        lookup_field="name",
    )

    generated = gen_action(resource)
    compile(generated, "<generated gateway action>", "exec")

    lookup = 'if operation == "enforced" and not resource.id:'
    update = 'if operation == "enforced":\n                operation = "update"'

    assert lookup in generated
    assert 'operation="find"' in generated
    assert 'ansible_data={"name": getattr(resource, "name")}' in generated
    assert "{res.lookup_field}" not in generated
    assert 'operation = "create"' in generated
    assert generated.index(lookup) < generated.index(update)


def test_non_gateway_generated_action_does_not_add_enforced_state():
    resource = SimpleNamespace(
        name="widget",
        class_prefix="Widget",
        service_label="controller",
        supports_enforced=False,
        lookup_field="name",
    )

    generated = gen_action(resource)
    compile(generated, "<generated controller action>", "exec")

    assert 'if operation == "enforced"' not in generated


def test_unsupported_gateway_generated_action_does_not_add_enforced_state():
    resource = SimpleNamespace(
        name="application",
        class_prefix="Application",
        service_label="gateway",
        supports_enforced=False,
        lookup_field="name",
    )

    generated = gen_action(resource)
    compile(generated, "<generated unsupported gateway action>", "exec")

    assert 'if operation == "enforced"' not in generated
