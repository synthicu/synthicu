"""Harness-only environment access and isolated visible cohort preparation."""

from __future__ import annotations

import hashlib
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from synthicu.runner.config import RunConfig
from synthicu.runner.safety import Redactor, credential


class EnvironmentError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def prepare_cohort(cohort: Path, tasks: Path | None, destination: Path) -> str:
    """Copy just visible tables, dictionary, manifest and tasks. Never follow symlinks.

    Hash actual copied bytes, not the manifest's claims, for reproducible resume.
    The destination is harness-private and must never be mounted for a model.
    """
    from synthicu.schema import VISIBLE_TABLES

    visible = cohort / "visible"
    if visible.is_symlink() or not visible.is_dir():
        raise ValueError("cohort needs a real visible directory, not a symlink")
    allowed = {f"{t}.parquet" for t in VISIBLE_TABLES} | {"dictionary.json"}
    files = [(p, Path("visible") / p.name) for p in sorted(visible.iterdir())]
    if any(p.is_symlink() or not p.is_file() or p.name not in allowed for p, _ in files):
        raise ValueError("visible contains an unexpected file, directory or symlink")
    files += [(cohort / "manifest.json", Path("manifest.json"))]
    if tasks is not None:
        files.append((tasks, Path("tasks.jsonl")))
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "visible").mkdir()
    digest = hashlib.sha256()
    for source, relative in files:
        if source.is_symlink() or not source.is_file():
            raise ValueError("manifest and task source must be regular files")
        target = destination / relative
        shutil.copyfile(source, target)
        digest.update(str(relative).encode())
        with target.open("rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


class EnvironmentClient:
    def __init__(self, client: httpx.AsyncClient, token: str, redactor: Redactor, *, row_map=None):
        self._client, self._token, self._redactor = client, token, redactor
        self._row_map = row_map

    def private_evidence(self, ep, observation, agent_content):
        if self._row_map is None:
            return {"mapping_status": "unavailable_remote", "row_map": {}, "specimen_map": {}}
        return self._row_map.capture(ep, observation, agent_content)

    async def _request(self, method, path, *, episode_token=None, **kwargs):
        headers = {"X-Episode-Token": episode_token} if episode_token else {"X-Scorer-Token": self._token}
        try:
            response = await self._client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError:
            raise EnvironmentError("environment transport error; request not retried") from None
        if response.status_code != 200:
            # Validation bodies may echo raw submitted arguments and credentials.
            raise EnvironmentError(f"environment HTTP {response.status_code}", response.status_code)
        try:
            return response.json()
        except ValueError:
            raise EnvironmentError("environment returned invalid JSON") from None

    async def instances(self, split: str | None):
        out, offset = [], 0
        while True:
            params = {"limit": 500, "offset": offset}
            if split is not None:
                params["split"] = split
            page = await self._request("GET", "/score/instances", params=params)
            out.extend(page)
            if len(page) < 500:
                return out
            offset += len(page)

    async def reset(self, task_id, budget):
        ep = await self._request("POST", "/env/reset", json={"task_id": task_id, "budget": budget})
        self._redactor.hold(ep["agent_token"])  # until release(), after the episode's last write
        return ep

    def release(self, ep):
        """The episode has written its last event: its token leaves the live pattern.

        It stays masked if it ever appears again (Redactor.release).
        """
        self._redactor.release(ep["agent_token"])

    async def step(self, ep, name, arguments):
        return await self._request("POST", "/env/step", episode_token=ep["agent_token"],
                                   json={"episode_id": ep["episode_id"], "name": name, "arguments": arguments})

    async def close(self, ep):
        return await self._request("POST", "/env/close", json={"episode_id": ep["episode_id"]})

    async def result(self, ep, prediction):
        state = await self._request("GET", "/env/state/" + ep["episode_id"])
        if not state["done"]:
            raise EnvironmentError("episode is not finished")
        # State carries the authoritative reward. /score supplies baseline-compatible
        # metrics without reading gold or passing any of them back to the model.
        metrics = {}
        if prediction is not None and state["submitted"]:
            scored = await self._request("POST", "/score", json={"task_id": ep["gt_id"], "prediction": prediction})
            metrics = scored["metrics"]
        # Only score a confirmed valid answer. Absence, malformed submission and a
        # lost submit response do not mean that the model submitted {"answer": None}.
        return {"reward": state["reward"], "metrics": metrics, "submitted": state["submitted"]}


@asynccontextmanager
async def connect(config: RunConfig, redactor: Redactor):
    token = credential("SYNTHICU_SCORER_TOKEN", redactor)
    id_key = credential(config.id_key_env, redactor) if config.id_key_env else None
    if config.server_url and redactor.text(config.server_url) != config.server_url:
        raise ValueError("environment URL contains credential material")
    with TemporaryDirectory(prefix="synthicu-runner-") as scratch:
        row_map = None
        stay_ids = None
        if config.server_url:
            base_url = config.server_url
            transport = None
            revision = config.server_revision
        else:
            from synthicu import ChartSetError
            from synthicu.record.store import check_same_set
            from synthicu.tasks.generate import load_items
            from synthicu.tasks.source import JsonlTaskSource
            from synthicu.tools.common import process_id_key
            from synthicu.tools.server import create_app
            from synthicu.runner.retention import PrivateRowMap

            root = Path(scratch) / "cohort"
            tasks = None if config.episode_type == "rolling" else Path(config.tasks or Path(config.cohort) / "tasks.jsonl")
            revision = prepare_cohort(Path(config.cohort), tasks, root)
            try:  # the snapshot holds the same bytes; the folders of the user give the names
                check_same_set(config.cohort, load_items(root / "tasks.jsonl") if tasks else [], tasks)
            except ChartSetError as exc:
                raise ValueError(str(exc)) from None  # run-agent shows the reason of a plain ValueError alone
            # Freeze the effective key for both the existing server and the private
            # index. No key or source metadata is added to an HTTP response.
            id_key = id_key or process_id_key()
            app = create_app(root, scorer_token=token,
                             task_source=JsonlTaskSource(root / "tasks.jsonl") if tasks else None,
                             env_current=False, id_key=id_key, seed=config.seed)
            row_map = PrivateRowMap(app.state.env.cohort, app.state.env.id_key)
            stay_ids = sorted(app.state.env.stay_ids)
            transport = httpx.ASGITransport(app=app)
            base_url = "http://environment"
        async with httpx.AsyncClient(base_url=base_url, transport=transport, timeout=config.request_timeout,
                                    trust_env=False, follow_redirects=False) as client:
            if config.server_url:
                # Check route registration too: 404 alone may mean no autostart yet.
                response = await client.get("/openapi.json")
                if response.status_code != 200 or "/env/current" in response.json().get("paths", {}):
                    raise ValueError("remote server must expose OpenAPI with env_current=False")
                if (await client.get("/env/current")).status_code != 404:
                    raise ValueError("remote server exposes env/current")
            if config.episode_type == "rolling":
                from synthicu.runner.rolling import RollingClient

                yield RollingClient(client, token, redactor, row_map=row_map, stay_ids=stay_ids), revision
            else:
                yield EnvironmentClient(client, token, redactor, row_map=row_map), revision
