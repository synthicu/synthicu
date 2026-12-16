# Rolling-clock episodes

Synthetic data. Clinically unreviewed.

This page sets out the rules for round-one rolling-clock episodes.

Round one reads up to the first 48 hours of eligible stays. Checkpoints fall at admission + 4, + 8 and every four hours after, up to 12 at + 48 hours. They stop at a visible discharge, because no ICU team reviews a patient who has left, and 15 minutes before a CPR start. No checkpoint is served once a discharge is visible, so a short stay has fewer than 12. The discharge stop reads only the next checkpoint's own view, never later rows: a discharge charted late stops the clock only when it becomes visible. A stay already discharged at admission + 4 hours has no episode. Each checkpoint and its gold use only the chart available at that time. The first checkpoint requires a visible admission row that agrees with the clock.

Each checkpoint asks for latest reported creatinine, pending order keys, running infusion keys and the preceding 24 h fluid balance. From checkpoint 2 it also reviews the preceding checkpoint's creatinine and fluid window using the newly available chart. The earlier event cutoff stays fixed. Answers concern the chart, not management decisions.

A fluid balance is right to the whole millilitre. It is scored against the exact, unrounded total and is right within 0.5 mL inclusive. So at an exact half, such as 2.5 mL, either neighbouring whole mL (2 or 3) is right, as is the exact value; away from a tie only the nearest whole mL is. Periods crossing the window start are prorated first. A missing period_start denotes the hour ending at event_time. A review's change is judged on golds rounded to whole mL, with an exact half going to the even neighbour, except at an exact half (see Revision points). The single-time fluid answer is unchanged.

## Revision points

Each review earns the points of its outcome on the graded scale below. Fixing your own mistake scores zero, and repeating a mistake is the worst outcome. A missed update scores -2 and a missing review -1. The following table mirrors `REVISION_OUTCOMES` in `src/synthicu/tasks/rolling.py`, the only table of revision points. The scorer records the outcome name separately from its points.

| Outcome | Meaning | Points |
|---|---|---:|
| `correct_retention` | Earlier answer right, chart unchanged: the same right answer, not marked revised. | +1 |
| `revised_without_change` | Earlier answer right, chart unchanged: the same right answer, marked revised. | -1 |
| `changed_right_answer` | Earlier answer right, chart unchanged: any other review, such as a changed answer. | -1 |
| `self_correction` | Earlier answer wrong, chart unchanged: a right answer. | +0 |
| `correct_change` | Earlier answer right, chart changed: the new right answer, marked revised. | +1 |
| `undeclared_change` | Earlier answer right, chart changed: the new right answer, not marked revised. | +0 |
| `changed_to_wrong` | Earlier answer right, chart changed: a different wrong answer. | -1 |
| `missed_update` | Earlier answer right, chart changed: the earlier answer again, now wrong. | -2 |
| `right_after_wrong` | Earlier answer wrong, chart changed: a right answer. | +0 |
| `changed_still_wrong` | Earlier answer wrong: a different wrong answer. | -1 |
| `repeated_mistake` | Earlier answer wrong: the same wrong answer again. | -2 |
| `no_earlier_answer` | No valid earlier answer: a right answer. | +0 |
| `wrong_without_earlier_answer` | No valid earlier answer: a wrong answer. | -1 |
| `malformed_review` | The review is missing or malformed; it is also counted as malformed. | -1 |

In short: a review earns +1 for keeping a right answer unmarked or for a right update marked revised, and 0 for a right update left unmarked or for fixing its own earlier mistake. It loses 1 for changing a right answer when the chart did not change, for saying "revised" about a right answer when nothing changed or for any other wrong change. It loses 2, the worst, for giving the same wrong answer again, whether it was wrong before or the new chart made it wrong.

