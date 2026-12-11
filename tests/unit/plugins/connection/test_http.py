# (c) 2026 Red Hat Inc.
#
# This file is part of Ansible
#
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Unit tests for the platform connection plugin (AAP-67324: persistent vs direct mode).

Run with pytest (from collection root; requires ansible-core installed):
  pytest tests/unit/plugins/connection/test_http.py -v

Or with tox-ansible (recommended for CI / version matrix):
  tox -f unit --ansible -p auto --conf tox-ansible.ini

Covers:
- get_client() dispatcher: routes to _get_direct_client (direct/ephemeral) or _get_persistent_client
  based on connection option 'persistent' or variables ansible_platform_use_persistent_connection /
  ansible_platform_persistent.
- Direct mode: returns (client, None); no facts stored.
- Persistent mode: returns (client, facts_dict) with platform_manager_socket and platform_manager_authkey.
"""

from __future__ import absolute_import, division, print_function

import base64
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import pytest
from ansible_collections.ansible.platform.plugins.connection.http import Connection
from ansible_collections.ansible.platform.plugins.plugin_utils.manager import manager_process
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import ProcessManager
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.rpc_client import ManagerRPCClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.tunnel import PlatformTunnel

HTTP_MODULE = "ansible_collections.ansible.platform.plugins.connection.http"


@pytest.mark.parametrize("proxy_auth", [b"", b"Basic invalid", b"Basic \xff"])
def test_tunnel_rejects_bad_credentials_before_starting_ssh(proxy_auth):
    tunnel = PlatformTunnel("gateway.invalid", 443, auth_token="test-token")
    client, proxy = socket.socketpair()
    with client, proxy, patch.object(tunnel, "_spawn") as spawn:
        client.settimeout(2)
        header = b"Proxy-Authorization: " + proxy_auth + b"\r\n" if proxy_auth else b""
        client.sendall(b"CONNECT gateway.invalid:443 HTTP/1.1\r\n" + header + b"\r\n")
        tunnel._handle(proxy)
        assert client.recv(4096).startswith(b"HTTP/1.1 407 Proxy Authentication Required\r\n")
        spawn.assert_not_called()


def test_authenticated_http_proxy_removes_proxy_authorization_from_forwarded_request():
    token = base64.b64encode(b"tunnel:test-token")
    tunnel = PlatformTunnel("gateway.invalid", 80, auth_token="test-token")
    client, proxy = socket.socketpair()
    child = MagicMock()
    child.poll.return_value = 0
    with client, proxy, patch.object(tunnel, "_spawn", return_value=child), patch.object(tunnel, "_relay") as relay:
        client.sendall(
            b"POST http://gateway.invalid/settings/?page=2 HTTP/1.1\r\n"
            b"Host: gateway.invalid\r\n"
            b"Proxy-Authorization: Basic " + token + b"\r\n"
            b"Authorization: Bearer gateway-token\r\nContent-Length: 7\r\n\r\npayload"
        )
        tunnel._handle(proxy)

    proxy_socket, ssh_child, forwarded = relay.call_args.args
    assert proxy_socket is proxy
    assert ssh_child is child
    assert relay.call_args.kwargs["upstream_remaining"] == 0
    assert forwarded.startswith(b"POST /settings/?page=2 HTTP/1.1\r\n")
    assert b"authorization: Bearer gateway-token\r\n" in forwarded
    assert forwarded.endswith(b"\r\n\r\npayload")
    assert b"proxy-authorization:" not in forwarded.lower()
    assert token not in forwarded


@pytest.mark.parametrize("target", [b"CONNECT gateway.invalid:80", b"GET http://gateway.invalid/"])
@pytest.mark.parametrize("header", [b"\tcontinued", b"Host : gateway.invalid", b"X-Test: bad\x00value"])
def test_tunnel_rejects_malformed_headers(target, header):
    tunnel = PlatformTunnel("gateway.invalid", 80)
    client, proxy = socket.socketpair()
    with client, proxy, patch.object(tunnel, "_spawn") as spawn:
        client.settimeout(2)
        client.sendall(target + b" HTTP/1.1\r\n" + header + b"\r\n\r\n")
        tunnel._handle(proxy)
        assert client.recv(4096).startswith(b"HTTP/1.1 400 Bad Request\r\n")
        spawn.assert_not_called()


@pytest.mark.parametrize(
    "headers_and_body",
    [
        b"Content-Length: 0\r\nContent-Length: 0\r\n\r\n",
        b"Content-Length: invalid\r\n\r\n",
        b"Transfer-Encoding: chunked\r\n\r\n",
        b"Content-Length: 1\r\n\r\nabc",
    ],
)
def test_plain_http_requires_unambiguous_body_framing(headers_and_body):
    tunnel = PlatformTunnel("gateway.invalid", 80)
    client, proxy = socket.socketpair()
    with client, proxy, patch.object(tunnel, "_spawn") as spawn:
        client.settimeout(2)
        client.sendall(b"POST http://gateway.invalid/ HTTP/1.1\r\n" + headers_and_body)
        tunnel._handle(proxy)
        assert client.recv(4096).startswith(b"HTTP/1.1 400 Bad Request\r\n")
        spawn.assert_not_called()


def test_plain_http_relays_body_arriving_after_headers():
    command = """\
