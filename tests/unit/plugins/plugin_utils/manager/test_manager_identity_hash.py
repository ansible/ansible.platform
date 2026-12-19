# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Tests that persistent-manager socket identity includes TLS trust policy.

The effective CA bundle and verify_ssl flag are baked into the manager
subprocess at spawn time. If they are omitted from the socket-path hash, a
later task that changes aap_ca_bundle, aap_validate_certs, or task-level
REQUESTS_CA_BUNDLE reuses a stale manager and the new trust policy silently
does not apply.
"""

from __future__ import absolute_import, division, print_function

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import ProcessManager
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig


class TestManagerIdentityHash(unittest.TestCase):
    def _config(self, **kwargs):
        defaults = {
            "base_url": "https://gw.example",
            "username": "user",
            "password": "pass",
            "oauth_token": None,
            "verify_ssl": True,
            "ca_bundle": None,
        }
        defaults.update(kwargs)
        return GatewayConfig(**defaults)

    def _socket_path(self, socket_dir, task_env=None, **kwargs):
        info = ProcessManager.generate_connection_info(
            identifier="testhost",
            socket_dir=socket_dir,
            gateway_config=self._config(**kwargs),
            task_env=task_env,
        )
        return info.socket_path

    def test_retry_settings_participate_in_identity(self):
        configs = [self._config(), self._config(max_retries=0), self._config(max_retries=0, retry_backoff_factor=3)]
        self.assertEqual(len({ProcessManager.manager_identity_hash(config) for config in configs}), len(configs))

    @patch.dict("os.environ", {}, clear=True)
    def test_same_identity_reuses_socket_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            socket_dir = Path(tmp)
            first = self._socket_path(socket_dir, ca_bundle="/ca.pem")
            second = self._socket_path(socket_dir, ca_bundle="/ca.pem")
            self.assertEqual(first, second)

    @patch.dict("os.environ", {}, clear=True)
    def test_different_ca_bundle_yields_different_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            socket_dir = Path(tmp)
            with_a = self._socket_path(socket_dir, ca_bundle="/ca-a.pem")
            with_b = self._socket_path(socket_dir, ca_bundle="/ca-b.pem")
            self.assertNotEqual(with_a, with_b)

    @patch.dict("os.environ", {}, clear=True)
    def test_ca_bundle_vs_none_yields_different_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            socket_dir = Path(tmp)
            with_bundle = self._socket_path(socket_dir, ca_bundle="/ca.pem")
            without_bundle = self._socket_path(socket_dir, ca_bundle=None)
            self.assertNotEqual(with_bundle, without_bundle)

    @patch.dict("os.environ", {}, clear=True)
    def test_different_verify_ssl_yields_different_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            socket_dir = Path(tmp)
            verified = self._socket_path(socket_dir, ca_bundle="/ca.pem", verify_ssl=True)
            skipped = self._socket_path(socket_dir, ca_bundle="/ca.pem", verify_ssl=False)
            self.assertNotEqual(verified, skipped)

    @patch.dict("os.environ", {}, clear=True)
    def test_different_password_still_yields_different_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            socket_dir = Path(tmp)
            first = self._socket_path(socket_dir, password="a")
            second = self._socket_path(socket_dir, password="b")
            self.assertNotEqual(first, second)

    @patch.dict("os.environ", {}, clear=True)
    def test_identity_hash_includes_bundle_and_verify(self):
        baseline = ProcessManager.manager_identity_hash(self._config())
        different_bundle = ProcessManager.manager_identity_hash(self._config(ca_bundle="/other.pem"))
        different_verify = ProcessManager.manager_identity_hash(self._config(verify_ssl=False))
        same = ProcessManager.manager_identity_hash(self._config())

        self.assertEqual(baseline, same)
        self.assertNotEqual(baseline, different_bundle)
        self.assertNotEqual(baseline, different_verify)
        self.assertNotEqual(different_bundle, different_verify)
        self.assertEqual(len(baseline), 8)

    @patch.dict("os.environ", {}, clear=True)
    def test_task_env_requests_ca_bundle_yields_different_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            socket_dir = Path(tmp)
            inventory_only = self._socket_path(socket_dir, ca_bundle="/inventory-ca.pem")
            task_override = self._socket_path(
                socket_dir,
                ca_bundle="/inventory-ca.pem",
                task_env={"REQUESTS_CA_BUNDLE": "/task-ca.pem"},
            )
            self.assertNotEqual(inventory_only, task_override)

    @patch.dict("os.environ", {}, clear=True)
    def test_different_task_env_bundles_yield_different_sockets(self):
        with tempfile.TemporaryDirectory() as tmp:
            socket_dir = Path(tmp)
            first = self._socket_path(socket_dir, task_env={"REQUESTS_CA_BUNDLE": "/task-a.pem"})
            second = self._socket_path(socket_dir, task_env={"REQUESTS_CA_BUNDLE": "/task-b.pem"})
            self.assertNotEqual(first, second)

    @patch.dict("os.environ", {"REQUESTS_CA_BUNDLE": "/shell-ca.pem"}, clear=True)
    def test_shell_requests_ca_bundle_overrides_inventory_in_identity(self):
        inventory_a = ProcessManager.manager_identity_hash(self._config(ca_bundle="/inventory-a.pem"))
        inventory_b = ProcessManager.manager_identity_hash(self._config(ca_bundle="/inventory-b.pem"))
        self.assertEqual(inventory_a, inventory_b)

    @patch.dict("os.environ", {"REQUESTS_CA_BUNDLE": "/shell-ca.pem"}, clear=True)
    def test_shell_requests_ca_bundle_overrides_task_env_in_identity(self):
        with_task = ProcessManager.manager_identity_hash(
            self._config(ca_bundle="/inventory-ca.pem"),
            task_env={"REQUESTS_CA_BUNDLE": "/task-ca.pem"},
        )
        without_task = ProcessManager.manager_identity_hash(self._config(ca_bundle="/inventory-ca.pem"))
        self.assertEqual(with_task, without_task)

    def test_tunnel_spec_changes_identity(self):
        """A tunnel manager must not be reused by a connection that wants a direct one.

        The proxy is fixed when the manager starts and cannot be changed in a
        running process, so the two must resolve to different socket paths.
        """
        direct = ProcessManager.manager_identity_hash(self._config())
        tunnel = ProcessManager.manager_identity_hash(self._config(tunnel_ssh_host="jump.example.com"))
        self.assertNotEqual(direct, tunnel)

    def test_different_tunnel_destinations_differ(self):
        one = ProcessManager.manager_identity_hash(self._config(tunnel_ssh_host="jump-a.example.com"))
        two = ProcessManager.manager_identity_hash(self._config(tunnel_ssh_host="jump-b.example.com"))
        self.assertNotEqual(one, two)

    def test_identical_tunnel_spec_still_reuses_manager(self):
        """Persistence must survive: the same spec has to hash the same."""
        args = {"tunnel_ssh_host": "jump.example.com", "tunnel_ssh_args": "-o BatchMode=yes"}
        self.assertEqual(
            ProcessManager.manager_identity_hash(self._config(**args)),
            ProcessManager.manager_identity_hash(self._config(**args)),
        )

    def test_equivalent_quoting_hashes_identically(self):
        """Spacing and quoting style must not change the identity."""
        compact = ProcessManager.manager_identity_hash(self._config(tunnel_ssh_host="jump.example.com", tunnel_ssh_args="-o BatchMode=yes -i /k"))
        spaced = ProcessManager.manager_identity_hash(self._config(tunnel_ssh_host="jump.example.com", tunnel_ssh_args="  -o   BatchMode=yes   -i   /k  "))
        quoted = ProcessManager.manager_identity_hash(
            self._config(
                tunnel_ssh_host="jump.example.com",
                tunnel_ssh_args='-o "ProxyCommand=ssh -W %h:%p j" -o BatchMode=yes',
            )
        )
        self.assertEqual(compact, spaced)
        self.assertNotEqual(compact, quoted)

    def test_toggling_tunnel_yields_distinct_socket_paths(self):
        """Both transitions land on a fresh manager instead of a stale one."""
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for host in (None, "jump.example.com", None):
                paths.append(
                    str(
                        ProcessManager.generate_connection_info(
                            identifier="gw",
                            socket_dir=Path(tmp),
                            gateway_config=self._config(tunnel_ssh_host=host),
                        ).socket_path
                    )
                )
        self.assertNotEqual(paths[0], paths[1])  # off -> on
        self.assertNotEqual(paths[1], paths[2])  # on -> off
        self.assertEqual(paths[0], paths[2])  # same spec reuses the same manager


if __name__ == "__main__":
    unittest.main()
