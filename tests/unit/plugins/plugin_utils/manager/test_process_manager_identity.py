# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Tests for persistent-manager identity isolation."""

from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import ProcessManager
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig


def test_manager_identity_includes_gateway_url():
    first = GatewayConfig(base_url="https://one.example", username="admin", password="secret")
    second = GatewayConfig(base_url="https://two.example", username="admin", password="secret")

    assert ProcessManager.manager_identity_hash(first) != ProcessManager.manager_identity_hash(second)


def test_manager_identity_ignores_trailing_gateway_url_slashes():
    first = GatewayConfig(base_url="https://gateway.example/aap")
    second = GatewayConfig(base_url="https://gateway.example/aap///")

    assert ProcessManager.manager_identity_hash(first) == ProcessManager.manager_identity_hash(second)
