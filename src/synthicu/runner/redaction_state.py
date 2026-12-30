"""Private salted episode-token hashes for resume, never raw token persistence.

Only Redactor.describe() is supported for inspection. This is accidental
disclosure protection in a trusted harness, not a boundary against Python code
or an attacker who can rewrite the run directory.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import stat

from synthicu.runner.safety import (
    MASK, TOKEN_FORM, _NoExport, _RedactionError, _SecretGroups, _SecretHolder, _secret_operation,
)
from synthicu.json_depth import exceeds_json_depth


class _Salt(_SecretHolder):
    __slots__ = ()

    def __init__(self, value):
        super().__init__(bytes(value))

    def __repr__(self):
        return f"Salt(length={len(self)})"

    def hex(self):
        return self._read().hex()

    def digest(self, value):
        return hashlib.blake2b(value, key=self._read(), digest_size=32).hexdigest()


class TokenLedger(_NoExport):
    """Write before returning a reset token; load only under the run lock.

    All forms are saved on hold, including tokens whose episode never releases.
    Current-process tokens use the existing trie/set path. Only earlier-process
    hashes need sliding-window hashing. Separate alphabets keep ordinary text fast.
    """

    __slots__ = ("_root", "_identity", "_salt", "_forms", "_prior", "_failed")
    _filename = "redaction.json"

    @_secret_operation(failure="ledger_read")
    def __init__(self, out, run_id, *, resume):
        self._root = out / "private"
        self._identity = run_id
        self._forms = _SecretGroups()
        self._prior = _SecretGroups()
        self._failed = False
        self._salt = _Salt(secrets.token_bytes(32))
        if resume:
            # Missing state is not silently upgraded: earlier tokens are unknown.
            directory = self._directory(create=False)
            try:
                try:
                    fd = os.open(self._filename, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
                except FileNotFoundError:
                    raise _RedactionError("ledger_missing")
                except OSError as error:
                    if error.errno == errno.ELOOP:
                        raise _RedactionError("ledger_file")
                    raise
                with os.fdopen(fd, "r", encoding="utf-8") as fh:
                    if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                        raise _RedactionError("ledger_file")
                    os.fchmod(fh.fileno(), 0o600)
                    try:
                        raw = fh.read()
                        if exceeds_json_depth(raw):
                            raise ValueError("JSON nesting depth exceeded")
                        document = json.loads(raw)
                    except (ValueError, UnicodeError, RecursionError):
                        raise _RedactionError("ledger_invalid")
                self._load(document)
            finally:
                os.close(directory)
        else:
            self._save()

    def __repr__(self):
        return f"TokenLedger(forms={self.count()}, lengths={len(self._forms)})"

    def count(self):
        return self._forms.count()

    def _directory(self, *, create):
        try:
            if create:
                self._root.mkdir(mode=0o700, exist_ok=True)
            fd = os.open(self._root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            raise _RedactionError("ledger_missing")
        except OSError as error:
            if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.EEXIST):
                raise _RedactionError("ledger_directory")
            raise
        try:
            os.fchmod(fd, 0o700)
        except Exception:
            os.close(fd)
            raise
        return fd

    def _load(self, document):
        if (type(document) is not dict or set(document) != {"version", "run_id", "salt", "forms"}
                or type(document["version"]) is not int
                or type(document["salt"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", document["salt"]) is None
                or type(document["forms"]) is not list):
            raise _RedactionError("ledger_invalid")
        if document["version"] != 1:
            raise _RedactionError("ledger_version")
        if document["run_id"] != self._identity:
            raise _RedactionError("ledger_identity")
        self._salt = _Salt(bytes.fromhex(document["salt"]))
        for row in document["forms"]:
            if (type(row) is not dict or set(row) != {"length", "token", "hashes"}
                    or type(row["length"]) is not int or row["length"] < 1
                    or type(row["token"]) is not bool or type(row["hashes"]) is not list
                    or any(type(d) is not str or re.fullmatch(r"[0-9a-f]{64}", d) is None
                           for d in row["hashes"])):
                raise _RedactionError("ledger_invalid")
            key = (row["length"], row["token"])
            if key in self._forms:
                raise _RedactionError("ledger_invalid")
            self._forms.put(key, row["hashes"])
            self._prior.put(key, row["hashes"])

    @_secret_operation(failure="ledger_write")
    def _save(self):
        document = {"version": 1, "run_id": self._identity, "salt": self._salt.hex(),
                    "forms": [{"length": n, "token": token, "hashes": sorted(digests.iter_values())}
                              for (n, token), digests in sorted(self._forms.items())]}
        directory = self._directory(create=True)
        temporary = None
        try:
            temporary = ".redaction-" + secrets.token_hex(12) + ".tmp"
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(document, fh, sort_keys=True, separators=(",", ":"))
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temporary, self._filename, src_dir_fd=directory, dst_dir_fd=directory)
            temporary = None
            os.fsync(directory)
        finally:
            try:
                if temporary is not None:
                    os.unlink(temporary, dir_fd=directory)
            finally:
                os.close(directory)

    def _digest(self, value):
        return self._salt.digest(value.encode("utf-8", "surrogatepass"))

    @_secret_operation(failure="ledger_write")
    def remember(self, values):
        if self._failed:
            raise _RedactionError("ledger_unavailable")
        self._failed = True  # any write error makes this object unusable
        for value in values:
            key = (len(value), TOKEN_FORM.fullmatch(value) is not None)
            self._forms.add(key, self._digest(value))
        self._save()
        self._failed = False

    def _mask(self, value, *, token):
        lengths = sorted((n for n, alphabet in self._prior.keys() if alphabet == token), reverse=True)
        if not lengths:
            return value
        pieces, start, i = [], 0, 0
        while i <= len(value) - lengths[-1]:
            n = next((n for n in lengths if i + n <= len(value)
                      and self._digest(value[i:i + n]) in self._prior.get((n, token))), 0)
            if n:
                pieces.extend((value[start:i], MASK))
                i = start = i + n
            else:
                i += 1
        return "".join(pieces) + value[start:]

    @_secret_operation(failure="ledger_mask")
    def mask(self, value):
        if self._failed:
            raise _RedactionError("ledger_unavailable")
        if not self._prior:
            return value
        value = self._mask(value, token=False)
        return TOKEN_FORM.sub(lambda match: self._mask(match.group(), token=True), value)
