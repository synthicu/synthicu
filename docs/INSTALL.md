# Install and see a chart

Synthetic data. Clinician-designed.

## Install

You need Linux or a Mac, Git and Python 3.12. Ubuntu 24.04 also needs `sudo apt install python3.12-venv`. Python 3.13 and 3.14 work too, but not for the Inspect kit.

```sh
git clone --branch v0.1.1 https://github.com/synthicu/synthicu.git && cd synthicu
python3.12 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements-lock.txt && python -m pip install --no-deps --no-build-isolation -e .
synthicu selfcheck
```

Look for "The install works" near the end.

Run every command in this folder. In a new terminal, type `. .venv/bin/activate` first.

`pip install synthicu` alone brings no stays and no questions.

## First run

```sh
SYNTHICU_SCORER_TOKEN=any-word synthicu run-agent --cohort data/dev --out data/quickstart/runs/first
```

This asks a guessing model eight questions. It needs no key and costs nothing. The last line says what doing nothing scores: here 12.5% too. Give each run a new `--out` folder.

## See a chart

```sh
synthicu viewer --cohort data/dev --stay S00002 --out data/quickstart/S00002.html
```

Open the file in a browser. The slider moves through the stay.

[The data](DICTIONARY.md) says what each file holds.

## Coming from 0.1.0

Clone again, so that the program and both practice sets change together. Then run your models again. Do not score old replies against the new questions: `synthicu score` gives a wrong score without a warning.
