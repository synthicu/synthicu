"""Two chart-record allergy questions. Synthetic data. Clinically unreviewed."""

from synthicu import LABEL
from synthicu.tasks.common import Question

FAMILY = "allergy"
KEYS = ("recorded", "classes")
TEXT = {
    "recorded": "Does the chart record a drug allergy at the as-of time?",
    "classes": "Which drug classes have an allergy label recorded on the chart at the as-of time?",
}
FORMAT = {
    "recorded": "one of yes, no",
    "classes": 'a list of drug classes (penicillin, sulfonamide), each listed once, or ["none"] if none is recorded',
}


def render(q: Question) -> str:
    return (f"{TEXT[q.key]} Read the current allergy rows available by that time, including unconfirmed labels; "
            f"leave out cancelled or entered-in-error rows. Answer format: {FORMAT[q.key]}. {LABEL}")


def candidates(stay_id, as_of) -> list[Question]:
    return [Question(FAMILY, FAMILY, stay_id, as_of, key) for key in KEYS]
