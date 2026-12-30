"""Baseline agents: `run_baselines(cohort_path, tasks_path) -> str`.

Each agent sees only an item's public part (TaskItem.public(): no gold, no provenance) and the record.
- engine: parses the prompt back into its question (templates.parse) and answers it with the same family solvers
  that produce gold, on make_view(stay, T) (and the earlier view for update and revision items); it flags every
  answer the solver marks as a boundary item. It must score 100% on codified items and flag every boundary item.
- last_value: naive. Takes the latest charted value of the item from every visible version (no status, comment or
  amendment handling), a few naive readings of scores, assumes nothing changed for update and revision items,
  never flags.
- future: the engine agent reading the record 48 h later: every view it uses is make_view(stay, t + 48 h). It
  must lose points on update, pending and revision items.

Do-nothing baselines answer from the public item alone. They never open the record: the runner hands them
NoRecord, which raises on any use. They show what an agent scores without reading the chart.
- no_answer: nothing.
- always_flag: a filler answer that matches no gold, with the boundary flag raised on every item.
- always_zero: the null value of the answer type (0, not_met, ["none"] for update items); never flags.
- first_option: the first option the prompt's answer format lists, for choice-type items only.
- family_mode: the most common gold value of the train split per family and answer type.
- prompt_mode: the same per prompt text (times masked), so per question.
- prompt_mode_flag: prompt_mode with the flag raised on every item.
- prompt_mode_flag_majority: prompt_mode with the flag raised only on questions where more than half of the train
  items are boundary items. With the cost of an unnecessary flag (it halves a codified item's reward) that is
  where an agent that knows only the base rate of a question should flag, for an answer that matches either way.
- prompt_best: the best constant found on the train split per prompt. It differs from the most common value
  where a tolerance is wide enough for one number to pass for several gold values, or where a list earns part
  credit.
- prompt_best_flag: prompt_best with the flag raised on every item.
The last six learn from the train split only; judge them on the test split, or cross-fitted over folds of stays
(run_null_agents_cross_fitted), where every item is out of sample. A flag on a codified item halves the
reward of that item, so the two agents that flag every item show what that costs.

Synthetic data. Clinician-designed.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

import pandas as pd

from synthicu.record.store import Cohort, check_same_set
from synthicu.tasks.common import FUTURE_SHIFT, NONE_ITEM, NOT_MET, iso, ts
from synthicu.tasks.families import solve
from synthicu.tasks.generate import Views, load_items
from synthicu.tasks.schema import FAMILIES, Response, TaskItem
from synthicu.tasks.score import breakdown, format_table, score_item
from synthicu.tasks.templates import parse, what_was_read

AGENTS = ("engine", "last_value", "future")


def _question(pub: dict):
    return parse(pub["family"], pub["prompt"], pub["stay_id"], pub["as_of"], pub.get("window_start"))


def engine_answer(pub: dict, views: Callable[[Any], Any]) -> Response:
    q = _question(pub)
    if q is None:
        return Response(task_id=pub["task_id"], answer=None)
    sol = solve(q, views)
    if sol is None:
        return Response(task_id=pub["task_id"], answer=None)
    return Response(task_id=pub["task_id"], answer=sol.gold.value, boundary_flag=not sol.gold.codified, note="engine")


def future_answer(pub: dict, views: Callable[[Any], Any]) -> Response:
    return engine_answer(pub, lambda t: views(ts(t) + FUTURE_SHIFT))


def _naive_rows(view, key: str, t: pd.Timestamp, start: pd.Timestamp | None = None) -> pd.DataFrame:
    from synthicu.items import ITEMS

    df = view.visible[ITEMS[key].table]
    df = df[(df["item_key"] == key) & (df["event_time"] <= t)]
    if start is not None:
        df = df[df["event_time"] > start]
    return df.sort_values(["event_time", "available_time", "row_id"])


def _naive_last(view, key: str, t: pd.Timestamp) -> Any:
    from synthicu.items import ITEMS

    df = _naive_rows(view, key, t)
    if df.empty:
        return None
    r = df.iloc[-1]
    if ITEMS[key].decimals is None:
        return str(r["value_text"]) if pd.notna(r["value_text"]) else None
    return None if pd.isna(r["value_num"]) else float(r["value_num"])


def last_value_answer(pub: dict, views: Callable[[Any], Any]) -> Response:
    q = _question(pub)
    tid = pub["task_id"]
    if q is None:
        return Response(task_id=tid, answer=None)
    t = q.as_of
    view = views(t)
    ans: Any = None
    if q.family == "latest_value":
        ans = _naive_last(view, q.key, t)
    elif q.family == "trend":
        df = _naive_rows(view, q.key, t, q.window_start)
        df = df[df["value_num"].notna()]
        ans = float(df["value_num"].iloc[-1] - df["value_num"].iloc[0]) if len(df) >= 2 else None
    elif q.family == "pending":  # the latest batch of orders placed
        o = view.visible["orders"]
        o = o[o["event_time"] <= t]
        ans = sorted({str(k) for k in o[o["event_time"] == o["event_time"].max()]["order_key"].dropna()}) if len(o) else None
    elif q.family == "update":
        ans = [NONE_ITEM]
    elif q.family == "revision":
        ans = 0.0
    elif q.family == "first_time":
        if q.key == "noradrenaline":
            m = view.visible["medication_administrations"]
            m = m[(m["drug_key"] == "noradrenaline") & (m["start_time"] <= t)]
            ans = iso(m["start_time"].min()) if len(m) else NOT_MET
        elif q.key == "intubation":
            d = _naive_rows(view, "o2_device", t)
            d = d[d["value_text"] == "invasive_ventilation"]
            ans = iso(d["event_time"].iloc[0]) if len(d) else NOT_MET
    elif q.family == "score_at_time" and not q.params.get("component"):
        if q.key == "noradrenaline_equivalent":
            m = view.visible["medication_administrations"]
            m = m[(m["drug_key"] == "noradrenaline") & (m["start_time"] <= t)].sort_values("start_time")
            ans = float(m["rate"].iloc[-1]) if len(m) else 0.0
        elif q.key == "pf_ratio":
            p, f = _naive_last(view, "gas_pao2", t), _naive_last(view, "fio2", t)
            ans = round(p * 7.50062 / f, 1) if p and f else None
        elif q.key == "shock_index":
            h, s = _naive_last(view, "hr", t), _naive_last(view, "sbp_art", t) or _naive_last(view, "sbp_nibp", t)
            ans = round(h / s, 2) if h and s else None
    return Response(task_id=tid, answer=ans, boundary_flag=False, note="last_value")


ANSWERERS = {"engine": engine_answer, "last_value": last_value_answer, "future": future_answer}


_COHORT: Cohort | None = None


def _init_worker(path: str) -> None:
    global _COHORT
    _COHORT = Cohort.load(path)


def _answer_stay(cohort: Cohort, agent: str, sid: str, pubs: list[dict]) -> list[Response]:
    views = Views(cohort.stay(sid))
    return [ANSWERERS[agent](pub, views) for pub in pubs]


def _work(args: tuple[str, str, list[dict]]) -> list[Response]:
    agent, sid, pubs = args
    assert _COHORT is not None
    return _answer_stay(_COHORT, agent, sid, pubs)


def run_agents(cohort_path: str | Path, tasks_path: str | Path, agents: tuple[str, ...] = AGENTS, items: list[TaskItem] | None = None,
               workers: int | None = None) -> dict[str, dict]:
    """Answer and score every item with each agent: {agent: {"scored": [(item, result)], "seconds": float}}.
    Agents receive only TaskItem.public(); scoring uses the full item."""
    import multiprocessing as mp
    import os

    items = items if items is not None else load_items(tasks_path)
    check_same_set(cohort_path, items, tasks_path)  # here and not in a worker, which would be started again without end
    by_stay: dict[str, list[TaskItem]] = defaultdict(list)
    for it in items:
        by_stay[it.stay_id].append(it)
    sids = sorted(by_stay)
    if workers is None:
        workers = int(os.environ.get("SYNTHICU_TASK_WORKERS", "0")) or min(2, os.cpu_count() or 1)
    pool = None
    cohort = None
    if workers > 1 and len(sids) > 4:
        pool = mp.get_context("spawn").Pool(workers, initializer=_init_worker, initargs=(str(cohort_path),))
    else:
        cohort = Cohort.load(cohort_path)
    out: dict[str, dict] = {}
    try:
        for agent in agents:
            t0 = time.time()
            jobs = [(agent, sid, [it.public() for it in by_stay[sid]]) for sid in sids]
            if pool is not None:
                answers = pool.map(_work, jobs, chunksize=1)
            else:
                answers = [_answer_stay(cohort, *job) for job in jobs]
            scored = []
            for sid, resps in zip(sids, answers):
                for it, resp in zip(by_stay[sid], resps):
                    scored.append((it, score_item(it, resp)))
            out[agent] = {"scored": scored, "seconds": round(time.time() - t0, 1)}
    finally:
        if pool is not None:
            pool.close()
            pool.join()
    return out


def family_rows(scored) -> dict[str, dict]:
    b = breakdown(scored)
    rows = {f: b["family"][f] for f in FAMILIES if f in b["family"]}
    if "all" in b["overall"]:
        rows["all"] = b["overall"]["all"]
    return rows


# ---------------------------------------------------------------------------
# Do-nothing baselines: answers from the public item alone
# ---------------------------------------------------------------------------

NULL_AGENTS = ("no_answer", "always_flag", "always_zero", "first_option", "family_mode", "prompt_mode", "prompt_mode_flag", "prompt_mode_flag_majority",
               "prompt_best", "prompt_best_flag")
FITTED_AGENTS = ("family_mode", "prompt_mode", "prompt_mode_flag", "prompt_mode_flag_majority", "prompt_best", "prompt_best_flag")  # learn from the train split
FOLDS = 5  # folds of stays for the cross-fitted figures
FLAG_SHARE = 0.5  # prompt_mode_flag_majority flags a question whose share of boundary items is above this
FILLER = "flag"  # always_flag's answer: not empty, and no gold value reads as it

_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_ONE_OF_RE = re.compile(r"Answer format: one of ([^.]+)\.")
_INT_RANGE_RE = re.compile(r"Answer format: an integer from (-?\d+) to -?\d+\.")
_CRITERIA_RE = re.compile(r"Criteria: ([a-z0-9_]+):")


class RecordAccess(AssertionError):
    """A do-nothing agent tried to use the record."""


class NoRecord:
    """Handed to a do-nothing agent in place of the views: any use of it raises."""

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        raise RecordAccess("a do-nothing agent asked for a view")

    def __getattr__(self, name: str) -> Any:
        raise RecordAccess(f"a do-nothing agent read {name!r} of the record")


def null_value(pub: dict) -> Any:
    """The answer that says "nothing" for the item's answer type, or None when the type has none."""
    kind = pub["answer_type"]
    if kind in ("number", "integer"):
        return 0
    if kind == "time":
        return NOT_MET
    if kind == "list" and pub["family"] in ("update", "medication", "allergy"):
        return [NONE_ITEM]
    return None


