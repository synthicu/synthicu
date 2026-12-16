# SynthICU

Synthetic data. Clinically unreviewed.

A rule-based suite for researching how language-model agents read adult general
intensive care charts. It ships fictional ICU stays, serves the record as it was
available at a chosen time and computes answers under documented rules.
SynthICU is rule-based: its ICU stays are fictional, and they are not made from
patient records.

This is release v1 of SynthICU; the Python package inside it is version 0.1.0.
The public tree ships two practice cohorts under `data/`: the 30-stay development
cohort `data/dev` and the 300-stay cohort `data/v0`. The release cannot make new
cohorts: the generator is not part of it. `data/v0` is one of the three cohorts
the generator's clinical targets were tuned on. These are practice cohorts: leaderboard round one runs on other stays, sealed until 1 March 2027.

Do not use it for patient care, clinical advice, treatment selection, causal
inference, treatment-effect estimation or clinical safety certification. It is
not a physiology model or a source of treatment-decision ground truth.

## What is public and what is not

This release includes the test harness, the practice-data scorer, the practice data and the Inspect kit. The red-team round's question builder and scorer stay private because they read the answer keys.

## Start here

- [Public README](https://github.com/synthicu/synthicu/blob/main/docs/v1/PUBLIC_README_v1.md): what the suite provides, its
  limits, your first hour, data custody, licence and citation.
- [First local chart](https://github.com/synthicu/synthicu/blob/main/docs/QUICKSTART.md): open one stay of a shipped cohort.
- [Reproducibility guide](https://github.com/synthicu/synthicu/blob/main/docs/v1/PUBLIC_REPRODUCIBILITY.md): check your
  download by hash and run the shipped checks.
- [Known limitations](https://github.com/synthicu/synthicu/blob/main/docs/v1/KNOWN_LIMITATIONS.md).
- Licences: [LICENSE](https://github.com/synthicu/synthicu/blob/main/LICENSE), [LICENSE-DATA](https://github.com/synthicu/synthicu/blob/main/LICENSE-DATA) and [NOTICE](https://github.com/synthicu/synthicu/blob/main/NOTICE).
- [Reporting faults privately](https://github.com/synthicu/synthicu/blob/main/SECURITY.md).

`PUBLIC_TREE_MANIFEST.json` lists payload hashes. `SHA256SUMS` lists
those hashes plus the manifest and archive hashes, but not its own.

Repository: <https://github.com/synthicu/synthicu>.

See CITATION.cff for the version citation; cite a DOI only if one is published for the matching release.
