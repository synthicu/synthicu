# SynthICU

Synthetic data. Clinician-designed.

SynthICU tests how well AI models read adult intensive care charts. SynthICU is rule-based: its ICU stays are fictional, and they are not made from patient records.

You get two sets of practice stays (30 and 300), 7,751 questions with answers, a scorer and a kit for Inspect. It is for research, not for patient care.

## Try it

```sh
git clone --branch v0.1.1 https://github.com/synthicu/synthicu.git && cd synthicu
python3.12 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements-lock.txt && python -m pip install --no-deps --no-build-isolation -e .
SYNTHICU_SCORER_TOKEN=any-word synthicu run-agent --cohort data/dev --out data/quickstart/runs/first
```

It ends with 12.5%. That is right: the test model only guesses.

## Next

- [See a chart](https://github.com/synthicu/synthicu/blob/main/docs/INSTALL.md#see-a-chart)
- [Test your own model](https://github.com/synthicu/synthicu/blob/main/docs/YOUR-MODEL.md)
- [What it can't tell you](https://github.com/synthicu/synthicu/blob/main/docs/v1/KNOWN_LIMITATIONS.md)
- [What changed since 0.1.0](https://github.com/synthicu/synthicu/blob/main/CHANGELOG.md)

Licences: LICENSE for code, LICENSE-DATA for data and documents. The program that makes the stays is private for now. To cite it, see CITATION.cff.
