"""Immutable patient-visible source snapshots; never imports upstream machinery."""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
import json
from chart_data import (ChartStore, CONTRACT, CONTRACT_VERSION, MAX_FILE_BYTES,
                        ContractError, IndexedTables, visible_root, visible_file)

IMPORT_VERSION = "patient-chart-snapshot-v1"
DISCLAIMER = "Synthetic data. Clinically unreviewed."


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def row_chunks(tables, name):
    yield b"["
    rows = tables.iter_payloads(name) if isinstance(tables, IndexedTables) else (canonical(row) for row in tables[name])
    for index, payload in enumerate(rows):
        yield (("," if index else "") + payload).encode()
    yield b"]"


def table_chunks(tables):
    """Exact historical canonical JSON, one normalized row at a time."""
    yield b"{"
    for position, name in enumerate(sorted(tables)):
        yield (("," if position else "") + canonical(name) + ":").encode()
        yield from row_chunks(tables, name)
    yield b"}"


def tables_digest(tables):
    digest = sha256()
    for chunk in table_chunks(tables):
        digest.update(chunk)
    return digest.hexdigest()


def indexed_snapshot(stream, contract_version):
    """Parse an already digest-verified stored snapshot with bounded row memory.

    Its historical normalized format stays unchanged. Existing snapshots are
    not subjected to new file-import limits or rebound to a newer contract.
    """
    def unique_object(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate snapshot fields.")
        return result

    decoder = json.JSONDecoder(object_pairs_hook=unique_object)
    buffer = ""
    ended = False

    def fill():
        nonlocal buffer, ended
        part = stream.read(64 * 1024)
        ended = not part
        buffer += part
        if len(buffer) > 4 * 1024 * 1024:
            raise ValueError("Unsupported snapshot row size.")

    def token(expected):
        nonlocal buffer
        while not buffer.strip() and not ended:
            fill()
        buffer = buffer.lstrip()
        if not buffer.startswith(expected):
            raise ValueError("Invalid snapshot structure.")
        buffer = buffer[len(expected):]

    def value():
        nonlocal buffer
        while True:
            buffer = buffer.lstrip()
            try:
                result, end = decoder.raw_decode(buffer)
                buffer = buffer[end:]
                return result
            except json.JSONDecodeError:
                if ended:
                    raise ValueError("Incomplete snapshot structure.") from None
                fill()

    def peek():
        nonlocal buffer
        while not buffer.strip() and not ended:
            fill()
        buffer = buffer.lstrip()
        return buffer[:1]

    tables = IndexedTables(contract_version, file_import=False)
    try:
        token("{")
        seen = set()
        while peek() != "}":
            if seen:
                token(",")
            name = value()
            if not isinstance(name, str) or name not in tables.contract or name in seen:
                raise ValueError("Unsupported snapshot table contract.")
            seen.add(name)
            token(":")
            token("[")
            first = True
            while peek() != "]":
                if not first:
                    token(",")
                tables.append(name, value())
                first = False
            token("]")
        token("}")
        if peek() or seen != set(tables.contract):
            raise ValueError("Unsupported snapshot table contract.")
        return tables.finish()
    except BaseException:
        tables.close()
        raise


@dataclass(frozen=True)
class SourceSnapshot:
    fingerprint: str
    manifest: dict
    tables: dict | IndexedTables
    dictionary: dict
    demo: bool

    def chart_store(self):
        return ChartStore(self.tables, demo=self.demo, dictionary=self.dictionary, contract_version=self.manifest["contractVersion"])


def file_manifest(directory):
    """Hash only the sixteen explicit files and optional static dictionary."""
    directory = visible_root(directory)
    files = []
    for name in CONTRACT:
        path = directory / (name + ".parquet")
        digest, count = sha256(), 0
        with visible_file(path, MAX_FILE_BYTES) as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
                count += len(block)
                if count > MAX_FILE_BYTES:
                    raise ContractError("The selected snapshot file exceeds its supported size.")
        files.append({"name": path.name, "sha256": digest.hexdigest(), "bytes": count})
    dictionary = directory / "dictionary.json"
    if dictionary.is_symlink():
        raise ContractError("The source dictionary must not be a symlink.")
    if dictionary.exists():
        if not dictionary.is_file() or dictionary.stat().st_size > 2 * 1024 * 1024:
            raise ContractError("The source dictionary is too large or unsupported.")
        content = dictionary.read_bytes()
        if len(content) > 2 * 1024 * 1024:
            raise ContractError("The source dictionary is too large.")
        dictionary_info = {"state": "present", "sha256": sha256(content).hexdigest(), "bytes": len(content)}
    else:
        dictionary_info = {"state": "absent"}
    return {"files": files, "dictionary": dictionary_info}


def snapshot_for_store(store, file_info=None):
    tables = store.snapshot_tables()
    dictionary = store.snapshot_dictionary()
    if file_info is None:
        files = []
        for name in tables:
            digest = sha256()
            for chunk in row_chunks(tables, name):
                digest.update(chunk)
            files.append({"name": name + ".fixture.json", "sha256": digest.hexdigest()})
        file_info = {"files": files,
                     "dictionary": {"state": "absent"} if dictionary.get("status") == "absent" else
                     {"state": "present", "sha256": sha256(canonical(dictionary).encode()).hexdigest()}}
    manifest = {"importVersion": IMPORT_VERSION, "contractVersion": store.contract_version,
                "sourceKind": "invented-fixture" if store.demo else "patient-visible-export", **file_info,
                "normalizedSha256": tables_digest(tables),
                "dictionaryNormalizedSha256": sha256(canonical(dictionary).encode()).hexdigest()}
    fingerprint = sha256(canonical(manifest).encode()).hexdigest()
    return SourceSnapshot(fingerprint, manifest, tables, dictionary, store.demo)
