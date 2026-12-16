# SynthICU leaderboard method

Synthetic data. Clinically unreviewed.

This leaderboard measures how an agent reads a synthetic intensive-care chart through the suite's tools. It reports chart-reading performance, not clinical advice, clinical safety or suitability for patient care. Each row describes a named model service, its settings and the shared interaction loop. It does not claim to show that model's best possible agent.

If this page and the registered analysis plan (DOI 10.17605/OSF.IO/B4CPH) differ, the plan governs.

Round one runs on a private cohort that the suite's generator made from a private seed; the shipped practice cohorts are not part of it. As registered: “Inference is conditional on the one private cohort and the N1 stays run, in the frozen order. There is no claim about other seeds, the stays not run, patients or clinical safety.” Round one does not measure the gap between scores on the practice cohorts and on the private cohort.

## The headline and its question mix

The headline is question-weighted, on a 0 to 100 scale. It is not an equal-weight average of question-type scores. A repeated question contributes once, using its mean reward across runs.

The five easier types are first-time reading, latest values, medication, pending results and trends. For round one, as registered: "The easy families together keep at least 15% of the counted part-1 questions at selection." This is a shared floor, not 15% for each type. For round one, as registered: every `score_at_time`, `update` and `revision` question is kept. The source also includes the allergy family. For round one, as registered: `allergy` is an easy family for selection, so the 15% floor holds as a selection rule. The primary headline leaves `allergy` out, and `allergy` has its own family row. The headline including `allergy` is shown as a sensitivity result. The rank and the 2% headline gate read the primary headline. An unresolved `allergy` item can still unrank a model through the family gate.

The board also shows every question type and track separately, with reference baselines. The headline remains question-weighted.

On the shipped `data/v0` practice cohort, where list answers earn set F1 credit, the `prompt_best` do-nothing agent, which never opens a chart, scores 32.3% in the 5-fold table of `synthicu baselines`, where each stay is answered from fits on other stays; this is not the board's headline.

## What stays separate

Updating across successive chart views and premature closure are reported separately. Red-team results, when a round serves them, have a separate table; round one served none. None of these enters the headline. A row whose rolling checkpoints fail the 2% gate is unranked. Decoy results and their matched controls remain aggregate-only under the current publication decision.

The report gives resource use and failures: tool calls, tokens, cost and time, plus limits, refusals, malformed answers and service errors. For round one, as registered: a refusal or model-caused missing answer, a second malformed answer and an answer cut off by a limit the evaluator set (the output cap, or a time-out outside a provider request) each score 0, a model fault; the frozen runner records a time-out during the wait between retries as unresolved; this is a declared deviation in the round's log. At a rolling model fault at checkpoint k: "The skipped answers score 0 and each scheduled review −1, at k and at every later checkpoint lost through the fault. Not unresolved." An unresolved provider failure is unscored and reported separately, not silently treated as a wrong answer. For round one, as registered: an item that ends unfinished because of a spend limit, a provider rate limit or any other fault stays unresolved.

## How the results are presented

The main table will show the evaluated service and version, the frozen evaluation version and date, the headline with its marginal 95% interval, scored and scheduled question and stay counts, completeness, and a range of possible ranks for ranked rows. Unranked rows will show “not ranked” instead of a rank range. Denominator, as registered for round one: "The headline divides the total reward over the scored part-1 ordinary questions by their number. When any are unresolved it is labelled available-case and shown beside its scheduled-denominator bounds, with unresolved items set to 0 and to 1. When none are unresolved the two are equal." Scheduled counts remain visible for the completeness gates and worst-case bounds.

A companion table will show family and track scores, reference baselines, updating and closure separately, model-caused failures versus unresolved provider errors, and resource use. The existing scoring rule is unchanged; no answer-length adjustment is introduced.

Each main table's caption gives the date, evaluation version and round scorer version. The report's Methods give the model, its settings and its budgets. This method supplies no model names or results.

## Evaluation tiers and repeats

Funding determines the evaluation tier (not the provider's service tier) before paid evaluation. Stays for round one, as registered: “Round one runs N1 = 75 part-1 stays per arm, the first 75 of the salted order over the pool.” Part 2 runs N2 = 194, on the 194 stays that follow the first 75 in the same order. This method does not name an evaluation tier. This method is not spending authority.

Tiers change the number of stays and repeats, using the same suite and a fixed stay order. For round one, the registered plan fixes N1 at 75.

## Uncertainty and comparisons

For round one, as registered, the marginal (pointwise) 95% intervals use 10,000 bootstrap draws of whole stays, keeping questions from the same stay together. A family or headline cell in which every scored item has the same reward (all 1, or all 0) shows a Jeffreys interval instead. The board will show these row intervals alongside a paired-difference or rank-range display. The simultaneous method and the family of comparisons, as registered for round one: simultaneous 95% (max-t), with two sets, each at a familywise 5% on its own, which is not a joint guarantee across both: the headline set: all P model-pair headline differences; the family set: all P × F model-pair family differences. Overlap or non-overlap of two marginal row intervals alone does not decide whether their difference is clear. As registered: “A family or headline cell is flagged "near ceiling" only when the lower bound of its interval (4.2, or 4.4 for a degenerate cell) is at least 95. It is flagged "near floor" only when the upper bound is at most 5.” These are display flags, not clinical thresholds.

Rank ranges replace unsupported exact places.

Observed interval widths and scored and scheduled counts will be reported after evaluation. No interval width is promised before then; the registered analysis plan (DOI 10.17605/OSF.IO/B4CPH) sets how the intervals are computed. An interval width is not a universal separation threshold or a clinically important difference.

More than 2% unscored questions in the part-1 headline, in any part-1 question type, or in its rolling checkpoints makes a row incomplete and unranked. For round one, as registered: “in a part-1 family with fewer than 50 scheduled items, one unresolved item does not unrank, and two do.” Updating has its own checkpoint gate. Counts remain visible.

## Publication at launch and later

For round one, the report publishes scores, model names, one checked example per model, each model's error-type table and the pairwise common-observed comparisons, labelled descriptive. An example holds only scored fields; the model's free-text note is never quoted.

Round one stays sealed until Mon 1 Mar 2027, so that a late entrant can run on the same stays. As registered: “a model added after the Go is a late entrant: same stays and rules, its own labelled row with its run dates, never in the rank ranges. A late entrant from a developer whose earlier model ran in round one is labelled as such, because that developer's API has already served these items.” As registered: “No later than that date, the run stays' ordinary items, keys, per-item rewards and returned transcripts are released for every arm where the provider's terms allow, without decoys, controls or sealed study cases, under a notice that they are not offered for model training. Anything withheld is listed with its reason.” The worked sample is part of that release. Selection remains subject to the required disclosure checks and applicable provider permissions. The decision does not itself establish those permissions or clear protected reasoning or held material.

Decoys and their matched controls remain aggregate-only pending separate clearance. Sealed round-one results and later results on a revealed round will be labelled separately and never mixed.

Every results table will carry its snapshot date and evaluation and round scorer versions. Corrections will have a dated explanation and retain the prior result identifier, so readers can distinguish a correction from a new evaluation. These presentation requirements do not themselves release answers, traces or per-question results.

Pre-round analysis record: the round-one analysis plan, filed on Fri 20 Nov 2026 as an OSF open-ended registration (DOI 10.17605/OSF.IO/B4CPH).
