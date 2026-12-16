# SynthICU overview

Synthetic data. Clinically unreviewed.

## What the suite is for

SynthICU is a rule-based collection of fictional adult general intensive-care stays, with tools for reading a chart as it stood at a chosen time. It is intended for developing, training and evaluating language-model agents that read records. It lets researchers ask whether an agent can find relevant information, respect when it became available, calculate a specified answer and recognise a question whose rules do not determine one certain answer.

The records contain no real patient data. The shipped cohorts were generated offline from rules and a seed. The generator itself is not part of the public release. A language model may later read those records through the evaluation runner. Generation and evaluation are separate steps.

## How the charts are made

The generator constructs records rather than reconstructing individual patients. The chart vocabulary covers observations, laboratory results, medications, fluid records, procedures, notes and other recorded information. A companion dictionary supplies display names, units and groupings for coded fields. It describes the vocabulary, not which entries occur in a particular stay. Interfaces should use the dictionary supplied with the same visible tables.

Time matters in two ways. Event time says when something happened; available time says when the record could be read. An agent working at time T should see only what was available then. A late entry or amended result must not become visible merely because it describes an earlier event. This distinction supports evaluation of chart reading without giving the agent future information.

The generator also introduces known kinds of chart disorder, including missing values, artefacts, late entries, amended results and conflicting weights. These changes are logged separately from the visible record. The purpose is to make reading more demanding while retaining an account of how the synthetic record was constructed. Their presence does not establish that their frequency, combinations or consequences match a real ICU.

## Tasks and scoring

The documentation names nine single-time task families: first time, latest value, medication, pending, revision, score at time, trend, update and allergy. Together, these provide different ways to test reading and interpreting a time-limited record. Examples of code-computed targets include SOFA, SOFA-2 and KDIGO. They are specified calculations within the suite, not recommendations for patient management.

Scoring distinguishes questions with a certain answer under the implemented rules from boundary questions where those rules leave alternatives. For a boundary item, a listed acceptable answer with the boundary flagged receives full credit; the answer without the flag receives half credit. Flagging a boundary on an item with a certain answer halves its credit. This rewards recognising the limits of the task's rules as well as obtaining an answer.

The runner records reward, codified accuracy and boundary metrics, alongside execution coverage and resource use. These quantities describe performance under the suite's definitions. Technical failures and tasks never run are unscored rather than silently counted as successful answers. Model faults, such as refusal or exhausting a limit, count as scored outcomes. An incomplete run must not be presented as a completed evaluation.

The broader suite also documents rolling evaluation across scheduled checkpoints. The public release includes the rolling code; `PUBLIC_TREE_MANIFEST.json` lists the tree. For round one of the leaderboard, as registered, the report publishes scores, model names, one checked example per model, each model's error-type table and the pairwise common-observed comparisons, labelled descriptive. The [leaderboard method](LEADERBOARD_method.md) states what is released later, subject to provider permissions and separate disclosure and source restrictions. Decoys and their matched controls remain aggregate-only. If this page and the registered analysis plan (DOI 10.17605/OSF.IO/B4CPH) differ, the plan governs. A description of tasks or scoring does not publish the hidden answers.

## Current release boundary

This release makes the test harness and practice data open: the test harness code (runner, tools, tasks, answer engine, record view, export, chart, viewer and scorer) uses Apache-2.0, and practice data and documents use CC BY 4.0. The generator is not yet published and is not part of this release; its licence will be decided by 31 January 2027. The public harness uses the practice-data scorer. This overview describes the public subset, not a release of the complete development source.
Declaration checkers establish structural consistency, not execution or validity.

## What v1 offers different readers

**Clinicians.** v1 offers fictional adult ICU charts for examining whether an agent finds relevant information, uses only records available at the chosen time and recognises when the task's rules allow more than one answer. Synthetic data. Clinically unreviewed. It provides no treatment advice, clinical validation or evidence that its charts represent real patients or care.

**AI developers.** v1 offers rule-based, seeded records and defined chart-reading tasks for developing, training and evaluating agents. Documented scores distinguish answers and boundary recognition, with execution coverage reported separately. Performance applies to the suite's rules, not clinical competence or real-world effectiveness, and release-result reproduction has not been checked.

**Regulators and evaluators.** v1 describes at a high level how its records were generated, and documents its task and scoring rules, so that readers can examine what a synthetic evaluation measures and where its limits lie. The generator and its configuration are not public. v1 does not provide regulatory certification or evidence of safety, effectiveness or real-world representativeness.

## Reading and running safely

Agents receive the public task brief and permitted chart observations through tools. The trusted evaluation harness keeps scoring information and private evidence separate. Complete run directories, transcripts, hidden answer material and source-row mappings are not public chart inputs. A file named “results” does not make the surrounding run directory safe to share.

The documented mock runner submits a fixed answer after a simple read. It checks that the route works; its score is neither a model result nor a clinical baseline. Using a paid provider is a separate operation requiring authorisation and a spending limit.

Installation instructions distinguish an exact dependency snapshot from a flexible installation within version bounds. Matching dependency versions alone does not prove that source, data or published results match. The source documentation used for this overview does not show that release results have been reproduced.

## What users must not infer

The suite is clinically unreviewed. It is not a physiology model, a source of correct treatment decisions or a basis for causal or treatment-effect claims. Success on its questions does not establish safety, competence or effectiveness in patient care. Synthetic records do not demonstrate representativeness of real hospitals, populations or workflows.

The public distribution is limited to the minimum runnable code, formal documentation and two practice cohorts, `data/dev` (30 stays) and `data/v0` (300 stays). `data/v0` is one of the three cohorts the generator's clinical targets were tuned on.
