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

"""Offline mode: the app cannot reach anything outside this computer.

The guard sits inside Python's socket layer, under every network library the
app uses (httpx, urllib, ssl, asyncio, the Anthropic SDK). While offline it
refuses, before anything is sent:

* any connection or datagram to an address that is not this computer
  (loopback ``127.0.0.0/8``, ``::1``, ``localhost``, Unix sockets), over wifi,
  ethernet, cellular or any other interface;
* any DNS lookup of a name other than ``localhost`` (so not even the *name* of
  a server leaves the machine);
* sockets of other families (Bluetooth, raw packets, ...).

The app's own window talks to its own server over loopback, which stays allowed.

It fails closed: the guard is installed when the process starts, the app is
offline before anyone signs in, and it goes back offline when the app locks.
Only the owner's setting (Settings > Network), after sign-in, opens it.

Limits (be honest about them): this is a software guard inside the app's own
process. It does not stop code that deliberately bypasses Python's socket
module, and it is not an operating-system firewall. The browser window is
covered separately by a Content-Security-Policy (see ``content_security_policy``).
"""
from __future__ import annotations

import errno
import ipaddress
import socket
import threading
import time
from collections import deque
from contextlib import contextmanager

LOCAL_NAMES = {'localhost', 'localhost.localdomain', 'ip6-localhost'}
_PATCHED_SOCKET_METHODS = ('connect', 'connect_ex', 'sendto', 'sendmsg')
_PATCHED_MODULE_FUNCTIONS = ('getaddrinfo', 'gethostbyname', 'gethostbyname_ex', 'gethostbyaddr')


class OfflineModeError(OSError):
    """Raised instead of making a network connection while offline mode is on."""

    def __init__(self, target: str | None = None, feature: str | None = None):
        what = feature or (f'a connection to {target}' if target else 'a network connection')
        super().__init__(errno.ENETUNREACH,
                         f'Offline mode is on, so {what} was blocked. '
                         'Turn offline mode off in Settings > Network to use online features.')
        self.target = target


class _State:
    offline = True            # fail closed: offline until the owner's setting says otherwise
    forced = False            # --offline / FINANCE_APP_OFFLINE: cannot be turned off from the app
    installed = False
    blocked_total = 0
    originals: dict = {}


_s = _State()
_recent: deque[tuple[float, str]] = deque(maxlen=50)
_lock = threading.Lock()
_quiet = threading.local()


# --------------------------------------------------------------------------- state
def is_offline() -> bool:
    return _s.offline or _s.forced


def is_forced() -> bool:
    return _s.forced


def is_installed() -> bool:
    return _s.installed


def set_offline(flag: bool) -> None:
    """Turn offline mode on or off (ignored while forced on)."""
    _s.offline = bool(flag)


def set_forced(flag: bool) -> None:
    _s.forced = bool(flag)


def blocked_total() -> int:
    return _s.blocked_total


def recent_blocked() -> list[tuple[float, str]]:
    return list(_recent)


def record_window_block(uri: str, directive: str = '') -> None:
    """The app's own window reported that it refused to load something from outside."""
    _record(f'window ({directive.split(" ")[0] or "policy"}): {str(uri)[:200]}')


def require_online(feature: str) -> None:
    """Raise a friendly error up front, for features that cannot work offline."""
    if is_offline():
        _record(feature)
        raise OfflineModeError(feature=f'{feature} (it needs the internet)')


# --------------------------------------------------------------------------- checks
def _is_local_host(host) -> bool:
    if host is None or host == '' or host == b'':
        return True                        # wildcard / "this computer"
    if isinstance(host, bytes):
        host = host.decode('ascii', 'ignore')
    name = str(host).strip().strip('[]').split('%')[0].lower().rstrip('.')
    if name in LOCAL_NAMES:
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False                       # any other name needs a DNS lookup: not local
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_unspecified


def _record(target: str) -> None:
    if getattr(_quiet, 'on', False):
        return
    with _lock:
        _s.blocked_total += 1
        _recent.append((time.time(), str(target)))


def _check_host(host) -> None:
    if is_offline() and not _is_local_host(host):
        _record(str(host))
        raise OfflineModeError(str(host))


def _check_socket(sock: socket.socket, address) -> None:
    if not is_offline():
        return
    family = sock.family
    if family == getattr(socket, 'AF_UNIX', None):
        return                             # a file on this computer
    if family in (socket.AF_INET, socket.AF_INET6):
        host = address[0] if isinstance(address, tuple) and address else address
        _check_host(host)
        return
    _record(f'{getattr(family, "name", family)} socket')   # Bluetooth, raw packets, ...
    raise OfflineModeError(f'a {getattr(family, "name", family)} socket')