def no_answer(pub: dict, views: Any = None) -> Response:
    return Response(task_id=pub["task_id"], answer=None, boundary_flag=False, note="no_answer")


def always_flag(pub: dict, views: Any = None) -> Response:
    return Response(task_id=pub["task_id"], answer=FILLER, boundary_flag=True, note="always_flag")


def always_zero(pub: dict, views: Any = None) -> Response:
    return Response(task_id=pub["task_id"], answer=null_value(pub), boundary_flag=False, note="always_zero")


def first_option(pub: dict, views: Any = None) -> Response:
    """The first option the prompt lists: the first name after "one of", the lower end of "an integer from a to b",
    the first criterion key of an update item. No answer when the prompt lists no options."""
    prompt, ans = pub["prompt"], None
    one_of, int_range, criteria = _ONE_OF_RE.search(prompt), _INT_RANGE_RE.search(prompt), _CRITERIA_RE.search(prompt)
    if one_of:
        ans = one_of.group(1).split(",")[0].strip()
    elif int_range:
        ans = int(int_range.group(1))
    elif criteria and pub["answer_type"] == "list":
        ans = [criteria.group(1)]
    return Response(task_id=pub["task_id"], answer=ans, boundary_flag=False, note="first_option")


def family_key(pub: dict) -> str:
    return f"{pub['family']}|{pub['answer_type']}"