import sys
while sys.stdin.buffer.readline() != b"\\r\\n":
    pass
sys.stdout.buffer.write(b"ready")
sys.stdout.buffer.flush()
sys.stdout.buffer.write(sys.stdin.buffer.read(7))
"""
    tunnel = PlatformTunnel("gateway.invalid", 80, channel_command=[sys.executable, "-c", command])
    client, proxy = socket.socketpair()
    worker = threading.Thread(target=tunnel._handle, args=(proxy,), daemon=True)
    worker.start()
    try:
        with client, client.makefile("rb") as stream:
            client.settimeout(3)
            client.sendall(b"POST http://gateway.invalid/ HTTP/1.1\r\nContent-Length: 7\r\n\r\n")
            assert stream.read(5) == b"ready"
            client.sendall(b"payload")
            assert stream.read() == b"payload"
    finally:
        tunnel.stop()
        worker.join(timeout=3)
    assert not worker.is_alive()


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_manager_uses_authenticated_tunnel_without_forwarding_proxy_credentials(monkeypatch, tmp_path, scheme):
    received = []

    class Gateway(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            received.append(self.headers)
            payload = b'{"custom_login_info":"through the tunnel"}'
            self.send_response(200)
            self.send_header("X-API-Version", "1")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    if scheme == "https":
        cert = tmp_path / "ca.pem"
        key = tmp_path / "key.pem"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=gateway.invalid",
                "-addext",
                "subjectAltName=DNS:gateway.invalid",
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            capture_output=True,
        )
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(cert))
    with ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as server:
        if scheme == "https":
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        ssh = tmp_path / "ssh"
        ssh.write_text(
            f"""#!{sys.executable}
import os
import socket
import sys
import threading

if "-W" not in sys.argv:
    sys.exit(0)
