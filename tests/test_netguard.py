# Copyright 2026 Rishin Kumar
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Offline mode: nothing may leave this computer, and nothing is sent when it is blocked."""
from __future__ import annotations

import socket
import threading

import pytest

from finance_app import netguard
from finance_app.advisor.claude_advisor import ClaudeAdvisor
from finance_app.ingest import plaid


@pytest.fixture
def guard(monkeypatch):
    """Install the guard around spies that record anything that would really reach the network."""
    reached: list[tuple] = []
    real = {name: getattr(socket, name) for name in ('getaddrinfo', 'gethostbyname', 'gethostbyaddr')}
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_sendto = socket.socket.sendto

    def spy(kind, original):
        def wrapper(*args, **kwargs):
            reached.append((kind, args))
            return original(*args, **kwargs)
        return wrapper

    # Spies sit *below* the guard, so they only see what the guard let through.
    monkeypatch.setattr(socket, 'getaddrinfo', spy('dns', real['getaddrinfo']))
    monkeypatch.setattr(socket, 'gethostbyname', spy('dns', real['gethostbyname']))
    monkeypatch.setattr(socket, 'gethostbyaddr', spy('dns', real['gethostbyaddr']))
    monkeypatch.setattr(socket.socket, 'connect', lambda self, address: reached.append(('connect', address)) or
                        real_connect(self, address))
    monkeypatch.setattr(socket.socket, 'connect_ex', lambda self, address: reached.append(('connect_ex', address)) or
                        real_connect_ex(self, address))
    monkeypatch.setattr(socket.socket, 'sendto', lambda self, data, *a: reached.append(('sendto', a)) or
                        real_sendto(self, data, *a))
    netguard.install()
    netguard.set_forced(False)
    netguard.set_offline(True)
    yield reached
    netguard.uninstall()
    netguard.set_offline(True)
    netguard.set_forced(False)


def _local_server():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(('127.0.0.1', 0))
    server.listen()
    threading.Thread(target=lambda: server.accept(), daemon=True).start()
    return server


def test_internet_is_blocked_before_anything_is_sent(guard):
    for attempt in (lambda: socket.create_connection(('example.com', 443), timeout=1),
                    lambda: socket.create_connection(('93.184.216.34', 443), timeout=1),
                    lambda: socket.create_connection(('2606:4700:4700::1111', 443), timeout=1),
                    lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('8.8.8.8', 53)),
                    lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', 0, ('8.8.8.8', 53)),
                    lambda: socket.socket().connect(('example.com', 80)),
                    lambda: socket.socket().connect_ex(('93.184.216.34', 80)),
                    lambda: socket.getaddrinfo('example.com', 443),
                    lambda: socket.gethostbyname('example.com'),
                    lambda: socket.gethostbyaddr('8.8.8.8')):
        with pytest.raises(netguard.OfflineModeError):
            attempt()
    assert guard == []                       # no DNS lookup, no connect, no packet got past the guard
    assert netguard.blocked_total() >= 10


def test_the_computer_itself_stays_reachable(guard):
    server = _local_server()
    port = server.getsockname()[1]
    socket.create_connection(('127.0.0.1', port), timeout=2).close()
    socket.create_connection(('localhost', port), timeout=2).close()
    server.close()
    assert socket.getaddrinfo('localhost', 80)
    assert socket.getaddrinfo(None, 80, flags=socket.AI_PASSIVE)
    unix = socket.socket(socket.AF_UNIX)
    with pytest.raises(OSError) as error:    # nothing listens there, but the guard must not be what refuses it
        unix.connect('/nonexistent-offline-test.sock')
    assert not isinstance(error.value, netguard.OfflineModeError)


def test_http_libraries_cannot_get_out(guard):
    import httpx2
    import urllib.request
    with pytest.raises(Exception):
        httpx2.get('https://api.anthropic.com/v1/messages', timeout=2)
    with pytest.raises(Exception):
        urllib.request.urlopen('http://example.com', timeout=2)
    assert guard == []


def test_other_routes_are_blocked(guard):
    if not hasattr(socket, 'AF_BLUETOOTH'):
        pytest.skip('no Bluetooth sockets on this platform')
    with pytest.raises(OSError):
        socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM).connect(('00:11:22:33:44:55', 1))


@pytest.mark.parametrize('host,local', [
    ('127.0.0.1', True), ('127.5.5.5', True), ('::1', True), ('::ffff:127.0.0.1', True), ('localhost', True),
    ('LOCALHOST.', True), ('', True), (None, True), ('0.0.0.0', True),
    ('192.168.1.1', False), ('10.0.0.5', False), ('169.254.1.1', False), ('8.8.8.8', False), ('fe80::1', False),
    ('::ffff:8.8.8.8', False), ('example.com', False), ('localhost.evil.com', False), ('127.0.0.1.evil.com', False),
    ('router.local', False)])
def test_what_counts_as_this_computer(host, local):
    assert netguard._is_local_host(host) is local


def test_turning_offline_off_lets_calls_through_the_guard(guard):
    netguard.set_offline(False)
    netguard.check_address(('93.184.216.34', 443))        # no error: the guard stands aside
    netguard.set_offline(True)
    with pytest.raises(netguard.OfflineModeError):
        netguard.check_address(('93.184.216.34', 443))


def test_forced_offline_cannot_be_turned_off(guard):
    netguard.set_forced(True)
    netguard.set_offline(False)
    assert netguard.is_offline()
    with pytest.raises(netguard.OfflineModeError):
        netguard.check_address(('93.184.216.34', 443))


def test_self_test_reports_every_probe_blocked_and_is_not_counted(guard):
    before = netguard.blocked_total()
    results = netguard.self_test()
    assert len(results) == 4 and all(blocked for _, blocked in results)
    assert netguard.blocked_total() == before and guard == []
    netguard.set_offline(False)
    assert netguard.self_test() == []                     # never probes the real internet


def test_features_that_need_the_internet_say_so_when_offline(guard):
    with pytest.raises(plaid.PlaidError, match='Offline mode is on'):
        plaid.PlaidClient('id', 'secret')._post('/link/token/create', {})
    reply = ClaudeAdvisor.__new__(ClaudeAdvisor)
    reply.messages = []
    answer = ClaudeAdvisor.ask(reply, 'How much did I spend?')
    assert answer.error == 'offline' and 'Offline mode is on' in answer.text and reply.messages == []
    assert guard == []


def test_signing_in_follows_the_setting_and_locking_goes_offline(fresh_store, guard):
    from finance_app.ui.state import state
    state.store = fresh_store
    state.apply_offline_setting()
    assert netguard.is_offline()                          # default: offline
    fresh_store.set_setting('offline_mode', False)
    state.apply_offline_setting()
    assert not netguard.is_offline()
    state.store = None
    state.session = None
    netguard.set_offline(True)                            # what lock() does
    state.apply_offline_setting()
    assert netguard.is_offline()                          # no store (locked): offline


def test_window_policy_only_allows_this_computer():
    policy = netguard.content_security_policy(online=False)
    assert 'plaid' not in policy and "default-src 'self'" in policy and "object-src 'none'" in policy
    assert 'img-src \'self\' data: blob:' in policy        # no remote images from imported text
    assert 'https://cdn.plaid.com' in netguard.content_security_policy(online=True)
