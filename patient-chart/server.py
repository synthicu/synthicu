#!/usr/bin/env python3
"""Loopback-only patient chart server with an explicit patient DTO boundary."""
from __future__ import annotations

import argparse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import hmac
import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from chart_data import ChartStore, CONTRACT_VERSION, ContractError, iso_time, load_visible_directory, parse_time, visible_root
from descriptive_dictionary import load_dictionary, DictionaryError
from source_snapshot import file_manifest, snapshot_for_store, DISCLAIMER
from session_store import SessionStore, SessionError

PUBLIC = Path(__file__).resolve().parent / "public"
MAX_AUTHORED_REQUEST_BYTES = 2 * 1024 * 1024
STATIC = {
    "/medication_model.js": ("medication_model.js", "text/javascript; charset=utf-8"),
    "/medication_view.js": ("medication_view.js", "text/javascript; charset=utf-8"),
    "/dictionary.js": ("dictionary.js", "text/javascript; charset=utf-8"),
    "/session_workspace.js": ("session_workspace.js", "text/javascript; charset=utf-8"),
    "/session_model.js": ("session_model.js", "text/javascript; charset=utf-8"),
    "/session_workspace.css": ("session_workspace.css", "text/css; charset=utf-8"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/chart_helpers.js": ("chart_helpers.js", "text/javascript; charset=utf-8"),
    "/time_views.js": ("time_views.js", "text/javascript; charset=utf-8"),
    "/timeline_model.js": ("timeline_model.js", "text/javascript; charset=utf-8"),
    "/patient_model.js": ("patient_model.js", "text/javascript; charset=utf-8"),
    "/patient_views.js": ("patient_views.js", "text/javascript; charset=utf-8"),
    "/patient_views.css": ("patient_views.css", "text/css; charset=utf-8"),
    "/timeline_grid.js": ("timeline_grid.js", "text/javascript; charset=utf-8"),
    "/timeline_popovers.js": ("timeline_popovers.js", "text/javascript; charset=utf-8"),
    "/document_views.js": ("document_views.js", "text/javascript; charset=utf-8"),
    "/review_search.js": ("review_search.js", "text/javascript; charset=utf-8"),
    "/review_model.js": ("review_model.js", "text/javascript; charset=utf-8"),
    "/review_workspace.js": ("review_workspace.js", "text/javascript; charset=utf-8"),
    "/review_tray.js": ("review_tray.js", "text/javascript; charset=utf-8"),
    "/review_workspace.css": ("review_workspace.css", "text/css; charset=utf-8"),
    "/review_tray.css": ("review_tray.css", "text/css; charset=utf-8"),
    "/workspace_shell.css": ("workspace_shell.css", "text/css; charset=utf-8"),
    "/time_views.css": ("time_views.css", "text/css; charset=utf-8"),
    "/document_views.css": ("document_views.css", "text/css; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}


class PatientHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    # Buffer the browser's parallel asset connections while accept is scheduled.
    request_queue_size = 64

    def server_close(self):
        super().server_close()
        if getattr(self, "sessions", None) is not None:
            self.sessions.close()
            self.sessions = None

    def handle_error(self, request, client_address):
        # Never print request objects, source content or exception tracebacks.
        pass


class PatientHandler(BaseHTTPRequestHandler):
    server_version = "PatientChart"
    sys_version = ""

    def log_message(self, format, *args):
        # Even requested URLs can contain patient identifiers or arbitrary text.
        pass

    def _respond(self, status: int, body: bytes, content_type="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, status, value):
        self._respond(status, json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))

    def send_error(self, code, message=None, explain=None):
        self._json(code, {"error": "The request could not be served."})

    def _cutoff(self, params, patient=None):
        default = self.server.default_cutoff
        if patient and self.server.mode != "fixed" and not self.server.explicit_cutoff:
            default = self.server.store.default_cutoff(patient)
        value = params.get("cutoff", [default])[0]
        cutoff = parse_time(value)
        if self.server.fixed_cutoff is not None and cutoff > self.server.fixed_cutoff:
            raise PermissionError("The requested cutoff exceeds this fixed view.")
        return iso_time(cutoff)

    def _trusted_request(self):
        # Defend the loopback service against browser DNS rebinding and cross-site
        # reads. No CORS is granted, including for the patient API.
        host = self.headers.get("Host", "")
        expected = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if len(self.headers.get_all("Host", [])) != 1 or len(self.headers.get_all("Origin", [])) > 1 or host not in expected:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {f"http://{value}" for value in expected}:
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        return True

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._trusted_request():
            self._json(403, {"error": "This local chart accepts same-origin requests only."})
            return
        if len(self.path) > 4096:
            self._json(414, {"error": "The request is too long."})
            return
        try:
            url = urlsplit(self.path)
            if url.scheme or url.netloc or url.fragment:
                raise ContractError("Unsupported request path.")
            params = parse_qs(url.query, keep_blank_values=True, max_num_fields=8, strict_parsing=True)
            if any(len(value) != 1 for value in params.values()):
                raise ContractError("Duplicate query parameters are not supported.")
            if url.path == "/api/config":
                if params:
                    raise ContractError("Unsupported query parameters.")
                self._json(200, {"contractVersion": CONTRACT_VERSION, "mode": self.server.mode,
                    "fixedCutoff": iso_time(self.server.fixed_cutoff) if self.server.fixed_cutoff is not None else None,
                    "defaultCutoff": self.server.default_cutoff, "demo": self.server.store.demo,
                    "sourceLabel": "Invented UI demonstration records" if self.server.store.demo else "Explicitly selected patient-visible export",
                    "csrfToken": self.server.csrf_token, "sessionsAvailable": True,
                    "sourceFingerprint": self.server.sessions.active_fingerprint, "disclaimer": DISCLAIMER})
            elif url.path == "/api/patients":
                if set(params) - {"cutoff"}:
                    raise ContractError("Unsupported query parameters.")
                cutoff = self._cutoff(params) if "cutoff" in params or self.server.mode == "fixed" or self.server.explicit_cutoff else None
                self._json(200, {"patients": self.server.store.patients(cutoff), "source_label": DISCLAIMER})
            elif url.path == "/api/chart":
                if set(params) - {"patient", "cutoff"} or "patient" not in params or not 1 <= len(params["patient"][0]) <= 256:
                    raise ContractError("A patient identifier and supported query are required.")
                cutoff = self._cutoff(params, params["patient"][0])
                chart = self.server.store.chart(params["patient"][0], cutoff, self.server.mode)
                self._json(200, chart)
            elif url.path == "/api/sessions":
                if params: raise ContractError("Unsupported query parameters.")
                self._json(200, self.server.sessions.list_sessions())
            elif url.path in ("/api/session", "/api/session/chart", "/api/session/record", "/api/session/events"):
                allowed = {"id", "recordId"} if url.path.endswith("/record") else {"id", "beforeRevision"} if url.path.endswith("/events") else {"id"}
                if set(params)-allowed or "id" not in params: raise ContractError("Unsupported query parameters.")
                identifier=params["id"][0]
                if url.path.endswith("/chart"):
                    value=self.server.sessions.chart(identifier,self.server.mode)
                elif url.path.endswith("/record"):
                    value=self.server.sessions.record_history(identifier,params.get("recordId",[None])[0])
                elif url.path.endswith("/events"):
                    before=int(params["beforeRevision"][0]) if "beforeRevision" in params else None
                    value=self.server.sessions.event_history(identifier,before)
                else:
                    value=self.server.sessions.get(identifier)
                self._json(200,value)
            elif url.path in STATIC and not params:
                filename, content_type = STATIC[url.path]
                path = PUBLIC / filename
                if PUBLIC.is_symlink() or path.is_symlink() or not path.is_file():
                    self._json(404, {"error": "This application asset is unavailable."})
                    return
                self._respond(200, path.read_bytes(), content_type)
            else:
                self._json(404, {"error": "This chart resource is unavailable."})
        except SessionError as exc:
            self._session_error(exc)
        except PermissionError:
            self._json(403, {"error": "The requested cutoff exceeds this fixed view."})
        except (ContractError, ValueError, OverflowError):
            self._json(400, {"error": "Invalid chart request. Check the patient and UTC cutoff."})
        except LookupError:
            self._json(404, {"error": "The patient is unavailable at this cutoff."})
        except Exception:
            self._json(500, {"error": "The chart request could not be completed."})


    def _session_error(self, exc):
        value={"error": str(exc), "code": exc.code}
        if exc.revision is not None: value["revision"]=exc.revision
        self._json(exc.status,value)

    def do_POST(self):
        # Host allowlisting alone is insufficient for writes: require the exact
        # serving origin and an ephemeral token obtainable only by same-origin JS.
        if (not self._trusted_request() or self.headers.get("Origin") != "http://"+self.headers.get("Host", "")
                or len(self.headers.get_all("X-Chart-CSRF", [])) != 1
                or not self.headers.get("X-Chart-CSRF", "").isascii()
                or not hmac.compare_digest(self.headers.get("X-Chart-CSRF", ""), self.server.csrf_token)):
            self._json(403,{"error":"A same-origin request and current CSRF token are required.","code":"csrf_required"})
            return
        routes={"/api/sessions":self.server.sessions.create,"/api/session/action":self.server.sessions.action,"/api/session/record":self.server.sessions.record_action}
        if self.path not in routes:
            self._json(405,{"error":"This resource does not accept writes.","code":"method_not_allowed"})
            return
        try:
            if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
                raise SessionError("invalid_body","A single bounded content length is required.",411)
            length_text=self.headers.get("Content-Length", "")
            if not length_text.isascii() or not length_text.isdigit():
                raise SessionError("invalid_body","A bounded content length is required.",411)
            length=int(length_text)
            # The authored envelope must fit a 100,000-character note, including
            # UTF-8 or JSON-escaped Unicode, while retaining a finite byte cap.
            limit = MAX_AUTHORED_REQUEST_BYTES if self.path == "/api/session/record" else 262144
            if not 2<=length<=limit:
                raise SessionError("body_too_large","The authored request exceeds its supported size.",413)
            if self.headers.get("Content-Type", "").split(";",1)[0].strip().lower()!="application/json":
                raise SessionError("invalid_body","JSON content is required.",415)
            self.connection.settimeout(10)
            data=self.rfile.read(length)
            if len(data)!=length: raise SessionError("invalid_body","The request body is incomplete.")
            def unique(pairs):
                result={}
                for key,value in pairs:
                    if key in result: raise ValueError()
                    result[key]=value
                return result
            def invalid_constant(value): raise ValueError()
            payload=json.loads(data.decode("utf-8"),object_pairs_hook=unique,parse_constant=invalid_constant)
            if not isinstance(payload,dict): raise ValueError()
            self._json(200,routes[self.path](payload))
        except SessionError as exc:
            self._session_error(exc)
        except (ValueError, TypeError, OverflowError, RecursionError):
            self._json(400,{"error":"The request contains unsupported fields, values or timing.","code":"invalid_request"})
        except sqlite3.Error:
            self._json(503,{"error":"The local transaction could not be saved. Keep your unsaved text and retry the same request identifier.","code":"save_unavailable"})
        except Exception:
            self._json(503,{"error":"The local request could not be completed. Keep unsaved content and retry safely.","code":"request_unavailable"})


def create_server(store: ChartStore, host="127.0.0.1", port=0, mode="review", cutoff=None, *, database=":memory:", snapshot=None):
    if host not in ("127.0.0.1", "localhost"):
        raise ContractError("The chart server must bind to a loopback address.")
    if mode not in ("review", "fixed"):
        raise ContractError("Unsupported viewing mode.")
    if mode == "fixed" and cutoff is None:
        raise ContractError("Fixed viewing mode requires an explicit UTC cutoff.")
    # Fixed mode never derives maximum availability or exposes source time bounds.
    fixed = parse_time(cutoff) if mode == "fixed" else None
    if cutoff is not None:
        default = iso_time(cutoff)
    else:
        default = store.default_cutoff()
    # Reserve the endpoint before opening a database: importing a snapshot and
    # pausing previously running sessions are persistent startup side effects.
    server = PatientHTTPServer((host, port), PatientHandler)
    try:
        server.csrf_token=secrets.token_urlsafe(32)
        server.explicit_cutoff=cutoff is not None
        server.store = store
        server.mode = mode
        server.fixed_cutoff = fixed
        server.default_cutoff = default
        server.sessions = SessionStore(database, snapshot or snapshot_for_store(store), store, fixed_ceiling=fixed)
        return server
    except BaseException:
        # Cleanup must not replace the initialization error, including a user
        # interruption. SessionStore closes its connection if construction fails.
        try:
            server.server_close()
        except BaseException:
            pass
        raise


def database_within_source(database_path, source_root):
    if database_path.is_relative_to(source_root):
        return True
    # Lexical containment misses case aliases on case-insensitive filesystems.
    # Compare each existing ancestor by filesystem identity as well.
    for ancestor in (database_path, *database_path.parents):
        try:
            if ancestor.samefile(source_root):
                return True
        except (FileNotFoundError, NotADirectoryError):
            continue
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local patient chart with durable replay and authored overlays. Synthetic data. Clinically unreviewed.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true", help="Use only the hand-authored isolated UI demonstration fixture.")
    source.add_argument("--visible-dir", type=Path, help="Absolute path to an existing, trusted generated-cohort visible directory; never the cohort parent.")
    parser.add_argument("--mode", choices=("review", "fixed"), default="review")
    parser.add_argument("--cutoff", help="UTC ISO timestamp; required for fixed mode, optional initial review cutoff.")
    parser.add_argument("--host", choices=("127.0.0.1", "localhost"), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--database", type=Path, default=Path(__file__).resolve().parent / ".runtime" / "sessions.sqlite3", help="Local durable session database, outside the source export.")
    args = parser.parse_args(argv)
    try:
        if args.demo:
            from demo_fixture import make_demo_tables
            raw = make_demo_tables()
            dictionary=None
            manifest=None
        else:
            source_root=visible_root(args.visible_dir)
            args.visible_dir=source_root
            database_path=args.database.expanduser().resolve()
            if database_within_source(database_path, source_root):
                raise ContractError("The visible source directory is input-only. Choose a separate local session database.")
            manifest=file_manifest(args.visible_dir)
            raw = load_visible_directory(args.visible_dir)
            dictionary=load_dictionary(args.visible_dir)
            if manifest!=file_manifest(args.visible_dir):
                raise ContractError("Source files changed during import. No partial snapshot was accepted.")
        store = ChartStore(raw, demo=args.demo, dictionary=dictionary)
        snapshot=snapshot_for_store(store,manifest)
        server = create_server(store, args.host, args.port, args.mode, args.cutoff,database=args.database,snapshot=snapshot)
    except (ContractError, DictionaryError, SessionError) as exc:
        # ContractError messages are deliberately fixed strings without source
        # data, identifiers, paths, or third-party exception text.
        parser.exit(2, f"{exc} No patient data was served.\n")
    except Exception:
        # Do not print input paths, row content, implementation tracebacks or
        # third-party Parquet errors, which could include source text.
        parser.exit(2, "The patient chart could not start. Check the visible contract, optional pyarrow dependency, mode and UTC cutoff. No patient data was served.\n")
    print(f"Patient chart: http://{args.host}:{server.server_port} — {args.mode} mode")
    print("Synthetic data. Clinically unreviewed.")
    if args.demo:
        print("DEMONSTRATION ONLY: hand-authored dummy records, not an existing synthetic cohort.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