with socket.create_connection(("127.0.0.1", {server.server_port})) as remote:
    def forward():
        while data := os.read(0, 65536):
            remote.sendall(data)
    threading.Thread(target=forward, daemon=True).start()
    while data := remote.recv(65536):
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
""",
            encoding="utf-8",
        )
        ssh.chmod(0o700)
        monkeypatch.setenv("PATH", str(tmp_path) + ":/usr/bin")
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        monkeypatch.setenv("NO_PROXY", "gateway.invalid")
        monkeypatch.setenv("HTTPS_PROXY", "http://ambient.invalid:1")
        monkeypatch.setenv("HTTP_PROXY", "http://ambient.invalid:1")
        config = GatewayConfig(
            base_url=f"{scheme}://gateway.invalid:{server.server_port}",
            username="test",
            password="test",
            request_timeout=2,
            max_retries=0,
            tunnel_ssh_host="ssh-alias",
        )
        script = Path(manager_process.__file__)
        # Requests captures urllib's getproxies callable when imported.
        bootstrap = tmp_path / "manager_bootstrap.py"
        bootstrap.write_text(f"import requests\nimport runpy\nrunpy.run_path({str(script)!r}, run_name='__main__')\n", encoding="utf-8")
        # AF_UNIX paths have a small OS limit, so use a short socket directory.
        with TemporaryDirectory(prefix="pr427-", dir="/tmp") as directory:
            rpc = Path(directory) / "rpc"
            manager = ProcessManager.spawn_manager_process(
                script_path=bootstrap,
                socket_dir=directory,
                socket_path=str(rpc),
                identifier="test",
                gateway_config=config,
                authkey_b64="dGVzdA==",
            )
            try:
                deadline = time.monotonic() + 10
                while not rpc.is_socket() and manager.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                assert rpc.is_socket()
                client = ManagerRPCClient(config.base_url, str(rpc), b"test")
                for _request in range(2):
                    assert client.execute("find", "settings", {})["settings"]["custom_login_info"] == "through the tunnel"
                assert len(received) >= 2
                assert all("Proxy-Authorization" not in headers for headers in received)
            finally:
                manager.terminate()
                try:
                    manager.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    manager.kill()
                    manager.wait(timeout=2)
                server.shutdown()
                thread.join(timeout=2)


def _make_connection():
    """Create a Connection instance with minimal mocks for testing get_client().

    ConnectionBase.__init__ calls get_shell_plugin(shell_type=play_context.shell, executable=...).
    Ansible's loader expects real strings, not MagicMock, so we set .shell and .executable explicitly.
    """
    play_context = MagicMock()
    play_context.shell = "sh"
    play_context.executable = "/bin/sh"
    new_stdin = MagicMock()
    conn = Connection(play_context, new_stdin)
    conn._connected = True
    return conn


def _option_stub_with_persistent(value):
    """get_option stub for tests that only care about 'persistent'.

    Returns ``value`` for every option, as the previous blanket stub did, except
    the tunnel options: those must stay off, or get_client() opens an SSH tunnel
    the test never asked for.
    """

    tunnel_defaults = {"tunnel": False, "tunnel_ssh_host": None, "tunnel_ssh_args": ""}

    def _get(name):
        return tunnel_defaults[name] if name in tunnel_defaults else value

    return _get


def _make_gateway_config():
    """Minimal GatewayConfig for tests."""
    return GatewayConfig(base_url="https://example.com/", username="admin", password="secret")


# ---- Dispatcher: routing to persistent vs direct ----


def test_get_client_default_uses_direct_mode():
    """When persistent option is not set (or False), get_client routes to _get_direct_client."""
    conn = _make_connection()
    task_vars = {"inventory_hostname": "localhost"}
    gateway_config = _make_gateway_config()
    mock_direct = MagicMock(return_value=(MagicMock(), None))
    mock_persistent = MagicMock()

    with patch.object(conn, "get_option", side_effect=KeyError("persistent")):
        with patch.object(conn, "_get_direct_client", mock_direct):
            with patch.object(conn, "_get_persistent_client", mock_persistent):
                client, facts = conn.get_client(task_vars, gateway_config)

    mock_direct.assert_called_once_with(task_vars, gateway_config, task_env=None)
    mock_persistent.assert_not_called()
    assert facts is None


def test_get_client_persistent_option_true_routes_to_persistent():
    """When connection option persistent=True, get_client routes to _get_persistent_client."""
    conn = _make_connection()
    task_vars = {"inventory_hostname": "localhost"}
    gateway_config = _make_gateway_config()
    mock_client = MagicMock()
    mock_facts = {"platform_manager_socket": "/tmp/sock", "platform_manager_authkey": "key"}
    mock_direct = MagicMock()
    mock_persistent = MagicMock(return_value=(mock_client, mock_facts))

    with patch.object(conn, "get_option", side_effect=_option_stub_with_persistent(True)):
        with patch.object(conn, "_get_direct_client", mock_direct):
            with patch.object(conn, "_get_persistent_client", mock_persistent):
                client, facts = conn.get_client(task_vars, gateway_config)

    mock_persistent.assert_called_once_with(task_vars, gateway_config, task_env=None)
    mock_direct.assert_not_called()
    assert client is mock_client
    assert facts == mock_facts


def test_get_client_persistent_option_false_routes_to_direct():
    """When connection option persistent=False, get_client routes to _get_direct_client."""
    conn = _make_connection()
    task_vars = {"inventory_hostname": "localhost"}
    gateway_config = _make_gateway_config()
    mock_direct = MagicMock(return_value=(MagicMock(), None))
    mock_persistent = MagicMock()

    with patch.object(conn, "get_option", return_value=False):
        with patch.object(conn, "_get_direct_client", mock_direct):
            with patch.object(conn, "_get_persistent_client", mock_persistent):
                client, facts = conn.get_client(task_vars, gateway_config)

    mock_direct.assert_called_once_with(task_vars, gateway_config, task_env=None)
    mock_persistent.assert_not_called()
    assert facts is None


def test_get_client_var_ansible_platform_use_persistent_connection_true():
    """When get_option is missing and task_vars has ansible_platform_use_persistent_connection=true, use persistent."""
    conn = _make_connection()
    task_vars = {
        "inventory_hostname": "localhost",
        "hostvars": {"localhost": {}},
        "ansible_platform_use_persistent_connection": True,
    }
    gateway_config = _make_gateway_config()
    mock_persistent = MagicMock(return_value=(MagicMock(), {"platform_manager_socket": "/tmp/s"}))

    with patch.object(conn, "get_option", side_effect=KeyError("persistent")):
        with patch.object(conn, "_get_direct_client", MagicMock()):
            with patch.object(conn, "_get_persistent_client", mock_persistent):
                conn.get_client(task_vars, gateway_config)

    mock_persistent.assert_called_once()


def test_get_client_var_ansible_platform_persistent_true():
    """When get_option is missing and task_vars has ansible_platform_persistent=true, use persistent."""
    conn = _make_connection()
    task_vars = {
        "inventory_hostname": "localhost",
        "hostvars": {"localhost": {}},
        "ansible_platform_persistent": "true",
    }
    gateway_config = _make_gateway_config()
    mock_persistent = MagicMock(return_value=(MagicMock(), {}))

    with patch.object(conn, "get_option", side_effect=KeyError("persistent")):
        with patch.object(conn, "_get_direct_client", MagicMock()):
            with patch.object(conn, "_get_persistent_client", mock_persistent):
                conn.get_client(task_vars, gateway_config)

    mock_persistent.assert_called_once()


def test_get_client_var_hostvars_ansible_platform_use_persistent_connection():
    """When hostvars[host] has ansible_platform_use_persistent_connection=yes, use persistent."""
    conn = _make_connection()
    task_vars = {
        "inventory_hostname": "myhost",
        "hostvars": {"myhost": {"ansible_platform_use_persistent_connection": "yes"}},
    }
    gateway_config = _make_gateway_config()
    mock_persistent = MagicMock(return_value=(MagicMock(), {}))

    with patch.object(conn, "get_option", side_effect=KeyError("persistent")):
        with patch.object(conn, "_get_direct_client", MagicMock()):
            with patch.object(conn, "_get_persistent_client", mock_persistent):
                conn.get_client(task_vars, gateway_config)

    mock_persistent.assert_called_once()


def test_get_client_var_falsy_uses_direct():
    """When vars set persistent to false/no/0, use direct mode."""
    conn = _make_connection()
    task_vars = {
        "inventory_hostname": "localhost",
        "hostvars": {"localhost": {}},
        "ansible_platform_persistent": "false",
    }
    gateway_config = _make_gateway_config()
    mock_direct = MagicMock(return_value=(MagicMock(), None))

    with patch.object(conn, "get_option", side_effect=KeyError("persistent")):
        with patch.object(conn, "_get_direct_client", mock_direct):
            with patch.object(conn, "_get_persistent_client", MagicMock()):
                conn.get_client(task_vars, gateway_config)

    mock_direct.assert_called_once()


def test_get_client_no_option_no_vars_defaults_to_direct():
    """When get_option raises and no persistent vars are set, default to direct mode."""
    conn = _make_connection()
    task_vars = {"inventory_hostname": "localhost", "hostvars": {"localhost": {}}}
    gateway_config = _make_gateway_config()
    mock_direct = MagicMock(return_value=(MagicMock(), None))

    with patch.object(conn, "get_option", side_effect=KeyError("persistent")):
        with patch.object(conn, "_get_direct_client", mock_direct):
            with patch.object(conn, "_get_persistent_client", MagicMock()):
                conn.get_client(task_vars, gateway_config)

    mock_direct.assert_called_once()
    assert mock_direct.return_value[1] is None


# ---- Direct (ephemeral) mode ----


def test_get_client_direct_returns_client_and_no_facts():
    """Direct mode returns (client, None) so no facts are set for reuse."""
    conn = _make_connection()
    task_vars = {"inventory_hostname": "localhost"}
    gateway_config = _make_gateway_config()
    mock_client = MagicMock()
    mock_direct = MagicMock(return_value=(mock_client, None))

    with patch.object(conn, "get_option", return_value=False):
        with patch.object(conn, "_get_direct_client", mock_direct):
            with patch.object(conn, "_get_persistent_client", MagicMock()):
                client, facts = conn.get_client(task_vars, gateway_config)

    assert client is mock_client
    assert facts is None


# ---- Persistent mode ----


def test_get_client_persistent_returns_client_and_facts():
    """Persistent mode returns (client, facts_dict) so facts can be set for reuse."""
    conn = _make_connection()
    task_vars = {"inventory_hostname": "localhost"}
    gateway_config = _make_gateway_config()
    mock_client = MagicMock()
    facts_dict = {"platform_manager_socket": "/tmp/sock", "platform_manager_authkey": "b64key"}

    with patch.object(conn, "get_option", side_effect=_option_stub_with_persistent(True)):
        with patch.object(conn, "_get_direct_client", MagicMock()):
            with patch.object(conn, "_get_persistent_client", MagicMock(return_value=(mock_client, facts_dict))):
                client, facts = conn.get_client(task_vars, gateway_config)

    assert client is mock_client
    assert facts == facts_dict
    assert "platform_manager_socket" in facts
    assert "platform_manager_authkey" in facts


# ---- Persistent connection failure scenarios ----


def test_persistent_reuse_fails_connection_raises_spawns_new():
    """When reuse is attempted but ManagerRPCClient raises (e.g. process dead), spawn new manager and return it."""
    import base64
    import json as _json
    from unittest.mock import mock_open

    conn = _make_connection()
    stale_socket = "/tmp/ansible_platform/stale.sock"
    authkey_b64 = base64.b64encode(b"secret").decode("ascii")
    task_vars = {
        "inventory_hostname": "localhost",
        "hostvars": {"localhost": {"platform_manager_socket": stale_socket, "platform_manager_authkey": authkey_b64}},
    }
    gateway_config = _make_gateway_config()

    mock_client = MagicMock()
    new_socket = "/tmp/ansible_platform/new.sock"
    conn_info = MagicMock()
    conn_info.socket_path = new_socket
    conn_info.authkey_b64 = authkey_b64
    conn_info.authkey = b"secret"

    # Fast path: socket + meta both "exist"; lock re-check: socket gone -> falls through to spawn.
    # Script path existence check uses the __truediv__ chain mock (set to True below).
    exists_side_effect = [True, True, False]

    meta_json = _json.dumps({"authkey_b64": authkey_b64, "gateway_url": "https://example.com"})

    with patch("ansible_collections.ansible.platform.plugins.connection.http.Path") as mock_path_cls:
        mock_path_cls.return_value.exists.side_effect = exists_side_effect
        mock_path_cls.return_value.is_socket.return_value = True
        # script_path.exists() in spawn path (built via __truediv__ chain)
        mock_path_cls.return_value.parent.parent.__truediv__.return_value.exists.return_value = True

        with patch("ansible_collections.ansible.platform.plugins.connection.http.ProcessManager") as mock_pm:
            mock_pm.generate_connection_info.return_value = conn_info
            mock_pm.is_socket_stale.return_value = False  # socket is live; attempt connection
            mock_pm.cleanup_old_socket.return_value = None
            mock_pm.spawn_manager_process.return_value = MagicMock(pid=9999)
            mock_pm.wait_for_process_startup.return_value = None

            # Provide a fake fcntl so open(lock_path, "w") + flock don't touch the real filesystem.
            fake_fcntl = MagicMock()
            fake_fcntl.LOCK_EX = 2
            fake_fcntl.LOCK_UN = 8

            with patch("builtins.open", mock_open(read_data=meta_json)):
                with patch.dict("sys.modules", {"fcntl": fake_fcntl}):
                    with patch("ansible_collections.ansible.platform.plugins.connection.http.ManagerRPCClient") as mock_rpc:
                        mock_rpc.side_effect = [ConnectionError("Connection refused"), mock_client]

                        client, facts = conn._get_persistent_client(task_vars, gateway_config)

    assert client is mock_client
    # Implementation stores manager info in a .meta file rather than ansible_facts.
    assert facts is None
    mock_pm.spawn_manager_process.assert_called_once()


def test_persistent_socket_file_missing_spawns_new():
    """When socket file does not exist, skip the fast-path reuse check and spawn a new manager."""
    import base64
    from unittest.mock import mock_open

    conn = _make_connection()
    missing_socket = "/tmp/ansible_platform/missing.sock"
    authkey_b64 = base64.b64encode(b"secret").decode("ascii")
    task_vars = {
        "inventory_hostname": "localhost",
        "hostvars": {"localhost": {"platform_manager_socket": missing_socket, "platform_manager_authkey": authkey_b64}},
    }
    gateway_config = _make_gateway_config()

    mock_client = MagicMock()
    new_socket = "/tmp/ansible_platform/new.sock"
    conn_info = MagicMock()
    conn_info.socket_path = new_socket
    conn_info.authkey_b64 = authkey_b64
    conn_info.authkey = b"secret"

    with patch("ansible_collections.ansible.platform.plugins.connection.http.Path") as mock_path_cls:
        # Socket does not exist -> skip fast path and lock re-check; go straight to spawn.
        mock_path_cls.return_value.exists.return_value = False
        # script_path.exists() in spawn path (built via __truediv__ chain)
        mock_path_cls.return_value.parent.parent.__truediv__.return_value.exists.return_value = True

        with patch("ansible_collections.ansible.platform.plugins.connection.http.ProcessManager") as mock_pm:
            mock_pm.generate_connection_info.return_value = conn_info
            mock_pm.cleanup_old_socket.return_value = None
            mock_pm.spawn_manager_process.return_value = MagicMock(pid=9999)
            mock_pm.wait_for_process_startup.return_value = None

            fake_fcntl = MagicMock()
            fake_fcntl.LOCK_EX = 2
            fake_fcntl.LOCK_UN = 8

            with patch("builtins.open", mock_open()):
                with patch.dict("sys.modules", {"fcntl": fake_fcntl}):
                    with patch("ansible_collections.ansible.platform.plugins.connection.http.ManagerRPCClient", return_value=mock_client):
                        client, facts = conn._get_persistent_client(task_vars, gateway_config)

    assert client is mock_client
    # Implementation stores manager info in a .meta file rather than ansible_facts.
    assert facts is None
    mock_pm.spawn_manager_process.assert_called_once()


# ---- FIPS compliance ----


def test_direct_mode_uses_sha256_for_host_hash():
    """Direct mode uses SHA-256 (FIPS-compliant) instead of MD5 for host hash generation."""
    import hashlib
    from unittest.mock import mock_open

    conn = _make_connection()
    task_vars = {"inventory_hostname": "test-host"}
    gateway_config = _make_gateway_config()

    # Expected SHA-256 hash (first 4 chars)
    expected_hash = hashlib.sha256("test-host".encode()).hexdigest()[:4]

    with patch("ansible_collections.ansible.platform.plugins.connection.http.Path") as mock_path_cls:
        mock_path_cls.return_value.exists.return_value = True
        mock_path_cls.return_value.parent.parent.__truediv__.return_value.exists.return_value = True

        with patch("ansible_collections.ansible.platform.plugins.connection.http.ProcessManager") as mock_pm:
            mock_conn_info = MagicMock()
            mock_conn_info.socket_path = "/tmp/test.sock"
            mock_conn_info.authkey = b"test"
            mock_conn_info.authkey_b64 = "dGVzdA=="
            mock_pm.generate_connection_info.return_value = mock_conn_info
            mock_pm.spawn_manager_process.return_value = MagicMock(pid=12345)
            mock_pm.wait_for_process_startup.return_value = None

            with patch("ansible_collections.ansible.platform.plugins.connection.http.ManagerRPCClient") as mock_rpc:
                mock_rpc.return_value = MagicMock()
                with patch("builtins.open", mock_open()):
                    conn._get_direct_client(task_vars, gateway_config)

                # Verify generate_connection_info was called with identifier containing SHA-256 hash
                call_args = mock_pm.generate_connection_info.call_args
                identifier = call_args.kwargs.get("identifier") if call_args else None
                assert identifier is not None
                assert identifier.startswith(f"e{expected_hash}")


def test_spawn_ephemeral_uses_sha256_for_host_hash():
    """spawn_ephemeral_client uses SHA-256 (FIPS-compliant) instead of MD5 for host hash."""
    import hashlib

    from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import spawn_ephemeral_client

    task_vars = {"inventory_hostname": "test-host"}
    gateway_config = _make_gateway_config()

    # Expected SHA-256 hash (first 4 chars)
    expected_hash = hashlib.sha256("test-host".encode()).hexdigest()[:4]

    with patch("ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager._af_unix_available", return_value=True):
        with patch("ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager.Path") as mock_path:
            mock_path.return_value.exists.return_value = True
            mock_path.return_value.mkdir.return_value = None

            with patch("ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager.ProcessManager") as mock_pm:
                mock_conn_info = MagicMock()
                mock_conn_info.socket_path = "/tmp/test.sock"
                mock_conn_info.authkey = b"test"
                mock_conn_info.authkey_b64 = "dGVzdA=="
                mock_pm.generate_connection_info.return_value = mock_conn_info
                mock_pm.spawn_manager_process.return_value = MagicMock(pid=12345)
                mock_pm.wait_for_process_startup.return_value = None

                with patch("ansible_collections.ansible.platform.plugins.plugin_utils.manager.rpc_client.ManagerRPCClient") as mock_rpc:
                    mock_rpc.return_value = MagicMock()
                    client, _facts = spawn_ephemeral_client(task_vars, gateway_config)

                    # Verify generate_connection_info was called with identifier containing SHA-256 hash
                    call_args = mock_pm.generate_connection_info.call_args
                    identifier = call_args.kwargs.get("identifier") if call_args else None
                    assert identifier is not None
                    assert identifier.startswith(f"e{expected_hash}")


# ---- SSH tunnel option ----


def test_tunnel_off_by_default_leaves_spec_unset():
    """Without the option the config carries no tunnel spec and nothing is started."""
    conn = _make_connection()
    gateway_config = _make_gateway_config()

    with patch.object(conn, "get_option", side_effect=_option_stub_with_persistent(False)):
        conn._apply_tunnel_spec(gateway_config)

    assert gateway_config.tunnel_ssh_host is None
    assert gateway_config.tunnel_ssh_args is None


def test_tunnel_enabled_records_spec_for_the_manager():
    """With the option on, the plugin hands the manager a spec, not a bound port.

    The listener lives in the manager because the manager outlives this
    connection; a port bound here would be dead by the manager's next request.
    """
    conn = _make_connection()
    gateway_config = _make_gateway_config()
    options = {"tunnel": True, "tunnel_ssh_host": "jump.example.com", "tunnel_ssh_args": "  -o  BatchMode=yes   -i /k  "}

    with patch.object(conn, "get_option", side_effect=options.get):
        conn._apply_tunnel_spec(gateway_config)

    # The plugin must not own a listener: no tunnel class is even imported here.
    import ansible_collections.ansible.platform.plugins.connection.http as http_module

    assert not hasattr(http_module, "PlatformTunnel")
    assert gateway_config.tunnel_ssh_host == "jump.example.com"
    # Stored verbatim (outer whitespace stripped): quoting must survive intact
    # for the manager's shlex.split, e.g. an ssh -W ProxyCommand.
    assert gateway_config.tunnel_ssh_args == "-o  BatchMode=yes   -i /k"


def test_tunnel_ssh_args_quoting_survives_storage():
    conn = _make_connection()
    gateway_config = _make_gateway_config()
    args = '-o "ProxyCommand=ssh -W %h:%p jump.example.com" -i /key'
    options = {"tunnel": True, "tunnel_ssh_host": None, "tunnel_ssh_args": args}

    with patch.object(conn, "get_option", side_effect=options.get):
        conn._apply_tunnel_spec(gateway_config)

    assert gateway_config.tunnel_ssh_args == args
    import shlex

    tokens = shlex.split(gateway_config.tunnel_ssh_args)
    assert tokens == ["-o", "ProxyCommand=ssh -W %h:%p jump.example.com", "-i", "/key"]


def test_tunnel_host_defaults_to_gateway_hostname():
    """An unset tunnel_ssh_host falls back to the Gateway host."""
    conn = _make_connection()
    gateway_config = _make_gateway_config()
    options = {"tunnel": True, "tunnel_ssh_host": None, "tunnel_ssh_args": ""}

    with patch.object(conn, "get_option", side_effect=options.get):
        conn._apply_tunnel_spec(gateway_config)

    assert gateway_config.tunnel_ssh_host == "example.com"


def test_connection_close_does_not_touch_the_tunnel():
    """close() must leave the tunnel alone: the manager owns it and still needs it."""
    conn = _make_connection()
    conn.close()  # Must not raise and must not stop anything.


@pytest.mark.parametrize(
    "host, forwarding_target",
    [
        ("gateway.example.com", "gateway.example.com:8443"),
        ("192.0.2.1", "192.0.2.1:8443"),
        ("::1", "[::1]:8443"),
    ],
)
def test_ssh_forwarding_target(host, forwarding_target):
    tunnel = PlatformTunnel(host, 8443, ssh_host="gateway-ssh")

    with patch("ansible_collections.ansible.platform.plugins.plugin_utils.platform.tunnel.subprocess.Popen") as popen:
        tunnel._spawn(host, 8443)

    assert popen.call_args.args[0] == ["ssh", "-o", "ConnectTimeout=15", "-W", forwarding_target, "gateway-ssh"]


def test_ssh_connect_timeout_preserves_explicit_option():
    tunnel = PlatformTunnel("gateway.example.com", 8443, ssh_args=["-o", "ConnectTimeout=2", "-o", "ControlMaster=no"])

    with patch("ansible_collections.ansible.platform.plugins.plugin_utils.platform.tunnel.subprocess.Popen") as popen:
        tunnel._spawn("gateway.example.com", 8443)

    # OpenSSH uses the first value of ConnectTimeout on the command line.
    assert popen.call_args.args[0][1:7] == ["-o", "ConnectTimeout=2", "-o", "ControlMaster=no", "-o", "ConnectTimeout=15"]


@pytest.mark.parametrize("connect_timeout, ssh_timeout", [(3, 3), (1.5, 2), (0, 1), (None, 15)])
def test_ssh_connect_timeout_uses_tunnel_timeout(connect_timeout, ssh_timeout):
    tunnel = PlatformTunnel("gateway.example.com", 8443, connect_timeout=connect_timeout)

    with patch("ansible_collections.ansible.platform.plugins.plugin_utils.platform.tunnel.subprocess.Popen") as popen:
        tunnel._spawn("gateway.example.com", 8443)

    assert popen.call_args.args[0][1:3] == ["-o", f"ConnectTimeout={ssh_timeout}"]


def test_client_disconnect_cancels_stalled_ssh_channel():
    gateway = "gateway.invalid"
    tunnel = PlatformTunnel(gateway, 443, channel_command=[sys.executable, "-c", "import time; time.sleep(30)"])
    client, proxy = socket.socketpair()
    worker = threading.Thread(target=tunnel._handle, args=(proxy,), daemon=True)
    worker.start()
    try:
        with client, client.makefile("rb") as stream:
            client.settimeout(2)
            client.sendall(f"CONNECT {gateway}:443 HTTP/1.1\r\nHost: {gateway}:443\r\n\r\n".encode())
            assert stream.readline() == b"HTTP/1.1 200 Connection established\r\n"
            assert stream.readline() == b"\r\n"
            with tunnel._lock:
                (child,) = tunnel._children
            client.sendall(b"request")
            assert child.poll() is None

        worker.join(timeout=4)
        assert not worker.is_alive()
        assert child.poll() is not None
        assert not tunnel._children
    finally:
        tunnel.stop()
        worker.join(timeout=2)


def test_established_channel_stays_open_between_requests():
    gateway = "gateway.invalid"
    command = """\
