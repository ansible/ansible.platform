"""Tests for the resource generator templates."""

from types import SimpleNamespace

from tools.generate_resource import gen_action


def test_gateway_generated_action_resolves_enforced_resource_id_before_update():
    resource = SimpleNamespace(name="widget", class_prefix="Widget", service_label="gateway", lookup_field="name")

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
    resource = SimpleNamespace(name="widget", class_prefix="Widget", service_label="controller", lookup_field="name")

    generated = gen_action(resource)
    compile(generated, "<generated controller action>", "exec")

    assert 'if operation == "enforced"' not in generated
