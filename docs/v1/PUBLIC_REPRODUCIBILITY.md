# Reproduce the public v1 release

Synthetic data. Clinically unreviewed.

This guide describes the checks a reader needs for the public
release. Section 1 gives each value of the release record, or names the shipped
file or published record that holds it. No release artifact, command or result was checked against the
final release while writing it. A successful local example does not establish
reproduction of published results. The [datasheet](DATASHEET.md#6-distribution)
says how to verify the shipped files.

The release ships two practice cohorts, `data/dev` and `data/v0`, and cannot
make new ones. `data/v0` is one of the three cohorts the generator's clinical
targets were tuned on. The generator that made them is not part of the public release.
So the cohorts are checked by hash, not rebuilt.

Use only the assets explicitly released for public reproduction. Do not substitute
private evaluation seeds, held-out cohorts, restricted task gold, private runs or real patient
data. Do not expose evaluator material to an agent or publish a whole generated
directory.

## 1. Obtain a complete release record

The release must supply the following together. Stop at the relevant stage if
a required field is absent; do not fill it from an old validation report.

| Required field | Release value |
|---|---|
| Public source location and release tag | <https://github.com/synthicu/synthicu>; the tag is in the [release information](PUBLIC_README_v1.md#release-information) |
| Full source commit and source-archive SHA-256, if an archive is supplied | The public release tag identifies the published commit; `source.commit` in `PUBLIC_TREE_MANIFEST.json` identifies the export's input revision. The SHA-256 of each of the two archives is a row of `SHA256SUMS` (section 3). |
| Environment record and dependency-lock SHA-256 | `build_platform` in `PUBLIC_TREE_MANIFEST.json` names the platform and Python version the tree was built with. `requirements-lock.txt` in this release: SHA-256 `89858ee9ad1a79e0540aa5cefa14f06f2a35c5a59d8c4d6e2361a4b34d04bb91`. |
| Public cohort asset, archive digest and independent public manifest | `data/dev` and `data/v0` in the public tree. `SHA256SUMS` and `PUBLIC_TREE_MANIFEST.json` list their files' hashes, and each cohort's `manifest.json` holds the hashes of its visible files (section 3). |
| Public cohort names, stay counts, seed and per-cohort fingerprints | `data/dev` (30 stays) and `data/v0` (300 stays), seed 20261007; the fingerprint of each shipped cohort is in section 4 |
| Public-file allowlist, byte sizes and SHA-256 values | `PUBLIC_TREE_MANIFEST.json` gives byte sizes and SHA-256 hashes for payload files. `SHA256SUMS` covers every tree file except itself, plus the two package archives. |
| Task version, public evaluation subset, split policy and task-file hash | Each shipped cohort's `tasks.jsonl`, made by the release source. `tasks.jsonl` SHA-256: `a1355d953a0efc9efdbc7d6ce669524a3e46123595e254474c90a152bb703dae` in the shipped `data/dev` cohort and `242a56ab9e273a685f6f97f0761b4f629aa46631f279e1c5569c55c67b475f49` in the shipped `data/v0` cohort. Items are split by stay ([datasheet](DATASHEET.md#2-composition)). These are practice tasks: round one of the leaderboard runs on stays that stay sealed until Mon 1 Mar 2027 ([leaderboard method](LEADERBOARD_method.md#publication-at-launch-and-later)). |
| Practice-data scorer version, response schema and metric definitions | The practice-data scorer in the release source (`synthicu score`, package version 0.1.0). Section 6 describes the responses file and the report's measures. |
| Expected test and baseline reports at that source commit | A separately published exact-candidate record, if one is available ([datasheet](DATASHEET.md#6-distribution)) |
| Published result table, row definitions and comparison rules | The [leaderboard method](LEADERBOARD_method.md#publication-at-launch-and-later) states what round one publishes and when; the registered analysis plan (DOI 10.17605/OSF.IO/B4CPH) sets the comparison rules. |
| Separately cleared saved responses and replay entry point, if offered | Not supplied with this release: unavailable (section 6) |
| Per-asset terms, known limitations and corrections | `LICENSE`, `LICENSE-DATA` and `NOTICE`; [known limitations](KNOWN_LIMITATIONS.md); corrections as the [datasheet](DATASHEET.md#7-maintenance) states |

A source commit
is a Git identity, not the SHA-256 of a download. A checksum obtained from the
same untrusted archive as the data does not authenticate its origin: obtain the
expected SHA-256 of `PUBLIC_TREE_MANIFEST.json` from <https://synthicu.ai/>.

The public cohort and public evaluation subset must be named explicitly.
A public development seed is not a hidden-test seed. If only part of a published
evaluation is public, record that limit before comparing any scores.

## 2. Pin the source and environment

Use a clean checkout of the supplied public source. In a checkout, set the shell variable `TAG`
to the release tag named in the [release information](PUBLIC_README_v1.md#release-information), then run:

```sh
git switch --detach "$TAG"
git rev-parse HEAD
```

Expected: the full printed commit equals the commit the release tag identifies in the public repository. Do not continue with
a moving branch or silently switch to newer source to fix a mismatch. An access
failure is not proof that an asset has been publicly released.

Follow [Install the suite](../INSTALL.md) from that same release. Choose its
exact snapshot route for a byte-reproduction attempt. Record the interpreter,
operating system, architecture, lock hash and installed versions.

```sh
python -m pip check
synthicu selfcheck --lock requirements-lock.txt
```

Expected: dependency consistency and self-check exit 0 for the release's exact
environment. The current installation guide records CPython 3.12.14 on Linux
x86_64; this is authoring context, not the final v1 environment declaration.
Self-check exit 1 means a difference and exit 2 means an unreadable or unsupported
lock. A wheel installed with plain `pip install` resolves its own dependency
versions, so there the self-check exits 1 and lists the differences whenever
a resolved version differs from the lock; it exits 0 only if every version
happens to match. Its success checks version agreement, not source integrity, data hashes or
published scores. The exact install's hash checking covers dependency archives,
not the editable source tree.

The Python lock excludes chart extras, Node, browsers and pytest-xdist. Record
their release-specified versions separately when the chosen tests need them.
A flexible installation can be useful for development but cannot by itself
support a byte-identical release claim.

## 3. Check your download

Cohorts are checked by hash, not rebuilt. `SHA256SUMS`, at the root of the
public tree, lists the SHA-256 of every other file in the tree and of the two
package archives; it does not list itself. `SHA256SUMS` sits in the tree but the archives do not, so
plain `sha256sum -c SHA256SUMS` fails on the two archive rows. From the tree
root, check the tree with those two rows removed:

```sh
grep -v -E '  [^/]+\.(whl|tar\.gz)$' SHA256SUMS | sha256sum -c -
```

Expected: every line ends `OK` and the command exits 0. On a Mac, use
`shasum -a 256 -c -` in place of `sha256sum -c -`.

To check the two archives, run this in the folder that holds them and a copy of
`SHA256SUMS`, and confirm that both archive names are reported `OK`:

```sh
sha256sum -c --ignore-missing SHA256SUMS
```

Use `--ignore-missing` only there: inside the tree it would also pass a missing file. The `files` map in `PUBLIC_TREE_MANIFEST.json` covers the payload only. The separate `built_artifacts` map holds the two package archives' SHA-256 hashes. Each cohort's `manifest.json` holds the hashes of that cohort's visible files.

A checksum file from the same download as the data does not prove where the
data came from. Compare it with the record the release publishes through its
stated trusted route. For `PUBLIC_TREE_MANIFEST.json`, get its SHA-256 from
<https://synthicu.ai/>. If a hash differs, record the path and both digests. Do
not replace the expected hash with your local one.

## 4. Check each public cohort

Each public cohort also has one fingerprint: the SHA-256 of the sorted hash
lines of its visible files and its two task files. From the root of the
exported tree, this prints it for `data/dev` as the first field. It moves into
the cohort folder inside a subshell, so your shell stays at the root:

```sh
(cd data/dev && sha256sum tasks.jsonl tasks.summary.json visible/* | LC_ALL=C sort -k 2 | sha256sum)
```

For `data/v0`, put `data/v0` in place of `data/dev`.

On a Mac, use `shasum -a 256` for both `sha256sum` commands. Compare the
result with the fingerprint of the shipped cohort:

| Cohort | Stays | Fingerprint |
|---|---|---|
| `data/dev` | 30 | `540b85be8ed17d3543d04eb866d9b070996559223ac0c40d7eb11d982994feb7` |
| `data/v0` | 300 | `8cca45b03d9458be319d135c750d2962c96a8520dc26060e3a28758a54818028` |

You can also remake a task file from a shipped cohort and compare it with the
shipped one. Run this from the root of the exported tree, and write the new
file outside the cohort folder:

```sh
synthicu tasks --cohort data/dev --out data/quickstart/tasks-check.jsonl
sha256sum data/quickstart/tasks-check.jsonl data/dev/tasks.jsonl
```

Expected: the two digests are equal. If the new file is empty, check the cohort path: a wrong path writes an empty file without an error. A difference is worth reporting with the
platform and dependency versions. Never write over the shipped `tasks.jsonl`.

These checks show that your files match the published files. They do not show
how the cohorts were made, and they are not a clinical check.

## 5. Run the shipped public checks

The public export supplies `tests/test_public_release.py`. Install the matching release using [Install](../INSTALL.md), including its documented test dependencies when running the smoke check. Keep the source and environment checks in section 2 separate from this test.

From the exported checkout root, with its matching manifest and packaged development fixture present:

```sh
python -m pytest -q -rs tests/test_public_release.py
```

The smoke check checks package labels and exercises an agent-output boundary with invented credentials. It checks byte sizes and SHA-256 hashes only for payload files listed in the manifest's `files` map, not for the manifest itself, `SHA256SUMS` or the archives. It also checks two fixed values in `PUBLIC_TREE_MANIFEST.json`, `dry_run` true and `publication_allowed` false. Every manifest of this release's format carries them, the published tree's included; they do not say whether a tree was published. Run from the tree root, it imports the package from the tree's `src/` folder, not from an installed wheel, so it does not test the wheel. Do not change flags, substitute a private fixture or rewrite expected values to obtain a pass. If the test or required fixture is not shipped, or its contract does not match the package, mark the check unavailable and report the mismatch.

Keep the packaged fixture and the shipped cohorts unchanged. To open one stay of a shipped cohort, use [First local chart](../QUICKSTART.md) and write its output under `data/quickstart/`.

This smoke check does not reproduce the full Python suite or chart unit and browser tests, which are not shipped.

Record source and package identity, command, environment, exit status, pass/skip/failure counts and skip reasons. A skipped check has not passed. An unrun check is unrun. Compare only with expectations for that exact public test and package; do not use counts from other suites. A smoke pass is neither full-suite acceptance, reproduction of published scores nor clinical validation. No hosted CI or workflow run is authorised here.

## 6. Exercise the practice-data scorer with local baselines

Run the baseline agents on a shipped cohort and its shipped task file:

```sh
synthicu baselines --cohort data/dev --tasks data/dev/tasks.jsonl
```

Check the task file's hash (section 3) before comparing baseline results. If
the release names a different public evaluation subset, use that subset. Do not
infer that every item in a shipped task file is in the published evaluation
subset.

Expected: the declared task inventory and the baseline score tables for the
same task version and split. Record task counts and family coverage, not only a
mean score. The documented baseline report separates all-item, test-split and
stay-grouped cross-fit results; compare each with its matching row, never with a
different split's headline.

The engine baseline checks internal agreement between answers and scoring.
Perfect agreement is not an independent clinical validation. A future-peeking
baseline is a labelled diagnostic, not an eligible chart-reading result.
Keep task gold and evaluator output away from the agent even when the underlying
cohort is public.

`synthicu score` scores a file of answers against a task file and prints a
report. It does not run a model. Put your existing responses file at
`data/quickstart/responses.jsonl` or replace that path in the command. The
preceding steps do not create the file:

```sh
synthicu score --tasks data/dev/tasks.jsonl --responses data/quickstart/responses.jsonl
```

The responses file is JSON Lines: one JSON object per line, with `task_id`,
`answer` and `boundary_flag`. A `note` key is allowed and is not scored. The
practice-data scorer reads the file like this:

- It scores every item in the task file. An item with no response scores zero,
  and the report's first line counts those items.
- If a task id appears on more than one line, the last line counts.
- A non-blank line that is not a JSON object is skipped, and the report counts it.
- Only the JSON boolean `true` raises the boundary flag. `false`, `null` or a
  missing flag is not raised. Any other value, such as `"true"` or `1`, also
  counts as not raised, and the report counts those responses.
- It ignores any other key. A flag sent as `flag`, not `boundary_flag`, is not
  read.
- It ignores a response whose task id is not in the task file, and it does not
  warn you. So pass only task ids from the shipped task file. A misspelt id
  shows up only as an item with no response.
- It matches a response to an item by task id alone. Task ids repeat across
  `data/dev` and `data/v0` with different questions, so use the task file of
  the cohort your answers came from. The wrong file gives a wrong score without
  a warning.

A codified item pays its match with the answer, halved if the flag is raised.
A boundary item pays half for an answer that matches the default or a listed
alternative, and half for the flag on a matching answer. The report gives the
results overall and by family, split and tag: codified accuracy, unnecessary
flags, boundary flag rate, boundary match and mean reward.

Re-scoring published agent answers also needs a cleared public response file,
which this release does not supply. Until one is supplied, mark that step
**unavailable**, not reproduced. Do not fetch private transcripts as a
substitute.

## 7. Compare with the published results

Record each comparison in your own reproduction record. The table below is the
reader's template for that record: put what you saw in place of each
`<OBSERVED>` and choose one verdict on each row.

| Check | Published expectation | Local observation | Verdict |
|---|---|---|---|
| Source and environment | the commit the release tag identifies; `build_platform` and the lock SHA-256 (section 1) | `<OBSERVED>` | match / mismatch / unavailable |
| Public cohort files | `SHA256SUMS` (section 3) and the cohort fingerprints (section 4) | `<OBSERVED>` | match / mismatch / unavailable |
| Public task inventory and split | the `tasks.jsonl` SHA-256 values (section 1) and each cohort's `tasks.summary.json` | `<OBSERVED>` | match / mismatch / unavailable |
| Shipped public smoke check | `tests/test_public_release.py` passes (section 5) | `<OBSERVED>` | match / mismatch / unavailable / unrun |
| Baseline rows | the baseline results in a separately published exact-candidate record, if one is available (section 1) | `<OBSERVED>` | match / mismatch / unavailable |
| Saved-response re-scoring, if released | not supplied with this release (section 6) | `<OBSERVED>` | match / mismatch / unavailable |

For score rows, match the source, cohort and task hashes, practice-data scorer, family, split,
track, denominator and aggregation rule. Use the published metric units and
rounding. Compare unrounded values where released. Apply only the tolerance
specified in the release comparison rules, not a threshold chosen after seeing
a discrepancy.

Report reward, codified accuracy, boundary match/flag measures and coverage
separately. Keep rolling outcomes separate from single-time reading outcomes
unless the released method explicitly combines them. Preserve the published
treatment of incomplete runs and technical faults.

The [runner documentation](../RUNNER.md#traces-summaries-and-resume) distinguishes
public execution metadata from private score output. A `scored` flag in root
`results.json` is not a score; that file excludes score-derived aggregates.
Full score files, complete or partial transcripts and the printed score table
remain evaluator-private. A release needs separately cleared public tables for
comparison, not an upload of the entire run directory.

Missing results are not zero. Report selected, scored, unscored and unfinished
counts beside any mean; an entirely unscored set has no mean reward.
Do not silently remove technical failures to improve a headline.

A new model-provider run is a different exercise from re-scoring saved responses.
It needs its own permissions, credentials and budget. Matching a seed does not
guarantee identical provider answers or randomly keyed row identifiers.
Do not claim to reproduce a private test result from a public development cohort.
No paid call is needed for the local checks, tests, baseline and scoring steps above.

## 8. Record citation and reuse terms

Use the final release's approved citation and archive identifier for the exact
source/data version reproduced. See CITATION.cff for the version citation; cite a DOI only if one is published for the matching release. Until final metadata
is supplied, retain the exact source commit, permitted cohort/task identities and
access date in the research record; mark final citation completion unavailable.
Do not substitute an unrelated paper or invent an identifier. Record the terms
for each reused asset separately: the settled project licence choice does not
establish third-party rights or publication clearance.

## 9. Report a discrepancy without exposing restricted material

Provide the release identifier, source commit, platform, exact non-secret
command, expected and observed public digest or aggregate, exit status and
the first stage that differed. Use the routes in [Reporting faults privately](../../SECURITY.md)
and [Contributing](../../CONTRIBUTING.md#reporting-problems).
State which later checks were not attempted.

Do not include keys, tokens, private paths, task gold, private traces, held
evaluation material, real patient information or other people's details.
Keep the original outputs; do not delete or overwrite them to make a rerun
look clean. A correction must identify which published version it changes.

Documentation sources: [Install](../INSTALL.md),
[runner outputs](../RUNNER.md#traces-summaries-and-resume) and
[public README](PUBLIC_README_v1.md).
Historical figures are not the expected v1 outputs. Do not infer clinical or
release approval from a passing software check.

Synthetic data. Clinically unreviewed.
