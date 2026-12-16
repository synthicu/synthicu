"""Ward drug-round times that the tools read.

The round times are ward policy, the same for every stay.

Only the round times and the late limits are here.

Keys are `interval_h` as text, as in a cohort manifest.

Synthetic data. Clinically unreviewed.
"""

from __future__ import annotations

from typing import Any

ROUNDS: dict[str, Any] = {
    "maps": {"4": [2, 6, 10, 14, 18, 22], "6": [0, 6, 12, 18], "8": [6, 14, 22], "12": [6, 18], "24": [8]},
    # a drug's own times for one interval: enoxaparin daily at 18:00, insulin aspart with meals at 08:00, 12:00 and
    # 18:00, senna at 22:00
    "drug_maps": {"enoxaparin": {"24": [18]}, "insulin_aspart": {"8": [8, 12, 18]}, "senna": {"24": [22]}},
    "late_limit_min": {"4": 90, "6": 120, "8": 120, "12": 120, "24": 240},
    "on_time_max_min": 60,
}
