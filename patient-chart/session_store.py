"""Transactional, local-only authored overlays on immutable source snapshots.

No authored operation mutates source physiology or links an order to a result.
Replay advances only during leased browser heartbeats or explicit forward steps.
"""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import threading
import tempfile
import time
import uuid
import zlib

from chart_data import ChartStore, CONTRACT_VERSION, CONTRACTS, ContractError, IndexedTables, iso_time, parse_time
from source_snapshot import (DISCLAIMER, IMPORT_VERSION, SourceSnapshot, canonical,
                             table_chunks, tables_digest, indexed_snapshot)

SCHEMA_VERSION = 2
SPEEDS = (0.25, 0.5, 1, 2, 5, 10, 30, 60)
KINDS = ('note', 'diagnostic_order', 'medication_order')
MAX_HEARTBEAT_GAP = 2.5
MAX_TICK_ELAPSED = 1.0


class SessionError(ValueError):
    def __init__(self, code, message, status=400, revision=None):
        super().__init__(message)
        self.code, self.status, self.revision = code, status, revision


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def uuid_value(value):
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError()
    except (ValueError, AttributeError):
        raise SessionError('invalid_id', 'A canonical UUID is required.') from None
    return value


def text_value(value, limit, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or len(value) > limit or '\x00' in value:
        raise SessionError('invalid_content', 'A text field has an unsupported type or length.')
    return value


def revision_value(value):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise SessionError('invalid_revision', 'A nonnegative integer revision is required.')
    return value


def content_value(kind, payload, signing=False, clock=None):
    defaults = {
        'note': dict(title='', noteType='progress', text='', authorRole='local_user'),
        'diagnostic_order': dict(name='', category='laboratory', specimen='', priority='unspecified', plannedTime=None, instructions=''),
        'medication_order': dict(name='', dose=None, doseUnit='', route='', frequency='', plannedTime=None, duration='', instructions=''),
    }
    if kind not in defaults or not isinstance(payload, dict) or set(payload) - set(defaults[kind]):
        raise SessionError('invalid_content', 'Unsupported authored record fields.')
    value = {**defaults[kind], **payload}
    for key, item in value.items():
        if key == 'plannedTime':
            if item not in (None, ''):
                try:
                    value[key] = iso_time(item)
                except (ValueError, TypeError):
                    raise SessionError('invalid_time', 'Planned timing requires a complete UTC timestamp.') from None
                if signing and parse_time(value[key]) < parse_time(clock):
                    raise SessionError('planned_time_past', 'Planned timing precedes the session clock. Review the plan before signing.')
            else:
                value[key] = None
        elif key == 'dose':
            if item in (None, ''):
                value[key] = None
            elif not isinstance(item, str) or len(item) > 32 or not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)', item):
                raise SessionError('invalid_dose', 'Dose must be an optional finite decimal string.')
            else:
                try:
                    if not Decimal(item).is_finite():
                        raise InvalidOperation()
                except InvalidOperation:
                    raise SessionError('invalid_dose', 'Dose must be finite.') from None
        else:
            text_value(item, 100_000 if key == 'text' else 4_000 if key == 'instructions' else 160)
    if kind == 'note':
        if value['noteType'] not in ('progress', 'nursing', 'handover', 'consult', 'other') or value['authorRole'] not in ('local_user', 'nurse', 'doctor'):
            raise SessionError('invalid_content', 'Unsupported note type or stated author role.')
        if signing and not value['text'].strip():
            raise SessionError('incomplete_note', 'Enter note text before signing.')
    if kind == 'diagnostic_order' and (value['category'] not in ('laboratory', 'imaging', 'microbiology', 'other') or value['priority'] not in ('unspecified', 'routine', 'urgent')):
        raise SessionError('invalid_content', 'Unsupported diagnostic category or priority.')
    if kind != 'note' and signing and not value['name'].strip():
        raise SessionError('incomplete_order', 'Enter the intended order name before signing.')
    if kind == 'medication_order' and value['dose'] is not None and signing and not value['doseUnit'].strip():
        raise SessionError('dose_unit_required', 'Supply a dose unit when recording a dose, or leave the dose unknown.')
    return value


def verified_snapshot_bytes(payload, expected_hash, *, materialize=False):
    """Validate a complete zlib stream with bounded temporary output chunks.

    An unverified/corrupt blob must not allocate its whole expanded payload.
    Historical valid content has no new size cap; its existing canonical digest
    must match before a caller asks to materialize JSON. This is corruption
    detection, not protection from a self-consistent database crafted locally.
    """
    if not isinstance(payload, bytes) or not isinstance(expected_hash, str):
        raise ValueError('Invalid compressed snapshot.')
    verified_snapshot_stream(io.BytesIO(payload), expected_hash)
    return zlib.decompress(payload) if materialize else None


