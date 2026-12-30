# What SynthICU can't tell you

Synthetic data. Clinician-designed.

- **Clinical skill.** A high score does not show that a model is safe or useful with real patients.
- **Agreement with other clinicians.** No independent clinician has reviewed the charts or the answers yet.
- **How common things are.** The stays come from rules, so deaths, diagnoses and treatments in them say nothing about real units.
- **Good care.** Treatment in the charts is simplified and sometimes wrong.

## Before you trust a score

- **Guessing earns points.** The best of our guessing programs opens no chart and scores 32.6% on `data/v0`. It learns from the answers to other stays.
- **The answers are public.** A model may have met them in training.
- **The two sets overlap.** All 30 stay ids of `data/dev` are also in `data/v0`: six are the same stay, 24 are other patients. Do not train on one set and test on the other.
- **One hint gives the future away.** Every patient whose chart shows end-of-life care dies on the unit.
- **38 questions can be read two ways.** 31 of them ask for the KDIGO stage at a time, not the highest so far.
- **Tests with no final result include imaging.** 79 questions lose marks without it.

## Round one

Round one compares models on other stays, sealed until 1 March 2027. It will publish scores, model names, error types, comparisons between models and one checked example for each. [The plan](https://doi.org/10.17605/OSF.IO/B4CPH) is registered.