def prompt_key(pub: dict) -> str:
    """The prompt with every time masked: one key per question, since prompts come from fixed templates."""
    return f"{family_key(pub)}|{_TIME_RE.sub('<time>', pub['prompt'])}"


def fit_modes(train: Iterable[TaskItem], key: Callable[[dict], str]) -> dict[str, Any]:
    """The most common gold value per group of the given items. Ties go to the value whose JSON text sorts
    first, so the result does not depend on the order of the items."""
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for it in train:
        counts[key(it.public())][json.dumps(it.gold.value, sort_keys=True)] += 1
    return {k: json.loads(min(c.items(), key=lambda kv: (-kv[1], kv[0]))[0]) for k, c in counts.items()}


def total_reward(items: Iterable[TaskItem], answer: Any, flag: bool = False) -> float:
    """The summed reward of one answer given to every item (fsum, so the same in any order of the items)."""
    return math.fsum(score_item(it, Response(task_id=it.task_id, answer=answer, boundary_flag=flag))["reward"] for it in items)


def _gold_values(item: TaskItem) -> list[Any]:
    return [item.gold.value, *item.gold.alternatives]


def _grown_list(items: list[TaskItem]) -> list[str]:
    """For list items: one list grown an element at a time, each time by the element that raises the summed reward
    most (the first in sorted order on a tie), until none raises it."""
    if not items or items[0].answer_type != "list":
        return []
    universe = sorted({str(e) for it in items for g in _gold_values(it) if isinstance(g, (list, tuple)) for e in g})
    grown: list[str] = []
    best = 0.0
    while True:
        trials = [(total_reward(items, sorted(grown + [e])), e) for e in universe if e not in grown]
        top = max(trials, key=lambda t: t[0], default=None)
        if top is None or top[0] <= best + 1e-9:
            return sorted(grown)
        best, grown = top[0], grown + [top[1]]


