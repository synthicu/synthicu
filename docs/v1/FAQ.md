# Public v1 FAQ

Synthetic data. Clinically unreviewed.

This page does not grant release or clinical approval.

## 1. What is SynthICU?

A rule-based suite for researching how language-model agents read adult general
ICU charts. It ships fictional stays, serves the record at a chosen time and
computes reference answers under documented rules.

## 2. Does it contain real patient data?

The generated records are fictional, not copied real patient records. No real
patient dataset is needed for the local example. Separate calibration inputs or
human-study material are outside this synthetic dataset.

## 3. Does a language model write the records?

No. Rules and random seeds generate the data; notes use deterministic
templates. Language models can be evaluated on the resulting charts.

## 4. What is it for?

Research on chart retrieval, calculations, changes over time, late information,
corrections and uncertainty under stated rules. Record the exact software, data
and task versions when comparing results.

## 5. Can it guide patient care?

No. Do not use it for clinical advice, treatment selection or safety certification.
It is not a validated physiological model and cannot establish treatment effects.

## 6. Which patients does it represent?

Its documented starting scenarios are septic shock, acute respiratory distress
syndrome, diabetic ketoacidosis, isolated acute kidney injury and elective surgery.
This bounded adult ICU scope is not a representative sample of every hospital or
specialty. Specialist exclusions remain in [Contributing](../../CONTRIBUTING.md).

## 7. How is a stay made?

Rules create a fictional course, measurements, care entries and charting. They
also introduce documented imperfections such as missing observations, delays and
amendments. The course is generated in advance; an agent does not change it by
choosing a treatment.

## 8. Why are there two times?

Event time says when something happened. Availability time says when its entry
could first be seen. A result sampled earlier but reported later must not appear
in an earlier chart view.

## 9. What does “as of” mean?

An as-of view shows information available by a chosen time. It handles visible
corrections and withholds future information. A raw full-history table is not
equivalent to that view.

## 10. How is realism checked?

Automated consistency rules check the generated record. Surveys compare generated
patterns with stated targets; clinician decisions guide those targets and resolve
modelling choices. These checks are different from a completed blinded clinician
study. Dated reports apply only to the versions they name.

## 11. What do the tasks test?

The current source has nine task families: first time, latest value, medication,
pending, revision, score at time, trend, update and allergy. These are not
treatment-decision tasks.

## 12. What are gold answers and boundary flags?

Gold is the answer computed by the suite's operational rules. A boundary flag
marks an item for which those rules allow alternatives or encounter a stated
limit. Agreement with gold is not independent clinical judgement.

## 13. What does a high score show?

Success on the specified tasks with the stated interface and evaluation settings.
It does not prove clinical competence, realism, fairness or usefulness in patient
care. Simple baselines and task-level results help interpret aggregate scores.

## 14. How do I install and try it?

Start with the [first-run guide](../QUICKSTART.md) and [installation guide](../INSTALL.md).
They use the source supplied with the release and distinguish exact and flexible
environments. The small local example opens a fictional chart from a shipped
practice cohort; the release cannot make new cohorts.

## 15. Do I need an API key or a paid model?

No model-provider account is needed to view the local example.
External model evaluation is separate and needs its own provider, credential,
cost and data-handling decisions. The local service has its own credential rules.

## 16. What must stay away from an evaluated agent?

Hidden generator state, full future history, answer-bearing task files, scorer
credentials and private evaluator outputs. Give the agent only the authorised
task projection and time-filtered chart interface. A folder called “visible” is
not by itself a safe agent mount.

## 17. Can I reproduce a published result?

Not from this FAQ alone. The [public reproducibility guide](PUBLIC_REPRODUCIBILITY.md)
sets out source and environment checks, public-file hashes, tests, baseline scoring
and comparison with released results. Match every version and evaluation scope.
Re-scoring published
agent answers needs separately cleared saved responses and a tested replay
command. The exact dependency snapshot alone proves neither data nor result agreement.

