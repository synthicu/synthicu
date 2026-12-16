# Run a model against SynthICU v1

Synthetic data. Clinically unreviewed.

**The Inspect kit's model mode (in `integrations/inspect/`) is the supported way to run a model on the practice tasks (tested with Inspect's mock model, and run once with a real model on three practice tasks), and the release also supplies `run-agent` provider routes, which have not been tested with real models in this public configuration.**

## Steps for an outside team

1. **Get the complete release record.** Obtain the public source/tag, exact environment, asset hashes, allowed public task subset, practice-data scorer and comparison rules. Check the supplied terms. If a required value is missing, stop that stage and mark it unavailable; do not substitute private material or historical reports.

2. **Check the local setup.** Follow the [reproducibility guide](PUBLIC_REPRODUCIBILITY.md) to pin source/environment, check the hashes of the shipped practice cohorts and other allowed files, and run the specified tests and baselines. Record failures, skips and unrun stages. Local baseline scoring does not run your model or reproduce a private leaderboard result.

3. **Define and authorise your model run.** Record provider, model/version, service tier, settings, task selection, interaction limits and repeats. Arrange your own credentials, data-handling permissions and spending cap. Follow the model-mode instructions in the Inspect kit README.

4. **Separate agent and evaluator access.** Give the agent only the approved task projection and time-filtered chart tools. Keep full future history, hidden state, task answers, scorer credentials and evaluator outputs outside its access. Do not mount the whole generated directory, even if named “visible”.

5. **Report a version-matched result.** Keep version identities and permitted run metadata. Compare only matching public scopes, tracks, denominators and aggregation rules. Saved-response replay needs separately cleared responses and a tested replay command; otherwise label it unavailable. Do not publish private scores, traces or entire run directories.

## What you should get back

The released reporting contract should provide reading reward and family/boundary measures, scheduled/scored/unscored/unfinished counts, accepted whole-stay uncertainty, failure counts, tool calls, tokens, cost and time. These are expected fields, not supplied results. The execution-metadata “scored” flag is not a score.

The [leaderboard method](LEADERBOARD_method.md) keeps updating, closure and red-team results separate. Model failures score zero; unresolved provider failures remain unscored. More than 2% unscored in the part-1 headline, in any part-1 family, or in its rolling checkpoints makes a reading row incomplete and unranked. For round one, as registered, in a part-1 family with fewer than 50 scheduled items, one unresolved item does not unrank, and two do. Unavailable is not zero. Denominator and simultaneous comparison for round one: as registered in the analysis plan (DOI 10.17605/OSF.IO/B4CPH); the leaderboard method explains both rules. If this page and the registered analysis plan (DOI 10.17605/OSF.IO/B4CPH) differ, the plan governs.

## Evidence required for a public comparison

**No pilot performance, cost or reliability claim is made:** this guide supplies no accepted measurements. Attach the accepted evidence reference, exact release and analysis versions, compared population and denominator, uncertainty, failures and missingness before making a result claim. A local baseline or structural checker pass is not such evidence. Compare like-for-like endpoints; a clinical conversation score, diagnostic accuracy or derivation reward from another benchmark is not directly comparable with this chart-reading reward.

The contribution is a bounded temporal chart-reading design, not a first clinical leaderboard or proven advantage.

## Costs and limits

Local tests and baselines need no paid provider call. Your compute/storage may still cost money. New model runs incur provider charges and repeat/retry costs. Obtain current rates and measure usage within an authorised cap. No reliable per-run price is available here; the project's round budgets are not your quote.

Synthetic, scripted records are not representative clinical populations. Scores cannot establish clinical competence, treatment effects, patient safety, regulatory suitability or transfer to real records. Software checks do not establish independent clinical validity or freedom from leakage.

