# The data

Synthetic data. Clinician-designed.

| | `data/dev` | `data/v0` |
|---|---|---|
| Stays | 30 | 300 |
| Questions | 730 | 7,021 |
| `split:train` / `split:test` | 632 / 98 | 5,654 / 1,367 |

A program with fixed rules made the stays from seed 20261007. No language model wrote any of it.

It starts each stay as septic shock 35%, postoperative 25%, ARDS 20%, DKA 15% and AKI 5%. These are design shares, not measured prevalence.

Each folder holds:

- `visible/`: the chart, as 18 Parquet tables
- `visible/dictionary.json`: what the keys and codes in the tables mean, with units
- `tasks.jsonl`: the questions with their answers, such as "What is the latest valid temperature (item key temp) at the as-of time?"

## Two times

Every row says when something happened (`event_time`) and when the chart first showed it (`available_time`). Filtering on `available_time` is not enough: end, stop and result times and stop reasons are already filled in. `make_view` hides them until they happen:

```sh
python - <<'PY'
from synthicu.record.store import Cohort
from synthicu.record.view import make_view

stay = Cohort.load("data/dev").stay("S00012")
for time in ("2150-01-09T08:00:00Z", "2150-01-09T08:15:00Z"):
    print(time, make_view(stay, time).series("creatinine").iloc[-1].value_num)
PY
```

It prints 235, then 226. The second sample was taken before 08:00, but its result came back at 08:15. `make_view(stay, time).table("chart_events")` gives a whole table.

## Reading a row

- Times are UTC.
- A correction is a new row. Its `supersedes_row_id` names the old one, and `.table()` leaves the old one out.
- Some entries are late, repeated, missing or wrong on purpose.
- A missing value does not mean normal, or not done.
- A `T` in a coma score means that a tube stops the patient from speaking. Read `value_text`: `value_num` counts speech as 1.

`synthicu export-fhir --cohort data/dev --out data/quickstart/fhir` writes the stays as FHIR R4. It leaves out usual medicines, holds, the time at which a prescription stopped, the first value of a corrected result, feeding tubes, chest drains, pleural taps and heart and lung ultrasound.
