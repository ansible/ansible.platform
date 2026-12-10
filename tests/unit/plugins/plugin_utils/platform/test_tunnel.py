"""Unit tests for the loopback same-UID enforcement in PlatformTunnel."""

import os
import socket

import pytest
from ansible_collections.ansible.platform.plugins.plugin_utils.platform import tunnel as tunnel_module
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.tunnel import _peer_uid, _same_uid


def test_peer_uid_reports_current_uid_when_supported():
    if not hasattr(os, "getuid") or not hasattr(socket, "SO_PEERCRED"):
        pytest.skip("SO_PEERCRED is only available on Linux")
    left, right = socket.socketpair()
    try:
        assert _peer_uid(right) == os.getuid()
    finally:
        left.close()
        right.close()


def test_same_uid_accepts_same_peer():
    if not hasattr(os, "getuid") or not hasattr(socket, "SO_PEERCRED"):
        pytest.skip("SO_PEERCRED is only available on Linux")
    left, right = socket.socketpair()
    try:
        assert _same_uid(right) is True
    finally:
        left.close()
        right.close()


def test_same_uid_fails_closed_when_peer_uid_unknown(monkeypatch):
    monkeypatch.setattr(tunnel_module, "_peer_uid", lambda conn: None)
    left, right = socket.socketpair()
    try:
        assert _same_uid(right) is False
    finally:
        left.close()
        right.close()


def test_same_uid_refuses_different_uid(monkeypatch):
    monkeypatch.setattr(tunnel_module, "_OWNER_UID", 4321)
    monkeypatch.setattr(tunnel_module, "_peer_uid", lambda conn: 1234)
    assert _same_uid(object()) is False


def test_same_uid_accepts_matching_uid(monkeypatch):
    monkeypatch.setattr(tunnel_module, "_OWNER_UID", 1234)
    monkeypatch.setattr(tunnel_module, "_peer_uid", lambda conn: 1234)
    assert _same_uid(object()) is True


def test_same_uid_fails_closed_without_owner_uid(monkeypatch):
    monkeypatch.setattr(tunnel_module, "_OWNER_UID", None)
    monkeypatch.setattr(tunnel_module, "_peer_uid", lambda conn: 0)
    assert _same_uid(object()) is False