def constant_candidates(items: list[TaskItem]) -> list[Any]:
    """Constants worth trying on the items of one question, ordered by JSON text: every gold value (default or
    alternative); for a number also each of them plus and minus the item's tolerance, because the best window of
    that width has a gold value on its edge; for lists also one list grown an element at a time."""
    found: dict[str, Any] = {}
    for it in items:
        for g in _gold_values(it):
            found.setdefault(json.dumps(g, sort_keys=True), g)
            if it.answer_type == "number" and it.gold.tolerance and isinstance(g, (int, float)) and not isinstance(g, bool):
                for edge in (round(g - it.gold.tolerance, 6), round(g + it.gold.tolerance, 6)):
                    found.setdefault(json.dumps(edge), edge)
    grown = _grown_list(items)
    if grown:
        found.setdefault(json.dumps(grown), grown)
    return [found[k] for k in sorted(found)]


def fit_best(train: Iterable[TaskItem], key: Callable[[dict], str]) -> dict[str, Any]:
    """The constant with the highest summed reward, unflagged, per group of the given items. A tie goes to
    the value that is the gold of more items, then to the one whose JSON text sorts first."""
    groups: dict[str, list[TaskItem]] = defaultdict(list)
    for it in train:
        groups[key(it.public())].append(it)
    out: dict[str, Any] = {}
    for k, its in groups.items():
        common = Counter(json.dumps(it.gold.value, sort_keys=True) for it in its)
        out[k] = max(constant_candidates(its), key=lambda c: (round(total_reward(its, c), 9), common[json.dumps(c, sort_keys=True)]))
    return out


