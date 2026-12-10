"""Gateway API tunnel for the ansible.platform.http connection plugin.

Solves one problem: the controller cannot reach the Gateway API port, but it can
reach the Gateway host over SSH.  Rather than moving the request (module/action
rewrites) or changing the URL (TLS name mismatch on loopback), this leaves the
request completely alone and moves only the socket.

    controller process                        gateway host
    ┌──────────────────────┐                  ┌──────────────────┐
    │ urllib -> 127.0.0.1:p│──CONNECT──┐      │                  │
    │  (HTTPS_PROXY)       │           │      │                  │
    └──────────────────────┘           ▼      │                  │
                              PlatformTunnel ──ssh -W──▶ fqdn:8446
                                       relay            (DNS + TCP
                                                         on far side)



Because the client keeps the real FQDN in its URL, TLS SNI and hostname
verification behave exactly as on a directly reachable network: no
validate_certs=False, no /etc/hosts, no root.

The proxy accepts only the configured gateway host:port (arbitrary CONNECT
would turn the control node into an open relay).

The listener binds to 127.0.0.1. It is reachable by any other local process,
but every accepted connection is subjected to a same-UID check (SO_PEERCRED,
Linux only); anything whose UID cannot be confirmed is refused (fail closed).
"""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import math
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time

try:
    from urllib.parse import urlsplit
except ImportError:  # pragma: no cover - py2 guard
    from urlparse import urlsplit  # type: ignore[no-redef]

_HEAD_LIMIT = 65536
_DEFAULT_CONNECT_TIMEOUT = 15

# struct ucred { pid_t pid; uid_t uid; gid_t gid; } - Linux SO_PEERCRED layout.
_UCRED = struct.Struct("iII")

try:
    _OWNER_UID = os.getuid()
except AttributeError:  # non-Unix
    _OWNER_UID = None


def _peer_uid(conn):
    """
    Return the UID of the process on the other end of a connected socket, or
    None where it cannot be determined (platforms without SO_PEERCRED, or the
    getsockopt failing). Callers must fail closed: treat None as "refuse".
    """
    try:
        option = socket.SO_PEERCRED  # Linux only
    except AttributeError:
        return None
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, option, _UCRED.size)
    except OSError:
        return None
    if len(raw) != _UCRED.size:
        return None
    try:
        return _UCRED.unpack(raw)[1]
    except struct.error:
        return None


def _same_uid(conn):
    """Fail-closed same-UID check for accepted loopback sockets."""
    if _OWNER_UID is None:
        return False
    peer = _peer_uid(conn)
    return peer is not None and peer == _OWNER_UID


