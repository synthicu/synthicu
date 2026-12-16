# Contributing to SynthICU

The binding rules below state the contribution scope. The public-contributor guidance follows them. When it takes effect: when this repository is published.

Synthetic data. Clinically unreviewed.

## Binding rules

1. General adult ICU only. No liver failure, liver transplant, hepatobiliary surgery, variceal bleeding, hepatic encephalopathy or hepatorenal syndrome scenarios, and no task about them. Also out of scope in v0: paediatrics, obstetrics, burns, neurosurgery and cardiac surgery.
2. No language model anywhere in data generation. Notes come from deterministic templates.
3. No management-decision tasks.
4. Nothing from any external benchmark's cases, answer keys or scoring files enters this repository.
5. Oracle separation: latent state, parameters, outcomes, chart-imperfection logs, task gold and rows not yet visible at T never reach the view, tools, server or as-of exports. Tests in the private development tree enforce this; the public export does not include them.
6. No computed answers in the chart: notes, conditions and tool outputs never state a SOFA, KDIGO stage, NEWS2, Sepsis-3 status or ARDS severity.
7. Determinism: The generator is not yet published, so public readers verify the shipped cohort bytes against the release hashes and do not rebuild them.

Some maintainer tests are not shipped in this export.

## Public contributor guidance

### Scope and safe examples

Keep contributions within the binding scope above. Synthetic outputs are clinically unreviewed; do not describe them as clinically validated. Examples and demonstrations must be synthetic and development-only, not patient-care advice or evidence of clinical safety.

Do not contribute real patient information, credentials, secrets, external benchmark material or held-out evaluation data. This includes issues, pull requests, fixtures, screenshots, logs and attachments. Use only minimal synthetic examples that you are permitted to share. The required synthetic-data warning applies to examples as well as other outputs.

### Focused changes and checks

Keep each contribution focused on one problem. Explain the intended change, why it is needed, relevant limitations and any effect on the binding rules. Include appropriate tests for changed behaviour and update affected documentation. For documentation-only changes, check wording, references and consistency with existing policy.

Lint rules are not loosened in contributions.

These checks are available in the public export. Install the matching release using [Install](docs/INSTALL.md), including its documented test dependencies when running the smoke check. From the exported checkout root:

```sh
python -m pip check
synthicu selfcheck --lock requirements-lock.txt
python -m pytest -q -rs tests/test_public_release.py
```

Use self-check's documented exit meanings: a different environment is not by itself a data mismatch. Run the smoke check only with the matching exported manifest and packaged development fixture. The shipped test also checks two fixed values in `PUBLIC_TREE_MANIFEST.json`, `dry_run` true and `publication_allowed` false. Every manifest of this release's format carries them, the published tree's included; they do not say whether a tree was published. If the required test or fixture is absent, or the release has a different manifest contract, report the check as unavailable and use the release's stated check instead. Do not alter acceptance flags or fetch private inputs to make it pass.

For an optional local chart example, follow [First local chart](docs/QUICKSTART.md); write its output under `data/quickstart/`, never over the packaged fixture. The public release cannot generate or lint a cohort. Some maintainer tests are not shipped in this export.

Run only checks authorised for your task. Report the exact release, environment, command, exit status, failures, skips and unrun checks. A smoke pass is not a full-suite pass, reproduction of published results or clinical validation. These instructions do not dispatch CI.

### Attribution and licensing

Identify sources used for code, text or design ideas and preserve applicable attribution and notices. Check that material may be contributed; a citation alone does not grant permission, and attribution does not override the data restrictions above.

This release makes the test harness and practice data open: the test harness code (runner, tools, tasks, answer engine, record view, export, chart, viewer and scorer) uses Apache-2.0, and practice data and documents use CC BY 4.0. The generator is not yet published and is not part of this release; its licence will be decided by 31 January 2027. The public harness uses the practice-data scorer. Licence files and per-asset scope are in `LICENSE`, `LICENSE-DATA` and `NOTICE`. Contribution terms: Contributors must preserve applicable attribution and notices and confirm they may submit the material. Recording that scope grants no new rights.

### Pull requests and review

Open a draft pull request with the problem, proposed solution, checks and limitations. Link related non-sensitive discussion and identify any ownership or policy decision needed. Keep review focused on the proposed change; such a pull request is not an acceptance claim or release approval.

Do not infer CI coverage from the local commands above. This guide grants no permission to change CI or dispatch jobs.

This guide does not grant authority to change workflows, start or rerun CI, merge changes or make a release. Those actions require separate authorisation from the repository owner.

### Reporting problems

For a non-sensitive bug, describe the expected and observed behaviour using a minimal synthetic example that respects the rules above.

Do not put sensitive fault details, exposed data, credentials or restricted reproductions in a public issue or PR. The route, once enabled and verified, is GitHub private vulnerability reporting, as described in the [security guidance](SECURITY.md). Withhold sensitive details until the route is enabled and verified; any public request about the route must contain no sensitive details.