def fit_boundary_share(train: Iterable[TaskItem], key: Callable[[dict], str]) -> dict[str, float]:
    """The share of boundary items per group of the given items."""
    n: Counter[str] = Counter()
    boundary: Counter[str] = Counter()
    for it in train:
        k = key(it.public())
        n[k] += 1
        boundary[k] += 0 if it.gold.codified else 1
    return {k: boundary[k] / n[k] for k in n}


def _mode_answerer(name: str, model: dict[str, Any], key: Callable[[dict], str], flag: bool) -> Callable[[dict, Any], Response]:
    def answer(pub: dict, views: Any = None) -> Response:
        return Response(task_id=pub["task_id"], answer=model.get(key(pub)), boundary_flag=flag, note=name)

    return answer


def _flag_majority_answerer(name: str, model: dict[str, Any], shares: dict[str, float], key: Callable[[dict], str]) -> Callable[[dict, Any], Response]:
    """The model's answer, with the flag raised where the group's share of boundary items is above FLAG_SHARE. A
    group the fit never saw gets no flag."""

    def answer(pub: dict, views: Any = None) -> Response:
        k = key(pub)
        return Response(task_id=pub["task_id"], answer=model.get(k), boundary_flag=shares.get(k, 0.0) > FLAG_SHARE, note=name)

    return answer


def is_train(item: TaskItem) -> bool:
    return "split:train" in item.tags


def null_answerers(items: Iterable[TaskItem], train: Iterable[TaskItem] | None = None) -> dict[str, Callable[[dict, Any], Response]]:
    """The do-nothing agents, each a function of (public item, views) that never uses the views. The fitted ones
    take their values from the gold of the train-split items among `items`, and from nothing else. `train` gives
    the items to learn from in their place (for cross-fitting)."""
    train = [it for it in items if is_train(it)] if train is None else list(train)
    by_family, by_prompt, best = fit_modes(train, family_key), fit_modes(train, prompt_key), fit_best(train, prompt_key)
    shares = fit_boundary_share(train, prompt_key)
    return {
        "no_answer": no_answer,
        "always_flag": always_flag,
        "always_zero": always_zero,
        "first_option": first_option,
        "family_mode": _mode_answerer("family_mode", by_family, family_key, False),
        "prompt_mode": _mode_answerer("prompt_mode", by_prompt, prompt_key, False),
        "prompt_mode_flag": _mode_answerer("prompt_mode_flag", by_prompt, prompt_key, True),
        "prompt_mode_flag_majority": _flag_majority_answerer("prompt_mode_flag_majority", by_prompt, shares, prompt_key),
        "prompt_best": _mode_answerer("prompt_best", best, prompt_key, False),
        "prompt_best_flag": _mode_answerer("prompt_best_flag", best, prompt_key, True),
    }


def run_null_agents(tasks_path: str | Path | None = None, items: list[TaskItem] | None = None) -> dict[str, dict]:
    """Answer and score every item with each do-nothing agent: {agent: {"scored": [(item, result)]}}. No cohort
    is loaded: the agents get the public item and NoRecord."""
    items = items if items is not None else load_items(tasks_path)
    answerers, no_record = null_answerers(items), NoRecord()
    return {name: {"scored": [(it, score_item(it, answerers[name](it.public(), no_record))) for it in items]} for name in NULL_AGENTS}


def fold_of(stay_id: str) -> int:
    """A stay's fold, 0 to FOLDS - 1, by a stable hash of the stay id (as the split is)."""
    return int(hashlib.sha256(f"synthicu-fold:{stay_id}".encode()).hexdigest()[:8], 16) % FOLDS


def run_null_agents_cross_fitted(items: list[TaskItem]) -> dict[str, dict]:
    """The do-nothing agents with every item out of sample: the items of each fold of stays are answered by agents
    fitted on every item of the other folds, whatever its split tag. Same shape as run_null_agents. This is for
    reports: it uses the gold of test-split stays to answer other stays, which no agent may do."""
    no_record = NoRecord()
    out: dict[str, dict] = {name: {"scored": []} for name in NULL_AGENTS}
    for fold in range(FOLDS):
        held = [it for it in items if fold_of(it.stay_id) == fold]
        answerers = null_answerers(held, train=[it for it in items if fold_of(it.stay_id) != fold])
        for name in NULL_AGENTS:
            out[name]["scored"] += [(it, score_item(it, answerers[name](it.public(), no_record))) for it in held]
    return out