## 18. How do I cite it, and what is the licence?

See CITATION.cff for the version citation; cite a DOI only if one is published for the matching release. This release makes the test harness and practice data open: the test harness code (runner, tools, tasks, answer engine, record view, export, chart, viewer and scorer) uses Apache-2.0, and practice data and documents use CC BY 4.0. The generator is not yet published and is not part of this release; its licence will be decided by 31 January 2027. The public harness uses the practice-data scorer.
Licence files and per-asset coverage are in `LICENSE`, `LICENSE-DATA` and `NOTICE`.
This FAQ grants no rights and does not clear third-party rights. Use the terms
supplied with each asset and keep the exact version or commit in any research record.

## 19. How do I report a problem?

If you have access, use the repository issue tracker for a reproducible software
or documentation issue. Include the source version, environment, steps and
redacted expected/actual output. Do not post patient data, secrets or restricted
evaluation material. For a sensitive fault, follow
[Reporting faults privately](../../SECURITY.md). Maintainer contact:
The repository issue tracker for non-sensitive project issues; see SECURITY.md for sensitive faults.

## 20. What are the main limits?

Scripted trajectories, a limited scenario mix, templated language and possible
shortcuts limit generality. Clinical review, final-candidate validation and a
completed human realism study are not established by these docs. Generated charts
include severe illness and death. See the
[known limitations](KNOWN_LIMITATIONS.md). Historical counts are not
current release results.

## 21. Should I raise the boundary flag whenever I feel unsure?

No. The flag refers to a stated boundary or alternative in the task's codified
reference rule, not general confidence. A missing measurement, a wrong answer and
a rule boundary are different things. The documented scoring treats answer matching
and the flag separately; adding a flag to every answer can reduce credit. Consult
the released task and scoring contract, rather than treating the flag as clinical
advice or an escape from answering.

## 22. How should I read an incomplete run?

Keep scheduled work visible, including model failures, technical failures and
unfinished work. Model failures and unscored technical failures are not interchangeable.
The reporting rule marks a reading run incomplete and unranked when unresolved work
is more than 2% in the part-1 headline, in any part-1 family, or in its rolling
checkpoints, for that model and tier. In round one, one unresolved item in a part-1
family with fewer than 50 scheduled items does not unrank. Show the denominators and missing-work
bounds alongside any supported estimates; do not quietly remove failed cases.
Rolling checkpoints and episodes use separate counts and an accepted reporting
contract. A stopped arm's unfinished items stay unresolved, and the 2% rule can
make it unranked.

## 23. What does “unavailable” in a report mean?

The required value cannot be supported by the permitted evidence or accepted
method. The report should say why: for example an absent family, missing usage,
an unresolved input mapping or a method not yet accepted. Unavailable is not zero,
not a failed score and not proof the event never happened. A partial subtotal must
remain labelled partial with its coverage, rather than masquerading as the total.
A structurally valid report can still contain unavailable values and does not
prove the underlying run, billing or acceptance.

## 24. What should I include when reporting a result or chart problem?

Use the reporting route supplied with the exact release. For a reproducibility
problem, follow the [reproducibility guide](PUBLIC_REPRODUCIBILITY.md):
give the source/version, environment, permitted public-input identity, minimal
steps and redacted expected versus actual behaviour. State whether the problem
concerns bytes, chart visibility, software checks, scoring or documentation, and
include the time cut when relevant. Report a suspected clinical inconsistency as
a finding to investigate, not a validated treatment recommendation.

Use a small invented example where possible. Do not post real patient or participant
data, keys, hidden answers, private traces or restricted evaluation material. A
public issue is not a private security channel. For sensitive details, follow
[Reporting faults privately](../../SECURITY.md); do not invent an address or
publish the material to get attention.

## Documentation sources

[public README](PUBLIC_README_v1.md);
[datasheet](DATASHEET.md);
[clinical glossary](GLOSSARY.md);
[server guidance](../SERVER.md).



