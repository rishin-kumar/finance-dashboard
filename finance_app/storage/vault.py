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

"""Encryption at rest, local users, roles, and multi-factor authentication.

Design
------
* A random 256-bit **data key** encrypts everything on disk (database,
  archived statements, backups) with AES-256-GCM.
* Each user has a key-encryption key derived from their password with
  scrypt; it wraps (encrypts) the data key. Passwords are never stored.
* A **recovery key** (shown once at setup) also wraps the data key, for
  disaster recovery if every password is forgotten.
* Optional TOTP (RFC 6238) second factor per user. The TOTP secret is
  encrypted with that user's key-encryption key.
* Roles: ``owner`` (everything, incl. users/settings/deletion),
  ``editor`` (import and edit financial data), ``viewer`` (read-only).
"""
from __future__ import annotations

import base64
import json
import os
import secrets
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pyotp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b'FAV1'
ROLES = ('owner', 'editor', 'viewer')
ROLE_RANK = {'viewer': 0, 'editor': 1, 'owner': 2}
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1
MIN_PASSWORD_LENGTH = 10


class VaultError(Exception):
    pass


class AuthError(VaultError):
    pass


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _unb64(text: str) -> bytes:
    return base64.b64decode(text)


def derive_key(secret: str, salt: bytes, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(secret.encode())


def encrypt(key: bytes, plaintext: bytes, purpose: str) -> bytes:
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, plaintext, purpose.encode())


def decrypt(key: bytes, blob: bytes, purpose: str) -> bytes:
    if not blob.startswith(MAGIC):
        raise VaultError('Not an encrypted vault file (bad header).')
    nonce, ciphertext = blob[4:16], blob[16:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, purpose.encode())
    except InvalidTag as exc:
        raise AuthError('Decryption failed: wrong key or the file was modified.') from exc


def atomic_write(path: Path, data: bytes) -> None:
    """Write via temp file + fsync + rename so a crash never leaves a torn file."""
    tmp = path.with_suffix(path.suffix + '.tmp')
    with open(tmp, 'wb') as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    if os.name == 'posix':
        os.chmod(path, 0o600)


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise VaultError(f'Password must be at least {MIN_PASSWORD_LENGTH} characters.')
    classes = sum([any(c.islower() for c in password), any(c.isupper() for c in password),
                   any(c.isdigit() for c in password), any(not c.isalnum() for c in password)])
    if classes < 3:
        raise VaultError('Password must mix at least three of: lower-case, upper-case, digits, symbols.')


@dataclass
class UserRecord:
    username: str
    role: str
    salt: str
    wrapped_key: str
    totp_secret_enc: str | None
    created_at: str
    failed_attempts: int = 0
    locked_until: str | None = None

    def to_json(self) -> dict:
        return self.__dict__.copy()