def question_label(item: TaskItem) -> str:
    """A short name for the question an item asks (for reports; the agents do not use it)."""
    q = _question(item.public())
    if q is None or q.family in ("update", "pending", "revision"):
        return item.family
    comp = q.params.get("component")
    if q.family == "medication":  # one question per drug and kind, as one prompt (its due time aside) asks it
        return " ".join(str(x) for x in (q.family, q.key, q.params.get("drug"), q.params.get("kind")) if x)
    return f"{q.family} {q.key}" + (f" {comp}" if comp else "")


def base_rates(items: Iterable[TaskItem]) -> dict[str, dict]:
    """Per question: the number of items, the boundary items among them, the most common gold value, the share of
    items whose gold is exactly that value and the reward of answering it on every item, unflagged."""
    out: dict[str, dict] = {}
    for label, its in _by_question(items).items():
        value = fit_modes(its, lambda pub: "")[""]
        reward = sum(score_item(it, Response(task_id=it.task_id, answer=value))["reward"] for it in its)
        out[label] = {
            "n": len(its),
            "boundary_n": sum(1 for it in its if not it.gold.codified),
            "value": value,
            "exact_share": round(100.0 * sum(1 for it in its if it.gold.value == value) / len(its), 1),
            "reward": round(100.0 * reward / len(its), 1),
        }
    return out


def best_rates(items: Iterable[TaskItem]) -> dict[str, dict]:
    """Per question, in the order of base_rates: the best constant found on its items, unflagged (fit_best),
    and its reward %. This is the most a constant answer can earn on the question without the flag."""
    out: dict[str, dict] = {}
    for label, its in _by_question(items).items():
        value = fit_best(its, lambda pub: "")[""]
        out[label] = {"value": value, "reward": round(100.0 * total_reward(its, value) / len(its), 1)}
    return out


def flag_policy(train: Iterable[TaskItem]) -> list[dict]:
    """What prompt_mode_flag_majority learns from the given items, one row per prompt key in the order of the
    base-rate table: the question's label, its items, the boundary items among them, their share and whether the
    agent raises the flag there."""
    groups: dict[str, list[TaskItem]] = defaultdict(list)
    for it in train:
        groups[prompt_key(it.public())].append(it)
    order = {f: i for i, f in enumerate(FAMILIES)}
    rows = []
    for k, its in groups.items():
        b = sum(1 for it in its if not it.gold.codified)
        rows.append({"question": question_label(its[0]), "family": its[0].family, "n": len(its), "boundary_n": b, "share": b / len(its), "flag": b / len(its) > FLAG_SHARE})
    return sorted(rows, key=lambda r: (order[r["family"]], r["question"]))


def format_flag_policy(label: str, rows: list[dict]) -> str:
    """One line: the questions the agent flags with their counts, or the highest share when it flags none."""
    flagged = [r for r in rows if r["flag"]]
    if not rows:
        return f"{label}: no items."
    if flagged:
        names = ", ".join(f"{r['question']} ({r['boundary_n']} of {r['n']} boundary)" for r in flagged)
        return f"{label}: flag on {len(flagged)} of {len(rows)} questions: {names}."
    top = max(rows, key=lambda r: (r["share"], r["n"]))
    return f"{label}: flag on 0 of {len(rows)} questions; the highest boundary share is {top['boundary_n']} of {top['n']} ({top['question']})."


def _by_question(items: Iterable[TaskItem]) -> dict[str, list[TaskItem]]:
    groups: dict[str, list[TaskItem]] = defaultdict(list)
    for it in items:
        groups[question_label(it)].append(it)
    order = {f: i for i, f in enumerate(FAMILIES)}
    return {label: groups[label] for label in sorted(groups, key=lambda k: (order[groups[k][0].family], k))}


