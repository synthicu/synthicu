"""Synthetic ICU EHR.

No language model is used anywhere in data generation.
Synthetic data. Clinician-designed.
"""

__version__ = "0.1.1"
LABEL = "Synthetic data. Clinician-designed."
# What each release calls its data. A question of 0.1.0 keeps its own label, and the task readers take both.
LABELS = {"0.1.0": "Synthetic data. Clinically unreviewed.", "0.1.1": LABEL}


class ChartSetError(ValueError):
    """Charts that are not whole, or questions that were not made from them. The command line prints the message alone."""
