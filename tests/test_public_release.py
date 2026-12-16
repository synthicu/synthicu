"""Public package and payload smoke check. Synthetic data. Clinically unreviewed."""
import hashlib
import json
from pathlib import Path

import synthicu


def test_public_package_and_payload():
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "PUBLIC_TREE_MANIFEST.json").read_text())
    assert synthicu.LABEL == manifest["label"] == "Synthetic data. Clinically unreviewed."
    assert manifest["dry_run"] is True and manifest["publication_allowed"] is False
    assert len(manifest["source"]["commit"]) == 40
    assert len(manifest["allowlist_sha256"]) == 64
    for rel, record in manifest["files"].items():
        data = (root / rel).read_bytes()
        assert len(data) == record["bytes"]
        assert hashlib.sha256(data).hexdigest() == record["sha256"]
    cohort = json.loads((root / "data/dev/manifest.json").read_text())
    assert cohort["label"] == synthicu.LABEL
    assert cohort["seed"] == 20261007


def test_no_row_map_or_evidence_field_reaches_an_agent(tmp_path, monkeypatch):
    """The runner's harness-only row map never reaches an agent-facing response: the brief, a tool step, the agent's
    tool list or its episode state. Invented credentials only."""
    import asyncio

    import pytest

    # A real export always has the runner; an invented test package may not.
    pytest.importorskip("synthicu.runner.environment")
    from synthicu.record.store import Cohort
    from synthicu.runner.config import RunConfig
    from synthicu.runner.environment import connect
    from synthicu.runner.safety import Redactor
    from synthicu.tasks.generate import generate_tasks, load_items

    cohort = Path(__file__).resolve().parents[1] / "data/dev"
    stay = Cohort.load(cohort).stay_ids()[0]
    tasks = tmp_path / "tasks.jsonl"
    generate_tasks(cohort, tasks, 20261007, workers=1, stay_ids=[stay])
    task = load_items(tasks)[0]
    monkeypatch.setenv("SYNTHICU_SCORER_TOKEN", "public-smoke-invented-scorer")
    monkeypatch.setenv("PUBLIC_SMOKE_ROW_KEY", "public-smoke-invented-row-key")
    config = RunConfig(cohort=str(cohort), tasks=str(tasks), out=str(tmp_path / "run"),
                       id_key_env="PUBLIC_SMOKE_ROW_KEY", workers=1)
    hidden = ("row_map", "specimen_map", "internal_row_id", "internal_specimen_id", "raw_paths", "agent_paths",
              "evidence_version", "mapping_status", "unmapped_row_ids")

    async def check():
        async with connect(config, Redactor()) as (client, _):
            episode = await client.reset(task.task_id, 40)
            step = await client.step(episode, "get_labs", {})
            private = client.private_evidence(episode, step["observation"], step["observation_text"])
            assert "row_map" in private  # the harness keeps it
            surfaces = [episode, step]
            for path in ("/agent/tools", "/env/state/" + episode["episode_id"]):
                response = await client._client.get(path, headers={"X-Episode-Token": episode["agent_token"]})
                surfaces.append(response.json())
            text = json.dumps(surfaces)
            assert not [name for name in hidden if name in text]

    asyncio.run(check())