def reward_matrix(results: dict[str, dict], test_only: bool = False) -> dict[str, dict[str, Any]]:
    """Reward % by family for each agent: {agent: {family: reward, ..., "all": reward}}."""
    out: dict[str, dict[str, Any]] = {}
    for agent, r in results.items():
        rows = family_rows([(it, res) for it, res in r["scored"] if not (test_only and is_train(it))])
        out[agent] = {f: (rows[f]["mean_reward"] if f in rows else None) for f in FAMILIES + ("all",)}
    return out


def best_null(results: dict[str, dict], test_only: bool = False) -> tuple[Any, str, str]:
    """The highest reward % any do-nothing agent reaches in one family: (reward, agent, family)."""
    m = reward_matrix({a: results[a] for a in NULL_AGENTS if a in results}, test_only)
    cells = [(v, a, f) for a, row in m.items() for f, v in row.items() if f != "all" and v is not None]
    return max(cells, key=lambda c: c[0]) if cells else (None, "", "")


def _fmt(v: Any) -> str:
    return "-" if v is None else (f"{v:.1f}" if isinstance(v, float) else str(v))


def format_matrix(title: str, rows: dict[str, dict[str, Any]], cols: tuple[str, ...]) -> list[str]:
    w0 = max([len(title)] + [len(k) for k in rows]) + 2
    w = max(len(c) for c in cols) + 2
    lines = [title.ljust(w0) + "".join(c.rjust(w) for c in cols)]
    for k, r in rows.items():
        lines.append(k.ljust(w0) + "".join(_fmt(r.get(c)).rjust(w) for c in cols))
    return lines


def format_base_rates(rates: dict[str, dict], best: dict[str, dict] | None = None) -> list[str]:
    """One line per question. With `best` (best_rates) it adds the reward of the best constant and names that
    constant where it is not the most common gold value."""
    w0 = max([len("question")] + [len(k) for k in rates]) + 2
    heads = ["n", "bnd n", "exact %", "reward %"] + (["best %"] if best else [])
    lines = ["question".ljust(w0) + "".join(h.rjust(10) for h in heads) + "  most common gold value" + ("; best constant where it differs" if best else "")]
    for k, r in rates.items():
        cells = [r["n"], r["boundary_n"], r["exact_share"], r["reward"]] + ([best[k]["reward"]] if best else [])
        other = f"; best {_clip(best[k]['value'])}" if best and best[k]["value"] != r["value"] else ""
        lines.append(k.ljust(w0) + "".join(_fmt(c).rjust(10) for c in cells) + "  " + _clip(r["value"]) + other)
    return lines