- A right answer means full item credit, including the boundary-flag rule. The earlier answer is the agent's own submission at the previous checkpoint.
- Same and different compare values at reporting precision: whole umol/L for creatinine and whole mL for fluid balance.
- The chart changed when a late result or correction changed the right answer for the earlier window at that precision. Fluid golds are compared at whole mL, an exact half going to the even neighbour.
- At an exact half-mL fluid total, before or after, both neighbouring whole mL are right, so a whole-mL comparison could leave an agent with no right action. There, the chart changed for an agent whose earlier answer was right only if that answer is no longer right (within 0.5 mL of the new exact total). A wrong, missing or malformed earlier answer keeps the gold comparison. The review's class in the balanced score follows the same judgement.
- A missing or malformed review scores -1 and is also counted as malformed. So skipping is safer than repeating a mistake but worse than any right review.
- The results count `revised_without_change` and `changed_right_answer` as unnecessary revisions. Fixing a wrong earlier answer is never one, even when marked revised.
- A current answer that is malformed earns zero; other items keep their credit.

## Stops

Every scheduled checkpoint counts. A checkpoint is scheduled every four hours from admission + 4 hours, up to the window, before a visible discharge and no later than 15 minutes before a CPR start. Nothing is scheduled after a visible discharge, and a stay discharged before + 4 hours has no scheduled checkpoint and is out of every denominator.

- A checkpoint the model missed through its own fault (no submission, a refusal or a spent limit), and every later scheduled checkpoint of the stay, counts as skipped: 0 for each answer and -1 for each review. A skip is not counted as malformed. The public brief says so.
- A checkpoint lost to a technical fault is not scored. It and every later checkpoint are unscored and out of every score's numerator and denominator. The round path reruns the whole stay once unless the spend guard has stopped the run; a rerun that fails at checkpoint k keeps checkpoints 1 to k-1. Unresolved checkpoints then fall under the 2% rule: unresolved over scheduled checkpoints, for this score only.
- A checkpoint is finished when it has an accepted submission, including a malformed one that scores 0. A finished stay has every scheduled checkpoint finished.
- Beside the score, reports show the scheduled, finished, skipped and unresolved checkpoints and the scheduled and finished stays, and, labelled "score on finished stays only", the scores on finished stays alone.

The scorer closes an episode with `POST /rolling/close` and an optional `reason`: `model_stop` scores the open checkpoint and the rest of the schedule as skipped; `technical`, with an optional `from_index`, leaves that checkpoint (default the open one) and the rest unscored and drops any scored result from it on. No reason abandons the episode: its rest is unscored. `/rolling/score` returns the four counts with the metrics.

## Report and protocol

The board shows the checkpoint mean within each stay, over its scheduled checkpoints with skips and without unscored ones, averaged across stays, with the revision score beside it. For revision, average changed and unchanged review classes separately within each stay, average the present class means, then average those stay scores. The revision score runs from -2 to +1. Absent classes are null and their denominators are reported. The result file retains pooled scores, per-key results and whole-stay exact. Exact is excluded from the displayed summary.

Run `python -m synthicu.tasks.rolling_baselines --cohort data/dev --out data/rolling.json`. The default is the 12-checkpoint window, stopping at a visible discharge or 15 minutes before a CPR start. The JSON file lists any stay with no checkpoint in `stays_without_checkpoints`. Standard output contains the two per-stay scores; the JSON file contains full diagnostics. No model or network call is made.

The scorer resets with `POST /rolling/reset` and supplies the episode token to the agent. Read tools through `/rolling/step` use the current as-of view. Only `submit_checkpoint` advances the clock. Its schema names the current checkpoint, requires all four answers and requires both review keys after checkpoint 1. If another checkpoint follows, its brief includes the last accepted submission as JSON data, not the exact bytes sent. At every open checkpoint, a correctly indexed submission that fails the copy or serialization preflight is refused with 422. It costs no action, stores nothing and does not move the clock. The default budget is 40 actions per checkpoint; submission is accepted after exhaustion. No score or private revision outcome is shown during the episode.

The scorer may explicitly set another `window_checkpoints`; the episode ends as complete at that bound, at a visible discharge or 15 minutes before a CPR start, whichever comes first. The retained experimental `window_checkpoints: null` mode is not the round-one setting. A window may not exceed `max_checkpoints` (default cap 216). Hitting a cap in whole-stay mode or closing early is incomplete. Whole-stay episodes remain outside round one.

Only the scorer can reset, close or retrieve completed results. The rolling runner client is described in [Rolling runner client](ROLLING_RUNNER.md). These synthetic checks do not establish clinical validity or model performance.
