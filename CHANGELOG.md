# Changelog

Synthetic data. Clinician-designed.

## 0.1.1

**Do not compare a score from 0.1.0 with one from 0.1.1.** [Upgrade](docs/INSTALL.md#coming-from-010) and run your models again.

In 0.1.0 a chart could show something before it happened. In stay S00290, the chart at 17:00 already held an entry from a discharge decision made at 17:49. Now it appears at 17:49.

| Questions | `data/dev` | `data/v0` |
|---|---:|---:|
| Changed | 18 | 242 |
| Of these, with a new answer key | 3 | 99 |
| Added | 0 | 2 |

[MOVED-0.1.1.csv](MOVED-0.1.1.csv) lists them. Each `old_` column has a `new_` column beside it. Rows with the family `note` are chart notes. The list leaves out 3,141 questions that only explain their rule more fully.

Rows changed in every chart, so do not mix old and new files.

Also new:

- Notes agree with the chart on line sites, noradrenaline rates and current antibiotics.
- `synthicu run-agent` prints what doing nothing scores.
- The Inspect kit allows 39 chart calls for each question, not 12, and needs `-T agent=model` for a model.
- A time answer such as `03:17 and 10:00` or `05:00 UTC+05:00` no longer scores.
- `Cohort.load` stops if a table is missing.
- `GET /score/instances` lists every question, not the first 500.
- `synthicu viewer` opens any stay in seconds. `--with-answers` adds our answers for every hour.
- `Environment.patient_id` also takes the time, `build_viewer` has one argument less and `synthicu.rng` is gone.
- The label in FHIR files has the code `synthetic-clinician-designed`.
- The long documents of 0.1.0 stay at [its tag](https://github.com/synthicu/synthicu/tree/v0.1.0).