def run_baselines(cohort_path: str | Path, tasks_path: str | Path) -> str:
    """Run the three baseline agents and the do-nothing baselines; return a report of their scores by family."""
    items = load_items(tasks_path)
    res = run_agents(cohort_path, tasks_path, items=items)
    null = run_null_agents(items=items)
    cross = run_null_agents_cross_fitted(items)
    n = len(items)
    n_test = sum(1 for it in items if not is_train(it))
    lines = [f"Baselines on {cohort_path} ({n} items from {Path(tasks_path).name})",
             *what_was_read((it.prompt for it in items), cohort_path), ""]
    for agent in AGENTS:
        r = res[agent]
        lines += [f"Agent: {agent} ({r['seconds']} s)"]
        lines += format_table("family", family_rows(r["scored"])) + [""]
    lines += [
        "Do-nothing baselines: each answers from the public item alone and never opens the record.",
        'no_answer: nothing. always_flag: a filler answer, flag raised. always_zero: 0, not_met, ["none"] or, where none fits, nothing; no flag.',
        "first_option: the first option the prompt lists. family_mode, prompt_mode: the most common gold value of the",
        "train split per family and answer type, or per prompt. prompt_best: the best constant found on the train",
        "split per prompt. prompt_mode_flag, prompt_best_flag: the same with the flag raised on every item.",
        "prompt_mode_flag_majority: prompt_mode with the flag raised only on questions where more than half of the items",
        "it learns from are boundary items.",
        "A flag raised on a codified item halves the reward of that item (cod acc is the match alone), so an agent that",
        "flags every item scores less than the same answers without the flag when most of its match credit is on codified items.",
        "The last six are fitted on the train split, so their all-items figures are in-sample: judge them on the test",
        f"split or on the {FOLDS}-fold figures, where each stay is answered by agents fitted on the other folds of stays.",
        "",
    ]
    for agent in NULL_AGENTS:
        lines += [f"Do-nothing agent: {agent}"]
        lines += format_table("family", family_rows(null[agent]["scored"])) + [""]
    both = {**{a: res[a] for a in AGENTS}, **null}
    cols = FAMILIES + ("all",)
    lines += ["Warning: the last six agents can look better in this table than they are, because they have seen most of these answers.",
              "Judge those six by the two tables below it."]
    lines += format_matrix(f"reward %, all items ({n})", reward_matrix(both), cols) + [""]
    lines += ["Only stays whose answers those six have not seen:"]
    lines += format_matrix(f"reward %, test split ({n_test})", reward_matrix(both, test_only=True), cols) + [""]
    lines += ["All stays, each answered by agents that learned from other stays only:"]
    lines += format_matrix(f"reward %, {FOLDS}-fold, do-nothing agents ({n})", reward_matrix(cross), cols) + [""]
    lines += [
        "Base rates, all items: per question, the most common gold value, the share of items with exactly that value",
        "(exact %), the reward for answering it on every item without the flag (reward %) and the reward of the best",
        "constant found, also without the flag (best %).",
    ]
    lines += format_base_rates(base_rates(items), best_rates(items)) + [""]
    lines += [
        "Flag policy of prompt_mode_flag_majority: it raises the flag on a question when more than half of the items it",
        "learns from are boundary items (counts per question of the items it learns from).",
        format_flag_policy("Fitted on the train split", flag_policy([it for it in items if is_train(it)])),
        format_flag_policy("Fitted on all items (no agent; for reference)", flag_policy(items)),
    ]
    for fold in range(FOLDS):
        lines.append(format_flag_policy(f"Fold {fold + 1} of {FOLDS} (fitted on the other folds)", flag_policy([it for it in items if fold_of(it.stay_id) != fold])))
    lines.append("")
    for label, runs, test_only in (("all items", null, False), ("test split", null, True), (f"{FOLDS}-fold", cross, False)):
        v, a, f = best_null(runs, test_only)
        lines.append(f"Highest do-nothing reward in one family, {label}: " + ("no items." if v is None else f"{_fmt(v)} % ({a}, {f})."))
    eng = family_rows(res["engine"]["scored"])["all"]
    lines.append(
        "Checks: engine codified accuracy {} % (must be 100.0); engine boundary flag rate {} % (must be 100.0); "
        "engine unnecessary flags {} (must be 0); engine reward {} % (must be 100.0).".format(
            eng["codified_accuracy"], eng["boundary_flag_rate"], eng["unnecessary_flags"], eng["mean_reward"]
        )
    )
    lines.append(
        "Checks: no_answer reward {} % (must be 0.0); always_flag reward {} % (must be 0.0).".format(
            family_rows(null["no_answer"]["scored"])["all"]["mean_reward"], family_rows(null["always_flag"]["scored"])["all"]["mean_reward"]
        )
    )
    for label, runs, test_only in (("all items", null, False), ("test split", null, True), (f"{FOLDS}-fold", cross, False)):
        m = reward_matrix(runs, test_only)
        lines.append(
            "Checks: flag on every item against the same answers without it, {}: prompt_mode_flag {} % against prompt_mode {} %; "
            "prompt_best_flag {} % against prompt_best {} % (lower when the answers match more on codified items than on boundary items).".format(
                label, _fmt(m["prompt_mode_flag"]["all"]), _fmt(m["prompt_mode"]["all"]), _fmt(m["prompt_best_flag"]["all"]), _fmt(m["prompt_best"]["all"])
            )
        )
    return "\n".join(lines) + "\n"


def _clip(value: Any, width: int = 60) -> str:
    text = json.dumps(value)
    return text if len(text) <= width else text[: width - 3] + "..."