def verified_snapshot_stream(stream, expected_hash, target=None):
    """Verify the same stored zlib bytes without loading the database BLOB."""
    decoder, digest = zlib.decompressobj(), hashlib.sha256()
    chunk_size = 64 * 1024
    for pending in iter(lambda: stream.read(chunk_size), b''):
        while pending:
            expanded = decoder.decompress(pending, chunk_size)
            digest.update(expanded)
            if target is not None:
                target.write(expanded)
            if decoder.unused_data:
                raise ValueError('Trailing compressed snapshot data.')
            pending = decoder.unconsumed_tail
    while True:
        expanded = decoder.decompress(b'', chunk_size)
        if not expanded:
            break
        digest.update(expanded)
        if target is not None:
            target.write(expanded)
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail or digest.hexdigest() != expected_hash:
        raise ValueError('Incomplete or mismatched compressed snapshot.')


@contextmanager
def compressed_tables(tables):
    """Spool a canonical snapshot to disk, preserving the v1 import format."""
    with tempfile.TemporaryFile() as stream:
        if isinstance(tables, IndexedTables):
            encoder, digest = zlib.compressobj(), hashlib.sha256()
            for chunk in table_chunks(tables):
                digest.update(chunk)
                stream.write(encoder.compress(chunk))
            stream.write(encoder.flush())
            checksum = digest.hexdigest()
        else:
            payload = canonical(tables).encode()
            checksum = hashlib.sha256(payload).hexdigest()
            stream.write(zlib.compress(payload))
        size = stream.tell()
        stream.seek(0)
        yield stream, checksum, size