class PlatformTunnel(object):
    """A localhost HTTP proxy that carries each connection through ssh -W."""

    def __init__(
        self,
        host,
        port,
        ssh_host=None,
        ssh_bin="ssh",
        ssh_args=None,
        connect_timeout=_DEFAULT_CONNECT_TIMEOUT,
        channel_command=None,
    ):
        """
        :param host: gateway DNS name the certificate is issued for.
        :param port: gateway API port on the far side.
        :param ssh_host: ssh destination (alias from ~/.ssh/config is fine).
        :param ssh_args: extra args for ssh; ControlMaster matters, one channel
            child is spawned per HTTP connection because urllib does not reuse.
        :param connect_timeout: proxy header read and SSH establishment timeout,
            in seconds. OpenSSH takes whole seconds and uses the default when
            the proxy header read has no timeout.
        :param channel_command: test hook - a command list with {host} and
            {port} placeholders, used instead of ssh to emulate `ssh -W`.
        """
        self.host = host
        self.port = int(port)
        self.ssh_host = ssh_host or host
        self.ssh_bin = ssh_bin
        self.ssh_args = list(ssh_args or [])
        self.connect_timeout = connect_timeout
        self._channel_command = channel_command

        self._listener = None
        self._thread = None
        self._children = set()
        self._lock = threading.Lock()
        self._stopping = False
        self._control_path = None
        self.port_local = None

    # ── lifecycle ────────────────────────────────────────────────────────────
    def start(self):
        """Bind an ephemeral loopback port and begin accepting. Idempotent."""
        if self._listener is not None:
            return self.proxy_url

        if self._channel_command is None and "ControlMaster" not in " ".join(self.ssh_args):
            # Without a shared master, every HTTP connection pays a full SSH
            # handshake; a settings task makes four connections.
            self._control_path = os.path.join(tempfile.mkdtemp(prefix="ansible-platform-tunnel-"), "cm")
            self.ssh_args = [
                "-o",
                "ControlMaster=auto",
                "-o",
                "ControlPath=%s" % self._control_path,
                "-o",
                "ControlPersist=60s",
                "-o",
                "BatchMode=yes",
            ] + self.ssh_args

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Port 0: the kernel picks a free port, so nothing can squat on a
        # predictable one before the tunnel is up.
        listener.bind(("127.0.0.1", 0))
        listener.listen(64)
        # A blocking accept() is not woken by close() from another thread, so
        # poll with a short timeout and let the loop see _stopping.
        listener.settimeout(0.5)
        self._listener = listener
        self.port_local = listener.getsockname()[1]

        self._thread = threading.Thread(target=self._serve, name="platform-tunnel")
        self._thread.daemon = True
        self._thread.start()
        return self.proxy_url

    @property
    def proxy_url(self):
        return "http://127.0.0.1:%d" % self.port_local

    def stop(self):
        self._stopping = True
        if self._listener is not None:
            try:
                self._listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._listener.close()
            except OSError:
                pass
            self._listener = None
        with self._lock:
            children = list(self._children)
            self._children.clear()
        for child in children:
            _terminate(child)
        if self._control_path:
            # Ask the master to exit rather than leaving ControlPersist behind.
            try:
                subprocess.call(
                    [self.ssh_bin]
                    + [
                        "-o",
                        "ControlPath=%s" % self._control_path,
                        "-O",
                        "exit",
                        self.ssh_host,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass

    # ── accept loop ──────────────────────────────────────────────────────────
    def _serve(self):
        while not self._stopping:
            try:
                conn, _addr = self._listener.accept()
            except OSError:
                if self._stopping:
                    return
                time.sleep(0.05)
                continue
            if not _same_uid(conn):
                # Local process owned by a different UID riding the SSH
                # session to the Gateway. Refuse without speaking HTTP.
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            worker = threading.Thread(target=self._handle, args=(conn,))
            worker.daemon = True
            worker.start()

    def _handle(self, conn):
        child = None
        try:
            conn.settimeout(self.connect_timeout)
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                head += chunk
                if len(head) > _HEAD_LIMIT:
                    _fail(conn, 400, "Bad Request")
                    return

            split_at = head.index(b"\r\n\r\n") + 4
            head_block, leftover = head[:split_at], head[split_at:]
            first_line, rest = head_block.split(b"\r\n", 1)
            parts = first_line.decode("latin-1").split()
            if len(parts) != 3:
                _fail(conn, 400, "Bad Request")
                return
            method, target, version = parts

            if method.upper() == "CONNECT":
                host, port = _split_target(target)
                if not self._allowed(host, port):
                    _fail(conn, 403, "Forbidden")
                    return
                child = self._spawn(host, port)
                conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                self._relay(conn, child, leftover)
                return

            # Plain HTTP through a proxy is absolute-form: rewrite to
            # origin-form and send it down the same kind of channel.
            parsed = urlsplit(target)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                _fail(conn, 400, "Bad Request")
                return
            host, port = parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
            if not self._allowed(host, port):
                _fail(conn, 403, "Forbidden")
                return
            path = parsed.path or "/"
            if parsed.query:
                path = "%s?%s" % (path, parsed.query)
            child = self._spawn(host, port)
            new_line = "%s %s %s\r\n" % (method, path, version)
            child.stdin.write(new_line.encode("latin-1") + rest + leftover)
            child.stdin.flush()
            self._relay(conn, child)
        except Exception:
            try:
                _fail(conn, 502, "Bad Gateway")
            except OSError:
                pass
        finally:
            if child is not None:
                _terminate(child)
            try:
                conn.close()
            except OSError:
                pass

    # ── channel ──────────────────────────────────────────────────────────────
    def _allowed(self, host, port):
        if host is None or port is None:
            return False
        same_host = host.strip("[]").lower() == self.host.lower()
        return same_host and int(port) == self.port

    def _spawn(self, host, port):
        if self._channel_command is not None:
            cmd = [str(part).format(host=host, port=port) for part in self._channel_command]
        else:
            # CONNECT and URL parsing supply IPv6 literals without brackets.
            target_host = "[%s]" % host if ":" in host else host
            # OpenSSH uses the first value, so explicit arguments take precedence.
            timeout = _DEFAULT_CONNECT_TIMEOUT if self.connect_timeout is None else max(1, math.ceil(self.connect_timeout))
            cmd = [self.ssh_bin] + self.ssh_args + ["-o", "ConnectTimeout=%d" % timeout, "-W", "%s:%d" % (target_host, port), self.ssh_host]
        child = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        with self._lock:
            self._children.add(child)
        return child

    def _relay(self, conn, child, initial=b""):
        conn.settimeout(None)

        if initial:
            child.stdin.write(initial)
            child.stdin.flush()

        downstream_done = threading.Event()

        def upstream():
            try:
                while True:
                    data = conn.recv(65536)
                    if not data:
                        break
                    child.stdin.write(data)
                    child.stdin.flush()
            except OSError:
                pass
            finally:
                # During SSH establishment, closing stdin alone may leave the
                # child running and the downstream read blocked indefinitely.
                if not downstream_done.is_set():
                    _terminate(child)
                try:
                    child.stdin.close()
                except OSError:
                    pass

        def downstream():
            # os.read, not fileobj.read(n): read(n) blocks until n bytes or EOF,
            # which stalls mid-TLS-handshake.
            fd = child.stdout.fileno()
            try:
                while True:
                    data = os.read(fd, 65536)
                    if not data:
                        break
                    conn.sendall(data)
            except OSError:
                pass

        writer = threading.Thread(target=upstream)
        writer.daemon = True
        writer.start()
        downstream()
        downstream_done.set()
        # Wake the upstream worker if the SSH channel closes while the client
        # is still waiting for a response.
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        writer.join(timeout=5)

        with self._lock:
            self._children.discard(child)


def _split_target(target):
    host, _sep, port = target.rpartition(":")
    if not host:
        return None, None
    try:
        return host.strip("[]"), int(port)
    except ValueError:
        return None, None


def _fail(conn, code, reason):
    conn.sendall(("HTTP/1.1 %d %s\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" % (code, reason)).encode())


def _terminate(child):
    try:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    except OSError:
        pass