class Vault:
    """The on-disk vault header (``vault.json``) plus key operations."""

    def __init__(self, header_path: Path):
        self.header_path = header_path
        self.users: dict[str, UserRecord] = {}
        self.recovery: dict | None = None
        self.created_at = ''
        if header_path.exists():
            self._load()

    @property
    def exists(self) -> bool:
        return self.header_path.exists() and bool(self.users)

    # ---- persistence -------------------------------------------------
    def _load(self) -> None:
        data = json.loads(self.header_path.read_text())
        self.created_at = data.get('created_at', '')
        self.users = {u['username']: UserRecord(**u) for u in data['users']}
        self.recovery = data.get('recovery')

    def _save(self) -> None:
        data = {'format': 1, 'created_at': self.created_at, 'kdf': {'name': 'scrypt', 'n': SCRYPT_N, 'r': SCRYPT_R, 'p': SCRYPT_P},
                'cipher': 'AES-256-GCM', 'users': [u.to_json() for u in self.users.values()], 'recovery': self.recovery}
        atomic_write(self.header_path, json.dumps(data, indent=2).encode())

    # ---- creation ----------------------------------------------------
    def create(self, username: str, password: str) -> tuple[bytes, str]:
        """Create a new vault. Returns ``(data_key, recovery_key)``."""
        if self.exists:
            raise VaultError('A vault already exists in this data folder.')
        username = username.strip()
        if not username:
            raise VaultError('Username is required.')
        validate_password(password)
        data_key = AESGCM.generate_key(bit_length=256)
        self.created_at = datetime.now().isoformat(timespec='seconds')
        self.users = {username: self._wrap_for(username, 'owner', password, data_key)}
        recovery_key = '-'.join(secrets.token_hex(3).upper() for _ in range(6))
        salt = os.urandom(16)
        self.recovery = {'salt': _b64(salt), 'wrapped_key': _b64(encrypt(derive_key(recovery_key, salt), data_key, 'data-key'))}
        self._save()
        return data_key, recovery_key

    def _wrap_for(self, username: str, role: str, password: str, data_key: bytes) -> UserRecord:
        if role not in ROLES:
            raise VaultError(f'Unknown role {role!r}.')
        salt = os.urandom(16)
        kek = derive_key(password, salt)
        return UserRecord(username=username, role=role, salt=_b64(salt),
                          wrapped_key=_b64(encrypt(kek, data_key, 'data-key')), totp_secret_enc=None,
                          created_at=datetime.now().isoformat(timespec='seconds'))

    # ---- authentication ---------------------------------------------
    def unlock(self, username: str, password: str, totp_code: str | None = None) -> tuple[bytes, UserRecord]:
        user = self.users.get(username)
        if user is None:
            raise AuthError('Unknown user or wrong password.')
        if user.locked_until and datetime.fromisoformat(user.locked_until) > datetime.now():
            raise AuthError(f'Too many failed attempts. Try again after {user.locked_until[11:16]}.')
        kek = derive_key(password, _unb64(user.salt))
        try:
            data_key = decrypt(kek, _unb64(user.wrapped_key), 'data-key')
        except AuthError:
            self._register_failure(user)
            raise AuthError('Unknown user or wrong password.') from None
        if user.totp_secret_enc:
            secret = decrypt(kek, _unb64(user.totp_secret_enc), 'totp').decode()
            if not totp_code or not pyotp.TOTP(secret).verify(totp_code.strip(), valid_window=1):
                self._register_failure(user)
                raise AuthError('Invalid or missing two-factor code.')
        user.failed_attempts, user.locked_until = 0, None
        self._save()
        return data_key, user

    def _register_failure(self, user: UserRecord) -> None:
        user.failed_attempts += 1
        if user.failed_attempts >= 5:
            # Exponential back-off: 1, 2, 4 ... minutes (capped at 60).
            minutes = min(60, 2 ** (user.failed_attempts - 5))
            until = datetime.now().timestamp() + minutes * 60
            user.locked_until = datetime.fromtimestamp(until).isoformat(timespec='seconds')
        self._save()

    def requires_totp(self, username: str) -> bool:
        user = self.users.get(username)
        return bool(user and user.totp_secret_enc)

    def recover(self, recovery_key: str, username: str, new_password: str) -> bytes:
        """Reset ``username``'s password using the recovery key."""
        if not self.recovery:
            raise VaultError('This vault has no recovery key.')
        key = derive_key(recovery_key.strip().upper(), _unb64(self.recovery['salt']))
        data_key = decrypt(key, _unb64(self.recovery['wrapped_key']), 'data-key')
        validate_password(new_password)
        role = self.users[username].role if username in self.users else 'owner'
        self.users[username] = self._wrap_for(username, role, new_password, data_key)
        self._save()
        return data_key

    # ---- user management (caller must hold the data key) -------------
    def add_user(self, data_key: bytes, username: str, password: str, role: str) -> None:
        username = username.strip()
        if not username or username in self.users:
            raise VaultError('Username missing or already taken.')
        validate_password(password)
        self.users[username] = self._wrap_for(username, role, password, data_key)
        self._save()

    def remove_user(self, username: str) -> None:
        if username not in self.users:
            return
        owners = [u for u in self.users.values() if u.role == 'owner']
        if self.users[username].role == 'owner' and len(owners) == 1:
            raise VaultError('Cannot remove the last owner.')
        del self.users[username]
        self._save()

    def set_role(self, username: str, role: str) -> None:
        if role not in ROLES:
            raise VaultError(f'Unknown role {role!r}.')
        owners = [u for u in self.users.values() if u.role == 'owner']
        if self.users[username].role == 'owner' and role != 'owner' and len(owners) == 1:
            raise VaultError('Cannot demote the last owner.')
        self.users[username].role = role
        self._save()

    def change_password(self, username: str, old_password: str, new_password: str) -> None:
        user = self.users[username]
        kek = derive_key(old_password, _unb64(user.salt))
        data_key = decrypt(kek, _unb64(user.wrapped_key), 'data-key')
        totp_secret = decrypt(kek, _unb64(user.totp_secret_enc), 'totp').decode() if user.totp_secret_enc else None
        validate_password(new_password)
        new_record = self._wrap_for(username, user.role, new_password, data_key)
        if totp_secret:
            new_kek = derive_key(new_password, _unb64(new_record.salt))
            new_record.totp_secret_enc = _b64(encrypt(new_kek, totp_secret.encode(), 'totp'))
        self.users[username] = new_record
        self._save()

    # ---- TOTP --------------------------------------------------------
    @staticmethod
    def new_totp_secret() -> str:
        return pyotp.random_base32()

    @staticmethod
    def totp_uri(secret: str, username: str) -> str:
        return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name='Finance Command Center')

    def enable_totp(self, username: str, password: str, secret: str, code: str) -> None:
        if not pyotp.TOTP(secret).verify(code.strip(), valid_window=1):
            raise AuthError('That code does not match. Check the time on your phone and try again.')
        user = self.users[username]
        kek = derive_key(password, _unb64(user.salt))
        decrypt(kek, _unb64(user.wrapped_key), 'data-key')  # verifies the password
        user.totp_secret_enc = _b64(encrypt(kek, secret.encode(), 'totp'))
        self._save()

    def disable_totp(self, username: str, password: str) -> None:
        user = self.users[username]
        kek = derive_key(password, _unb64(user.salt))
        decrypt(kek, _unb64(user.wrapped_key), 'data-key')
        user.totp_secret_enc = None
        self._save()


def role_allows(role: str, required: str) -> bool:
    return ROLE_RANK.get(role, -1) >= ROLE_RANK[required]