class SessionStore:
    def __init__(self, database, snapshot: SourceSnapshot, source_store=None, fixed_ceiling=None, monotonic=time.monotonic, now=utc_now):
        if snapshot.manifest.get('importVersion') != IMPORT_VERSION or snapshot.manifest.get('contractVersion') not in CONTRACTS:
            raise SessionError('source_version', 'This snapshot requires a compatible source contract.', 409)
        self.path = str(database)
        self.active_fingerprint = snapshot.fingerprint
        self.fixed_ceiling = iso_time(fixed_ceiling) if fixed_ceiling is not None else None
        self.monotonic, self.now = monotonic, now
        self._lock = threading.RLock()
        self._anchors = {}
        self._anchor_revisions = {}
        self._allowed_stored = set()
        # A supplied validated cache is an optimization, never a second source
        # of truth. Repeated row IDs or a matching dictionary version are not
        # sufficient to bind it to this immutable fingerprint.
        source_tables = source_store.snapshot_tables() if source_store is not None else None
        if source_store is not None and (
                source_store.contract_version != snapshot.manifest["contractVersion"]
                or source_store.demo != snapshot.demo
                or source_store.snapshot_dictionary() != snapshot.dictionary
                or (source_tables is not snapshot.tables and tables_digest(source_tables) != tables_digest(snapshot.tables))):
            raise SessionError('source_mismatch', 'The supplied chart cache does not match its immutable source snapshot.', 409)
        self._sources = {snapshot.fingerprint: source_store or snapshot.chart_store()}
        if self.path != ':memory:':
            path = Path(self.path)
            if path.is_symlink() or path.parent.is_symlink():
                raise SessionError('unsafe_database', 'The session database must not use a symlink.', 503)
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10, check_same_thread=False, isolation_level=None)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA busy_timeout=10000')
            # Reject incompatible files before changing their persistent journal
            # mode. Hold a write reservation so schema/header reads are coherent.
            with self._transaction():
                self._schema_version()
            deadline = time.monotonic() + 10
            while True:
                try:
                    self.db.execute('PRAGMA journal_mode=WAL')
                    break
                except sqlite3.OperationalError as exc:
                    if getattr(exc, 'sqlite_errorcode', None) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() >= deadline:
                        raise
                    # Concurrent first-open connections may both request the
                    # journal transition; retry that bounded initialization step.
                    time.sleep(0.01)
            self.db.execute('PRAGMA synchronous=FULL')
            self._migrate()
            self._import(snapshot)
            with self._transaction():
                for session in self.db.execute('SELECT * FROM sessions WHERE paused=0').fetchall():
                    self.db.execute('UPDATE sessions SET paused=1,revision=revision+1,updated_at=? WHERE id=?', (self.now(), session['id']))
                    self._event(session['id'], 'restart_paused', None, session['clock'], session['revision'] + 1)
        except BaseException:
            self.db.close()
            self.db = None
            raise

    def close(self):
        with self._lock:
            if self.db is not None:
                self.db.close()
                self.db = None

    @contextmanager
    def _transaction(self):
        with self._lock:
            self.db.execute('BEGIN IMMEDIATE')
            anchors, anchor_revisions, allowed = dict(self._anchors), dict(self._anchor_revisions), set(self._allowed_stored)
            try:
                yield
                self.db.execute('COMMIT')
            except BaseException:
                # SQLite can automatically roll back a failed transaction (for
                # example SQLITE_FULL). Do not mask that failure with a second
                # ROLLBACK, and always restore the nonpersistent replay lease.
                try:
                    if self.db.in_transaction:
                        self.db.execute('ROLLBACK')
                finally:
                    self._anchors, self._anchor_revisions, self._allowed_stored = anchors, anchor_revisions, allowed
                raise

    def _schema_version(self):
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version < 0 or version > SCHEMA_VERSION:
            raise SessionError('unsupported_schema', 'This database needs a newer application. Preserve it and use a compatible version.', 503)
        if self.db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise SessionError('database_integrity', 'The session database failed its integrity check. Preserve it for recovery.', 503)
        if version == 0 and self.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
            raise SessionError('unsupported_schema', 'An unversioned existing database cannot be migrated automatically.', 503)
        return version

    def _migrate(self):
        with self._transaction():
            version = self._schema_version()
        if 0 < version < SCHEMA_VERSION and self.path != ':memory:':
            backup = self.path + '.migration-v' + str(version) + '-' + str(uuid.uuid4()) + '.backup'
            target = sqlite3.connect(backup)
            try:
                self.db.backup(target)
            finally:
                target.close()
        with self._transaction():
            # Another process may have completed this migration while we waited
            # for the writer lock or made a recoverable pre-migration backup.
            version = self._schema_version()
            if version < 1:
                statements = [
                    'CREATE TABLE snapshots(fingerprint TEXT PRIMARY KEY,manifest TEXT NOT NULL,payload BLOB NOT NULL,dictionary TEXT NOT NULL,demo INTEGER NOT NULL,created_at TEXT NOT NULL,complete INTEGER NOT NULL CHECK(complete IN (0,1)))',
                    'CREATE TABLE sessions(id TEXT PRIMARY KEY,label TEXT NOT NULL,patient TEXT NOT NULL,source_fingerprint TEXT NOT NULL REFERENCES snapshots(fingerprint),revision INTEGER NOT NULL,start_time TEXT NOT NULL,clock TEXT NOT NULL,ceiling TEXT NOT NULL,paused INTEGER NOT NULL,speed REAL NOT NULL,archived INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,reset_from TEXT REFERENCES sessions(id))',
                    'CREATE TABLE records(id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES sessions(id),kind TEXT NOT NULL,state TEXT NOT NULL,revision INTEGER NOT NULL,content TEXT NOT NULL,parent_id TEXT REFERENCES records(id),replaces_id TEXT REFERENCES records(id),replaced_by TEXT REFERENCES records(id),created_time TEXT NOT NULL,updated_time TEXT NOT NULL,signed_time TEXT,cancelled_time TEXT,cancel_reason TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)',
                    'CREATE TABLE record_versions(record_id TEXT NOT NULL REFERENCES records(id),revision INTEGER NOT NULL,payload TEXT NOT NULL,clinical_time TEXT NOT NULL,audit_time TEXT NOT NULL,PRIMARY KEY(record_id,revision))',
                    'CREATE TABLE events(id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES sessions(id),type TEXT NOT NULL,record_id TEXT,clinical_time TEXT NOT NULL,audit_time TEXT NOT NULL,revision INTEGER NOT NULL)',
                    'CREATE INDEX records_session ON records(session_id)',
                    'CREATE INDEX events_session ON events(session_id,revision,audit_time,id)',
                ]
                for statement in statements:
                    self.db.execute(statement)
                self.db.execute('PRAGMA user_version=1')
            if version < 2:
                self.db.execute('CREATE TABLE commands(scope TEXT NOT NULL,request_id TEXT NOT NULL,request_hash TEXT NOT NULL,response TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(scope,request_id))')
                self.db.execute("CREATE TRIGGER immutable_snapshot_update BEFORE UPDATE ON snapshots BEGIN SELECT RAISE(ABORT,'Immutable source snapshot'); END")
                self.db.execute("CREATE TRIGGER immutable_snapshot_delete BEFORE DELETE ON snapshots BEGIN SELECT RAISE(ABORT,'Immutable source snapshot'); END")
                self.db.execute("CREATE TRIGGER immutable_version_update BEFORE UPDATE ON record_versions BEGIN SELECT RAISE(ABORT,'Immutable record version'); END")
                self.db.execute("CREATE TRIGGER immutable_version_delete BEFORE DELETE ON record_versions BEGIN SELECT RAISE(ABORT,'Immutable record version'); END")
                self.db.execute("CREATE TRIGGER immutable_event_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'Immutable session event'); END")
                self.db.execute("CREATE TRIGGER immutable_event_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'Immutable session event'); END")
                self.db.execute("CREATE TRIGGER immutable_signed_content BEFORE UPDATE ON records WHEN OLD.state != 'draft' AND (NEW.content != OLD.content OR NEW.kind != OLD.kind OR NEW.signed_time IS NOT OLD.signed_time OR NEW.session_id != OLD.session_id) BEGIN SELECT RAISE(ABORT,'Immutable signed content'); END")
                self.db.execute("CREATE TRIGGER immutable_record_delete BEFORE DELETE ON records BEGIN SELECT RAISE(ABORT,'Authored history must be preserved'); END")
                self.db.execute('PRAGMA user_version=2')

    def _import(self, snapshot):
        if snapshot.manifest.get('importVersion') != IMPORT_VERSION or snapshot.manifest.get('contractVersion') not in CONTRACTS:
            raise SessionError('source_version','This snapshot requires a compatible source contract.',409)
        if snapshot.manifest.get('sourceKind') != ('invented-fixture' if snapshot.demo else 'patient-visible-export'):
            raise SessionError('source_mismatch', 'Source provenance does not match its immutable fingerprint.', 409)
        if hashlib.sha256(canonical(snapshot.dictionary).encode()).hexdigest() != snapshot.manifest['dictionaryNormalizedSha256'] or hashlib.sha256(canonical(snapshot.manifest).encode()).hexdigest() != snapshot.fingerprint:
            raise SessionError('source_mismatch', 'The source snapshot fingerprint does not match its contents.', 409)
        with compressed_tables(snapshot.tables) as (payload, checksum, size):
            if checksum != snapshot.manifest['normalizedSha256']:
                raise SessionError('source_mismatch', 'The source snapshot fingerprint does not match its contents.', 409)
            self._import_payload(snapshot, payload, size)

    def _import_payload(self, snapshot, payload, size):
        with self._transaction():
            existing = self.db.execute('SELECT rowid,manifest,dictionary,demo,complete FROM snapshots WHERE fingerprint=?', (snapshot.fingerprint,)).fetchone()
            if existing:
                if existing['complete'] != 1 or existing['manifest'] != canonical(snapshot.manifest):
                    raise SessionError('incomplete_import', 'The stored source import is incomplete or inconsistent. Preserve the database and use a verified snapshot.', 409)
                # Do not trust a matching filename or fingerprint label over content.
                try:
                    with self.db.blobopen('snapshots', 'payload', existing['rowid'], readonly=True) as stream:
                        verified_snapshot_stream(stream, snapshot.manifest['normalizedSha256'])
                    if existing['dictionary'] != canonical(snapshot.dictionary) or bool(existing['demo']) != snapshot.demo:
                        raise ValueError()
                except (ValueError, zlib.error, TypeError):
                    raise SessionError('source_mismatch', 'Stored immutable source content failed verification.', 409) from None
                return
            cursor = self.db.execute('INSERT INTO snapshots VALUES(?,?,zeroblob(?),?,?,?,1)',
                (snapshot.fingerprint, canonical(snapshot.manifest), size, canonical(snapshot.dictionary), int(snapshot.demo), self.now()))
            with self.db.blobopen('snapshots', 'payload', cursor.lastrowid) as target:
                for block in iter(lambda: payload.read(64 * 1024), b''):
                    target.write(block)

    def _source(self, fingerprint):
        if fingerprint not in self._sources:
            row = self.db.execute('SELECT rowid,manifest,dictionary,demo FROM snapshots WHERE fingerprint=? AND complete=1', (fingerprint,)).fetchone()
            if row is None:
                raise SessionError('source_unavailable', 'The bound immutable source snapshot is unavailable. Create a fresh session on a verified import.', 409)
            try:
                manifest = json.loads(row['manifest'])
                if not isinstance(manifest, dict): raise ValueError()
                if manifest.get('importVersion') != IMPORT_VERSION or manifest.get('contractVersion') not in CONTRACTS:
                    raise SessionError('source_version','The stored snapshot requires a compatible source contract. Preserve it and use the matching application.',409)
                if manifest.get('sourceKind') != ('invented-fixture' if row['demo'] else 'patient-visible-export'):
                    raise ValueError()
                dictionary = json.loads(row['dictionary'])
                if hashlib.sha256(canonical(manifest).encode()).hexdigest() != fingerprint or hashlib.sha256(canonical(dictionary).encode()).hexdigest() != manifest['dictionaryNormalizedSha256']:
                    raise ValueError()
                with tempfile.TemporaryFile() as raw:
                    with self.db.blobopen('snapshots', 'payload', row['rowid'], readonly=True) as stream:
                        verified_snapshot_stream(stream, manifest['normalizedSha256'], raw)
                    raw.seek(0)
                    with io.TextIOWrapper(raw, encoding='utf-8') as text:
                        tables = indexed_snapshot(text, manifest['contractVersion'])
                self._sources[fingerprint] = ChartStore(tables, demo=bool(row['demo']), dictionary=dictionary, contract_version=manifest["contractVersion"])
            except SessionError:
                raise
            except (ValueError, zlib.error, KeyError, TypeError, AttributeError):
                raise SessionError('source_mismatch', 'The bound source snapshot failed verification. Preserve it; do not remap source identifiers.', 409) from None
        return self._sources[fingerprint]

    def _effective_ceiling(self, session):
        ceiling = session['ceiling']
        if self.fixed_ceiling and parse_time(self.fixed_ceiling) < parse_time(ceiling):
            ceiling = self.fixed_ceiling
        return ceiling

    def _session(self, identifier, allow_archived=False, permit_stored=False):
        uuid_value(identifier)
        session = self.db.execute('SELECT * FROM sessions WHERE id=?', (identifier,)).fetchone()
        if session is None:
            raise SessionError('not_found', 'The requested local session is unavailable.', 404)
        if session['source_fingerprint'] != self.active_fingerprint and identifier not in self._allowed_stored and not permit_stored:
            raise SessionError('source_mismatch', 'This session uses a different immutable snapshot. Reopen that stored snapshot explicitly or create a fresh session; identifiers cannot be remapped.', 409, session['revision'])
        if parse_time(session['clock']) > parse_time(self._effective_ceiling(session)):
            raise SessionError('server_ceiling', 'This session clock exceeds the server ceiling. Create a fresh bounded session or reopen under an authorized server boundary.', 403)
        if session['archived'] and not allow_archived:
            raise SessionError('session_archived', 'Reopen this archived session before changing it.', 409, session['revision'])
        return session

    def _summary(self, session):
        if parse_time(session['clock']) > parse_time(self._effective_ceiling(session)):
            return dict(id=session['id'],label='Unavailable under this server ceiling',patient=None,sourceFingerprint=session['source_fingerprint'],
                        revision=session['revision'],startTime=None,clock=None,ceiling=self._effective_ceiling(session),paused=True,speed=1,
                        archived=bool(session['archived']),createdAt=None,updatedAt=None,resetFrom=None,sourceState='unavailable',available=False)
        return dict(id=session['id'],label=session['label'],patient=session['patient'],sourceFingerprint=session['source_fingerprint'],
                    revision=session['revision'],startTime=session['start_time'],clock=session['clock'],ceiling=self._effective_ceiling(session),
                    paused=bool(session['paused']),speed=session['speed'],archived=bool(session['archived']),createdAt=session['created_at'],
                    updatedAt=session['updated_at'],resetFrom=session['reset_from'],
                    sourceState='current' if session['source_fingerprint']==self.active_fingerprint else 'stored',
                    available=parse_time(session['clock']) <= parse_time(self._effective_ceiling(session)))

    def _record_dto(self, record):
        return dict(id=record['id'],sessionId=record['session_id'],kind=record['kind'],state=record['state'],revision=record['revision'],
                    content=json.loads(record['content']),parentId=record['parent_id'],replacesId=record['replaces_id'],replacedBy=record['replaced_by'],
                    createdTime=record['created_time'],updatedTime=record['updated_time'],signedTime=record['signed_time'],cancelledTime=record['cancelled_time'],
                    cancelReason=record['cancel_reason'],createdAt=record['created_at'],updatedAt=record['updated_at'])

    def _bundle(self, session):
        records = [self._record_dto(row) for row in self.db.execute('SELECT * FROM records WHERE session_id=? ORDER BY created_at,id', (session['id'],))]
        page = self._events_page(session['id'])
        return dict(session=self._summary(session),records=records,events=page['events'],eventCount=page['eventCount'],eventsTruncated=page['eventsTruncated'],nextBeforeRevision=page['nextBeforeRevision'],
                    queue=dict(drafts=[r['id'] for r in records if r['state']=='draft'],
                               signedOrders=[r['id'] for r in records if r['kind']!='note' and r['state']=='signed']),disclaimer=DISCLAIMER)

    def _events_page(self, identifier, before=None):
        rows = self.db.execute('SELECT * FROM events WHERE session_id=? AND revision<? ORDER BY revision DESC,audit_time DESC,id DESC LIMIT 101',
                               (identifier, before if before is not None else 2**63-1)).fetchall()
        # Never split two events in one revision across pages.
        if len(rows)>100:
            boundary=rows[99]['revision']
            rows=[r for r in rows if r['revision']>=boundary]
            rows=self.db.execute('SELECT * FROM events WHERE session_id=? AND revision<? AND revision>=? ORDER BY revision DESC,audit_time DESC,id DESC',
                                 (identifier,before if before is not None else 2**63-1,boundary)).fetchall()
        events=[dict(id=r['id'],type=r['type'],recordId=r['record_id'],clinicalTime=r['clinical_time'],auditTime=r['audit_time'],revision=r['revision']) for r in reversed(rows)]
        count=self.db.execute('SELECT COUNT(*) FROM events WHERE session_id=?',(identifier,)).fetchone()[0]
        more=bool(events and self.db.execute('SELECT 1 FROM events WHERE session_id=? AND revision<? LIMIT 1',(identifier,events[0]['revision'])).fetchone())
        return dict(events=events,eventCount=count,eventsTruncated=more,nextBeforeRevision=events[0]['revision'] if more else None)

    def event_history(self, identifier, before=None):
        with self._lock:
            self._session(identifier,allow_archived=True)
            if before is not None: revision_value(before)
            return {**self._events_page(identifier,before), 'disclaimer':DISCLAIMER}

    def list_sessions(self):
        with self._lock:
            # A different server may share this database, source or ceiling.
            # Only this instance can evaluate its own monotonic replay leases.
            for identifier in tuple(self._anchors):
                try:
                    self._expire(identifier)
                except SessionError as exc:
                    if exc.code not in ('source_mismatch', 'server_ceiling', 'not_found'):
                        raise
                    self._clear_anchor(identifier)
            return dict(sessions=[self._summary(row) for row in self.db.execute('SELECT * FROM sessions ORDER BY updated_at DESC,id')],
                        sourceFingerprint=self.active_fingerprint,disclaimer=DISCLAIMER)

    def get(self, identifier):
        with self._lock:
            self._expire(identifier)
            return self._bundle(self._session(identifier, allow_archived=True))

    def chart(self, identifier, mode='review'):
        with self._lock:
            self._expire(identifier)
            session = self._session(identifier, allow_archived=True)
            chart = self._source(session['source_fingerprint']).chart(session['patient'], session['clock'], mode)
            bundle = self._bundle(session)
            chart.update(session=bundle['session'],authored={key:bundle[key] for key in ('records','events','queue','eventCount','eventsTruncated','nextBeforeRevision')},disclaimer=DISCLAIMER)
            return chart

    def record_history(self, identifier, record_id):
        with self._lock:
            self._session(identifier,allow_archived=True)
            record = self._record(identifier,record_id)
            return dict(record=self._record_dto(record),history=[json.loads(row['payload']) for row in self.db.execute('SELECT payload FROM record_versions WHERE record_id=? ORDER BY revision',(record_id,))],disclaimer=DISCLAIMER)

    def _event(self, session_id, event_type, record_id, clock, revision):
        self.db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?)', (str(uuid.uuid4()),session_id,event_type,record_id,clock,self.now(),revision))

    def _version(self, record_id):
        record = self.db.execute('SELECT * FROM records WHERE id=?',(record_id,)).fetchone()
        self.db.execute('INSERT INTO record_versions VALUES(?,?,?,?,?)',(record_id,record['revision'],canonical(self._record_dto(record)),record['updated_time'],self.now()))

    def _idempotent(self, scope, payload, operation):
        request_id = uuid_value(payload.get('requestId'))
        request_hash = hashlib.sha256(canonical(payload).encode()).hexdigest()
        with self._transaction():
            previous = self.db.execute('SELECT * FROM commands WHERE scope=? AND request_id=?',(scope,request_id)).fetchone()
            if previous:
                if previous['request_hash'] != request_hash:
                    raise SessionError('idempotency_conflict','This request identifier was already used for different content.',409)
                receipt=json.loads(zlib.decompress(previous['response']))
                target=receipt.get('sessionId') or receipt['session']['id']
                current=self._session(target,allow_archived=True,permit_stored=payload.get('action')=='reopen' and payload.get('allowStoredSnapshot') is True)
                if payload.get('action')=='reopen' and payload.get('allowStoredSnapshot') is True:
                    self._source(current['source_fingerprint'])
                    self._allowed_stored.add(current['id'])
                # The durable receipt deduplicates the write; rebuilding the
                # response preserves current pause/revision/ceiling after restart.
                return self._bundle(current)
            result = operation()
            # Store a compact outcome receipt, not repeated copies of all authored
            # text and audit history on every replay heartbeat.
            receipt=zlib.compress(canonical({'sessionId':result['session']['id']}).encode())
            self.db.execute('INSERT INTO commands VALUES(?,?,?,?,?)',(scope,request_id,request_hash,receipt,self.now()))
            return result

    def _new_session(self, patient, start, label, fingerprint, reset_from=None):
        source = self._source(fingerprint)
        try:
            if self.fixed_ceiling:
                source.chart(patient, self.fixed_ceiling)
            bounds = source.stay_bounds(patient)
        except (LookupError, ValueError):
            raise SessionError('patient_unavailable','The selected stay is unavailable in this snapshot.',404) from None
        clock = iso_time(start or bounds['start'])
        ceiling = bounds['latest']
        if self.fixed_ceiling and parse_time(self.fixed_ceiling) < parse_time(ceiling):
            ceiling = self.fixed_ceiling
        if parse_time(clock) < parse_time(bounds['start']) or parse_time(clock) > parse_time(ceiling):
            raise SessionError('clock_bounds','Session start must fit this stay and the server ceiling.')
        try:
            source.chart(patient,clock)
        except LookupError:
            raise SessionError('patient_unavailable','The selected stay is not yet available at this start.',404) from None
        identifier, audit = str(uuid.uuid4()), self.now()
        self.db.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (identifier,text_value(label or 'Local review session',120),patient,fingerprint,0,clock,clock,ceiling,1,1.0,0,audit,audit,reset_from))
        self._event(identifier,'session_created',None,clock,0)
        return self.db.execute('SELECT * FROM sessions WHERE id=?',(identifier,)).fetchone()

    def create(self, payload):
        if set(payload) - {'requestId','patient','startTime','label','sourceFingerprint'}:
            raise SessionError('invalid_fields','Unsupported session creation fields.')
        patient = text_value(payload.get('patient'),256)
        if payload.get('sourceFingerprint') != self.active_fingerprint:
            raise SessionError('source_mismatch','The selected source changed. Refresh source context before creating a new session.',409)
        return self._idempotent('create',payload,lambda:self._bundle(self._new_session(patient,payload.get('startTime'),payload.get('label'),self.active_fingerprint)))

    def _check_revision(self, session, payload):
        if revision_value(payload.get('expectedRevision')) != session['revision']:
            raise SessionError('stale_revision','This session changed in another request or tab. Refresh before retrying; your unsaved content remains local.',409,session['revision'])

    def _clear_anchor(self, identifier):
        self._anchors.pop(identifier, None)
        self._anchor_revisions.pop(identifier, None)

    def _set_anchor(self, identifier, revision):
        self._anchors[identifier] = self.monotonic()
        self._anchor_revisions[identifier] = revision

    def _owns_anchor(self, session):
        identifier = session['id']
        return identifier in self._anchors and self._anchor_revisions.get(identifier) == session['revision']

    def _expire(self, identifier):
        if identifier not in self._anchors:
            return
        session = self._session(identifier,allow_archived=True)
        if session['paused'] or not self._owns_anchor(session):
            self._clear_anchor(identifier)
        elif self.monotonic()-self._anchors[identifier] > MAX_HEARTBEAT_GAP:
            with self._transaction():
                session = self._session(identifier,allow_archived=True)
                if not session['paused'] and self._owns_anchor(session):
                    self.db.execute('UPDATE sessions SET paused=1,revision=revision+1,updated_at=? WHERE id=?',(self.now(),identifier))
                    self._event(identifier,'connection_paused',None,session['clock'],session['revision']+1)
            self._clear_anchor(identifier)

    def action(self,payload):
        if set(payload)-{'id','requestId','expectedRevision','action','speed','seconds','startTime','label','allowStoredSnapshot'}:
            raise SessionError('invalid_fields','Unsupported session action fields.')
        identifier = uuid_value(payload.get('id'))
        action = payload.get('action')
        def apply():
            session = self._session(identifier,allow_archived=action in ('reopen','reset'),permit_stored=action=='reopen' and payload.get('allowStoredSnapshot') is True)
            self._check_revision(session,payload)
            if action=='reset':
                previous_label = session['label']
                fresh_label = previous_label if previous_label.endswith(' (fresh)') else previous_label[:112] + ' (fresh)'
                fresh=self._new_session(session['patient'],payload.get('startTime') or session['start_time'],payload.get('label') or fresh_label,session['source_fingerprint'],identifier)
                self._event(identifier,'fresh_session_created',None,session['clock'],session['revision']+1)
                self.db.execute('UPDATE sessions SET paused=1,revision=revision+1,updated_at=? WHERE id=?',(self.now(),identifier))
                self._clear_anchor(identifier)
                if session['source_fingerprint'] != self.active_fingerprint: self._allowed_stored.add(fresh['id'])
                return self._bundle(fresh)
            if action in ('tick','pause') and session['paused']:
                return self._bundle(session)
            if action == 'tick' and not self._owns_anchor(session):
                # An automatic heartbeat cannot take ownership from another
                # instance or evaluate elapsed time using an obsolete anchor.
                self._clear_anchor(identifier)
                return self._bundle(session)
            changes={}
            clock=session['clock']
            if action in ('pause','reopen','archive'):
                if action=='reopen':
                    self._source(session['source_fingerprint'])
                    self._allowed_stored.add(identifier)
                    changes['archived']=0
                if action=='archive': changes['archived']=1
                changes['paused']=1
                self._clear_anchor(identifier)
            elif action=='resume':
                if parse_time(clock)>=parse_time(self._effective_ceiling(session)):
                    raise SessionError('clock_ceiling','This session is at its replay ceiling.',409,session['revision'])
                changes['paused']=0
                self._set_anchor(identifier, session['revision'] + 1)
            elif action=='speed':
                speed=payload.get('speed')
                if isinstance(speed,bool) or speed not in SPEEDS:
                    raise SessionError('invalid_speed','Unsupported replay speed.')
                changes['speed']=speed
                if not session['paused']: self._set_anchor(identifier, session['revision'] + 1)
            elif action in ('step','next','tick'):
                ceiling=self._effective_ceiling(session)
                if action=='step':
                    seconds=payload.get('seconds')
                    if not isinstance(seconds,(int,float)) or isinstance(seconds,bool) or not 0<seconds<=86400:
                        raise SessionError('invalid_step','Forward steps require between 0 and 86400 seconds.')
                    clock=iso_time(min(parse_time(ceiling),parse_time(clock)+timedelta(seconds=seconds)))
                    changes['paused']=1
                    self._clear_anchor(identifier)
                elif action=='next':
                    following=self._source(session['source_fingerprint']).next_available(session['patient'],clock,ceiling)
                    clock=following or clock
                    changes['paused']=1
                    self._clear_anchor(identifier)
                elif not session['paused']:
                    elapsed=self.monotonic()-self._anchors.get(identifier,-1e30)
                    if elapsed<0 or elapsed>MAX_HEARTBEAT_GAP:
                        changes['paused']=1
                        action_event='connection_paused'
                    else:
                        clock=iso_time(min(parse_time(ceiling),parse_time(clock)+timedelta(seconds=min(elapsed,MAX_TICK_ELAPSED)*session['speed'])))
                    self._set_anchor(identifier, session['revision'] + 1)
                if parse_time(clock)>=parse_time(ceiling): changes['paused']=1
                changes['clock']=clock
            else:
                raise SessionError('invalid_action','Unsupported session action.')
            changes.update(revision=session['revision']+1,updated_at=self.now())
            self.db.execute('UPDATE sessions SET '+','.join(key+'=?' for key in changes)+' WHERE id=?',(*changes.values(),identifier))
            self._event(identifier,locals().get('action_event',action),None,clock,session['revision']+1)
            return self._bundle(self.db.execute('SELECT * FROM sessions WHERE id=?',(identifier,)).fetchone())
        return self._idempotent('session:'+identifier,payload,apply)

    def _record(self,session_id,record_id):
        uuid_value(record_id)
        record=self.db.execute('SELECT * FROM records WHERE id=? AND session_id=?',(record_id,session_id)).fetchone()
        if record is None: raise SessionError('record_unavailable','The authored record is unavailable in this session.',404)
        return record

    def record_action(self,payload):
        if set(payload)-{'id','requestId','expectedRevision','action','recordId','recordRevision','kind','content','reason'}:
            raise SessionError('invalid_fields','Unsupported authored action fields.')
        identifier=uuid_value(payload.get('id'))
        def apply():
            session=self._session(identifier)
            self._check_revision(session,payload)
            if not session['paused']:
                raise SessionError('pause_required','Pause replay before editing or signing authored records.',409,session['revision'])
            action=payload.get('action')
            clock,audit=session['clock'],self.now()
            record=None
            if action!='create':
                record=self._record(identifier,payload.get('recordId'))
                if revision_value(payload.get('recordRevision'))!=record['revision']:
                    raise SessionError('stale_record','This record changed. Reload its saved version before retrying.',409,session['revision'])
            if action in ('create','addendum','replace'):
                parent,replaces=None,None
                kind=payload.get('kind')
                initial=payload.get('content',{})
                if action=='addendum':
                    if record['kind']!='note' or record['state']!='signed':
                        raise SessionError('invalid_transition','Addenda require a signed authored note.',409)
                    kind,parent='note',record['id']
                    if 'content' not in payload: initial={'noteType':json.loads(record['content'])['noteType']}
                elif action=='replace':
                    if record['kind']=='note' or record['state']!='signed':
                        raise SessionError('invalid_transition','Replacement drafts require an active signed authored order.',409)
                    if self.db.execute("SELECT id FROM records WHERE replaces_id=? AND state='draft'",(record['id'],)).fetchone():
                        raise SessionError('replacement_exists','An unfinished replacement draft already exists for this order.',409)
                    kind,replaces=record['kind'],record['id']
                    initial=payload.get('content',json.loads(record['content']))
                content=content_value(kind,initial)
                rid=str(uuid.uuid4())
                self.db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (rid,identifier,kind,'draft',0,canonical(content),parent,replaces,None,clock,clock,None,None,None,audit,audit))
                self._version(rid)
            elif action=='save':
                if record['state']!='draft': raise SessionError('immutable_signed','Signed or cancelled content cannot be edited. Use an addendum or replacement.',409)
                content=content_value(record['kind'],payload.get('content'))
                rid=record['id']
                self.db.execute('UPDATE records SET content=?,revision=revision+1,updated_time=?,updated_at=? WHERE id=?',(canonical(content),clock,audit,rid))
                self._version(rid)
            elif action=='sign':
                if record['state']!='draft': raise SessionError('invalid_transition','Only an unsigned draft can be signed.',409)
                content_value(record['kind'],json.loads(record['content']),signing=True,clock=clock)
                rid=record['id']
                if record['replaces_id']:
                    original=self._record(identifier,record['replaces_id'])
                    if original['state']!='signed': raise SessionError('replacement_stale','The original order is no longer active. Review the replacement draft.',409)
                    self.db.execute("UPDATE records SET state='replaced',replaced_by=?,revision=revision+1,updated_time=?,updated_at=? WHERE id=?",(rid,clock,audit,original['id']))
                    self._version(original['id'])
                    self._event(identifier,'order_replaced',original['id'],clock,session['revision']+1)
                self.db.execute("UPDATE records SET state='signed',signed_time=?,revision=revision+1,updated_time=?,updated_at=? WHERE id=?",(clock,clock,audit,rid))
                self._version(rid)
            elif action=='cancel':
                if record['kind']=='note' or record['state']!='signed': raise SessionError('invalid_transition','Only an active signed authored order can be cancelled.',409)
                reason=text_value(payload.get('reason',''),1000)
                if not reason.strip(): raise SessionError('reason_required','Record a cancellation reason.')
                rid=record['id']
                self.db.execute("UPDATE records SET state='cancelled',cancelled_time=?,cancel_reason=?,revision=revision+1,updated_time=?,updated_at=? WHERE id=?",(clock,reason,clock,audit,rid))
                self._version(rid)
            else: raise SessionError('invalid_action','Unsupported authored record action.')
            self.db.execute('UPDATE sessions SET revision=revision+1,updated_at=? WHERE id=?',(audit,identifier))
            self._event(identifier,'authored_'+action,rid,clock,session['revision']+1)
            return self._bundle(self.db.execute('SELECT * FROM sessions WHERE id=?',(identifier,)).fetchone())
        return self._idempotent('session:'+identifier,payload,apply)
