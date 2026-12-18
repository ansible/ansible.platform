# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Tests for per-play persistent-manager scoping."""

from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import ProcessManager
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig


def test_manager_scope_separates_concurrent_playbooks():
    config = GatewayConfig(base_url="https://gateway.example", username="admin", password="secret")

    first = ProcessManager.manager_identity_hash(config, manager_scope="1001")
    second = ProcessManager.manager_identity_hash(config, manager_scope="1002")

    assert first != second


def test_same_play_scope_reuses_identity():
    config = GatewayConfig(base_url="https://gateway.example", username="admin", password="secret")

    assert ProcessManager.manager_identity_hash(config, manager_scope="1001") == ProcessManager.manager_identity_hash(config, manager_scope="1001")
