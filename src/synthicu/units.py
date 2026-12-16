"""Unit conversions. Canonical units are UK SI."""

from __future__ import annotations

MMHG_PER_KPA = 7.50062
CREATININE_UMOL_PER_MGDL = 88.4
BILIRUBIN_UMOL_PER_MGDL = 17.1
GLUCOSE_MGDL_PER_MMOL = 18.016
LACTATE_MGDL_PER_MMOL = 9.008
UREA_MMOL_PER_BUN_MGDL = 0.357
BUN_MGDL_PER_UREA_MMOL = 2.801


def kpa_to_mmhg(kpa: float) -> float:
    return kpa * MMHG_PER_KPA


def mmhg_to_kpa(mmhg: float) -> float:
    return mmhg / MMHG_PER_KPA


def creatinine_umol_to_mgdl(umol: float) -> float:
    return umol / CREATININE_UMOL_PER_MGDL


def creatinine_mgdl_to_umol(mgdl: float) -> float:
    return mgdl * CREATININE_UMOL_PER_MGDL


def bilirubin_umol_to_mgdl(umol: float) -> float:
    return umol / BILIRUBIN_UMOL_PER_MGDL


def bilirubin_mgdl_to_umol(mgdl: float) -> float:
    return mgdl * BILIRUBIN_UMOL_PER_MGDL


def glucose_mmol_to_mgdl(mmol: float) -> float:
    return mmol * GLUCOSE_MGDL_PER_MMOL


def glucose_mgdl_to_mmol(mgdl: float) -> float:
    return mgdl / GLUCOSE_MGDL_PER_MMOL


def lactate_mmol_to_mgdl(mmol: float) -> float:
    return mmol * LACTATE_MGDL_PER_MMOL


def urea_mmol_to_bun_mgdl(mmol: float) -> float:
    return mmol * BUN_MGDL_PER_UREA_MMOL


def bun_mgdl_to_urea_mmol(mgdl: float) -> float:
    return mgdl * UREA_MMOL_PER_BUN_MGDL


def pf_ratio_mmhg(pao2_kpa: float, fio2_fraction: float) -> float:
    """P/F in mmHg from PaO2 in kPa and FiO2 as a fraction (0.21 to 1.0)."""
    if not 0.2 <= fio2_fraction <= 1.0:
        raise ValueError(f"FiO2 must be a fraction in [0.2, 1.0], got {fio2_fraction}")
    return kpa_to_mmhg(pao2_kpa) / fio2_fraction