import sys
while data := sys.stdin.buffer.read(1):
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
"""
    tunnel = PlatformTunnel(gateway, 443, channel_command=[sys.executable, "-c", command])
    client, proxy = socket.socketpair()
    worker = threading.Thread(target=tunnel._handle, args=(proxy,), daemon=True)
    worker.start()
    try:
        with client, client.makefile("rb") as stream:
            client.settimeout(2)
            client.sendall(f"CONNECT {gateway}:443 HTTP/1.1\r\n\r\n".encode())
            assert stream.readline() == b"HTTP/1.1 200 Connection established\r\n"
            assert stream.readline() == b"\r\n"
            for request in (b"a", b"b"):
                client.sendall(request)
                assert stream.read(1) == request
                assert worker.is_alive()
        worker.join(timeout=4)
        assert not worker.is_alive()
    finally:
        tunnel.stop()
        worker.join(timeout=2)


@pytest.mark.parametrize("child_response", [b"", b"abc"])
def test_connect_closes_when_channel_exits(child_response):
    gateway = "gateway.invalid"
    command = f"import sys; sys.stdin.buffer.read(1); sys.stdout.buffer.write({child_response!r}); sys.exit({0 if child_response else 255})"
    tunnel = PlatformTunnel(gateway, 443, channel_command=[sys.executable, "-c", command])
    client, proxy = socket.socketpair()
    worker = threading.Thread(target=tunnel._handle, args=(proxy,), daemon=True)
    worker.start()
    try:
        with client, client.makefile("rb") as stream:
            client.settimeout(2)
            client.sendall(f"CONNECT {gateway}:443 HTTP/1.1\r\nHost: {gateway}:443\r\n\r\n".encode())
            assert stream.readline() == b"HTTP/1.1 200 Connection established\r\n"
            assert stream.readline() == b"\r\n"
            client.sendall(b"x")
            assert stream.read() == child_response
    finally:
        worker.join(timeout=3)
        tunnel.stop()
    assert not worker.is_alive()
    assert not tunnel._children