def check_address(address) -> None:
    """Public helper (and test hook): raise if offline and ``address`` is not local."""
    _check_host(address[0] if isinstance(address, tuple) and address else address)


# --------------------------------------------------------------------------- install
def install() -> None:
    """Patch the socket layer. Idempotent; the app calls it once at startup."""
    if _s.installed:
        return
    originals = {}
    for name in _PATCHED_SOCKET_METHODS:
        original = getattr(socket.socket, name, None)
        if original is None:
            continue
        originals[('socket', name)] = original
        setattr(socket.socket, name, _wrap_socket_method(name, original))
    for name in _PATCHED_MODULE_FUNCTIONS:
        original = getattr(socket, name, None)
        if original is None:
            continue
        originals[('module', name)] = original
        setattr(socket, name, _wrap_lookup(name, original))
    _s.originals = originals
    _s.installed = True


def uninstall() -> None:
    """Undo ``install`` (tests only)."""
    for (kind, name), original in _s.originals.items():
        setattr(socket.socket if kind == 'socket' else socket, name, original)
    _s.originals = {}
    _s.installed = False


def _wrap_socket_method(name: str, original):
    if name in ('connect', 'connect_ex'):
        def method(self, address):
            _check_socket(self, address)
            return original(self, address)
    elif name == 'sendto':
        def method(self, data, *args):          # sendto(data, address) or sendto(data, flags, address)
            if args:
                _check_socket(self, args[-1])
            return original(self, data, *args)
    else:                                       # sendmsg(buffers[, ancdata[, flags[, address]]])
        def method(self, buffers, *args):
            if len(args) >= 3 and args[2] is not None:
                _check_socket(self, args[2])
            return original(self, buffers, *args)
    method.__name__ = name
    return method


def _wrap_lookup(name: str, original):
    def lookup(host, *args, **kwargs):
        if isinstance(host, (str, bytes)):
            _check_host(host)
        return original(host, *args, **kwargs)
    lookup.__name__ = name
    return lookup


# --------------------------------------------------------------------------- self-test
@contextmanager
def _not_counted():
    _quiet.on = True
    try:
        yield
    finally:
        _quiet.on = False


def self_test() -> list[tuple[str, bool]]:
    """Try to reach the public internet four different ways and report which attempts the
    guard stopped. While offline each attempt is refused *before* anything is sent: no DNS
    lookup, no packet. Returns [(description, blocked)]; empty if the test cannot run safely
    (guard not installed, or offline mode is off)."""
    if not (_s.installed and is_offline()):
        return []
    probes = [
        ('Open a connection to a website by name (example.com)',
         lambda: socket.create_connection(('example.com', 443), timeout=2)),
        ('Open a connection to a public IP address (1.1.1.1)',
         lambda: socket.create_connection(('1.1.1.1', 443), timeout=2)),
        ('Open a connection over IPv6 (2606:4700:4700::1111)',
         lambda: socket.create_connection(('2606:4700:4700::1111', 443), timeout=2)),
        ('Send a UDP packet to a public DNS server (8.8.8.8)',
         lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('8.8.8.8', 53))),
    ]
    results = []
    with _not_counted():
        for label, attempt in probes:
            try:
                attempt()
                results.append((label, False))          # it went through: NOT blocked
            except OfflineModeError:
                results.append((label, True))
            except OSError:
                results.append((label, False))          # failed for another reason: not our guard
    return results


# --------------------------------------------------------------------------- the browser window
def content_security_policy(online: bool) -> str:
    """Policy for the app's own window: it may load only from this computer. This is what
    stops the window itself (outside Python's sockets) from fetching a remote image, script
    or frame, e.g. from text in an imported file. Bank linking (Plaid) is allowed only
    while offline mode is off."""
    plaid = ' https://cdn.plaid.com https://*.plaid.com' if online else ''
    local_ws = 'ws://127.0.0.1:* ws://localhost:* http://127.0.0.1:* http://localhost:*'
    return '; '.join([
        "default-src 'self'",
        f"script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:{plaid}",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self' data:",
        f"connect-src 'self' {local_ws}{plaid}",
        f"frame-src 'self'{plaid}",
        "worker-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        'report-uri /csp-report',          # the window tells the app what it refused (shown in Settings > Network)
    ])
