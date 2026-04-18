#!/usr/bin/env python3
"""
PDA PC-SAFT Parameter Calculator
=================================
Framework for calculating PC-SAFT parameters and BIP estimates for an
industrial Propane Deasphalting (PDA) unit Aspen Plus / Python digital
twin model.

Methodology:
  1. Pure component params (m, σ, ε/k) from Panuganti et al. (Fuel 93, 2012)
     → Fixed by MW and aromaticity (γ). NOT tuning knobs.
  2. Binary interaction params (kij) are the calibration lever.
     → Adjusted to match measured DAO SARA composition.
  3. Mass balance from Feed SARA + DAO SARA → component recovery targets.

References:
  [1] Panuganti et al., Fuel 93 (2012) 658-669 — Table 5, 6, 7
  [2] Gonzalez et al., Energy Fuels 21 (2007) 1231-1242
  [3] Gross & Sadowski, Ind Eng Chem Res 40 (2001) 1244-1260
  [4] Richon et al., J Chem Eng Data 36 (1991) 104-111
"""

import math
import json
import sys
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

# ====================================================================
# SECTION 1: PANUGANTI CORRELATIONS (Table 5 & 6, Fuel 93)
# ====================================================================

# Table 5: Light components (fixed, from Gross & Sadowski 2001)
LIGHT_PARAMS = {
    'N2':  {'m': 1.206,  'sigma': 3.313, 'ek': 90.96,  'MW': 28.04},
    'CO2': {'m': 2.073,  'sigma': 2.785, 'ek': 169.21, 'MW': 44.01},
    'H2S': {'m': 1.6517, 'sigma': 3.0737,'ek': 227.34, 'MW': 34.08},
    'C1':  {'m': 1.000,  'sigma': 3.704, 'ek': 150.03, 'MW': 16.04},
    'C2':  {'m': 1.607,  'sigma': 3.520, 'ek': 191.42, 'MW': 30.07},
    'C3':  {'m': 2.002,  'sigma': 3.618, 'ek': 208.11, 'MW': 44.10},
}


def calc_saturates_params(MW: float) -> dict:
    """
    Panuganti Table 6, saturates correlation (γ = 0.0).
    Represents n-alkanes, isoparaffins, and naphthenes.
    Valid range: MW ~ 100-600 (petroleum saturates).

    These are NOT crude-dependent. They depend only on MW.
    The assumption: saturates across crudes have similar molecular
    structure at the same MW (predominantly aliphatic chains + rings).
    """
    m = 0.0257 * MW + 0.8444
    sigma = 4.047 - 4.8013 * math.log(MW) / MW
    ek = math.exp(5.5769 - 9.523 / MW)
    return {'m': m, 'sigma': sigma, 'ek': ek, 'MW': MW, 'gamma': 0.0}


def calc_ar_params(MW: float, gamma: float) -> dict:
    """
    Panuganti Table 6, Aromatics + Resins correlation.

    gamma (γ) = aromaticity parameter:
      γ = 0.0 → benzene derivative (single ring, heavy alkyl substitution)
      γ = 1.0 → polynuclear aromatic (condensed fused rings, minimal alkyl)
      Typical values: ARO 0.20-0.40, RES 0.40-0.60

    The correlation INTERPOLATES between two homologous series:
      - Alkylbenzenes (γ=0): m increases steeply with MW (long chains)
      - PNA (γ=1): m increases slowly (compact fused rings)

    These parameters ARE crude-dependent through γ, which reflects the
    average molecular structure of the SARA fraction for that specific crude.
    However, for a given crude's SARA analysis, γ is approximately constant.
    Panuganti adjusts γ to match density and bubble pressure of the crude.
    """
    # Benzene derivative correlations (γ=0)
    m_bd = 0.0223 * MW + 0.751
    sigma_bd = 4.1377 - 38.1483 / MW
    ek_bd = 0.00436 * MW + 283.93

    # PNA correlations (γ=1)
    m_pna = 0.0101 * MW + 1.7296
    sigma_pna = 4.6169 - 93.98 / MW
    ek_pna = 508 - 234100 / (MW ** 1.5)

    # Linear interpolation
    m = (1 - gamma) * m_bd + gamma * m_pna
    sigma = (1 - gamma) * sigma_bd + gamma * sigma_pna
    ek = (1 - gamma) * ek_bd + gamma * ek_pna

    return {'m': m, 'sigma': sigma, 'ek': ek, 'MW': MW, 'gamma': gamma}


def calc_asphaltene_params(MW: float = 1700,
                           m: float = 33.0,
                           sigma: float = 4.3,
                           ek: float = 400.0) -> dict:
    """
    Asphaltene parameters — initial values from Gonzalez et al. (2008).
    MW = 1700 g/mol represents pre-aggregated asphaltene nanoaggregates.

    These are TUNABLE after aromaticity is set (Panuganti Section 2.3.3).
    Tuning priority: ε/k first (controls ASP solubility in propane),
    then m and σ if needed.
    """
    return {'m': m, 'sigma': sigma, 'ek': ek, 'MW': MW, 'gamma': None}


# ====================================================================
# SECTION 2: BIP MATRIX (Table 7, Panuganti 2012)
# ====================================================================

# Base BIP values from Panuganti Table 7
# These were established from PURE COMPOUND VLE data, not pseudo-components
BASE_BIPS = {
    ('C3', 'SAT'):  0.010,  # Richon 1991 (light paraffin + naphthene)
    ('C3', 'ARO'):  0.010,  # Panuganti: same kij for all C3-liquid pairs
    ('C3', 'RES'):  0.010,  # aromaticity captured through ε/k, not kij
    ('C3', 'ASP'):  0.010,  # ASP rejection driven by m=33 vs m=2 (chain term)
    ('SAT', 'ARO'): 0.007,  # Richon 1991 (pentane-benzene VLE), Wang & Lu 1971
    ('SAT', 'RES'): 0.007,  # same as SAT-ARO
    ('SAT', 'ASP'): 0.004,  # weak vdW interaction across very different MW
    ('ARO', 'RES'): 0.000,  # same A+R family in Panuganti framework
    ('ARO', 'ASP'): 0.000,  # colloidal stabilization (Gonzalez 2007)
    ('RES', 'ASP'): 0.000,  # colloidal stabilization
}


# ====================================================================
# SECTION 3: MASS BALANCE FROM FEED + DAO SARA
# ====================================================================

@dataclass
class SARAComposition:
    sat: float   # wt% saturates
    aro: float   # wt% aromatics
    res: float   # wt% resins
    asp: float   # wt% asphaltenes

    def __post_init__(self):
        total = self.sat + self.aro + self.res + self.asp
        if abs(total - 100.0) > 1.0:
            print(f"  WARNING: SARA sums to {total:.1f}%, not 100%")

    def as_fractions(self) -> dict:
        return {
            'SAT': self.sat / 100,
            'ARO': self.aro / 100,
            'RES': self.res / 100,
            'ASP': self.asp / 100,
        }


@dataclass
class PDAMassBalance:
    """
    Computes component-level mass flows from Feed SARA + DAO SARA + yield.

    The methodology (from the user's 'aspen' sheet):
    - Assume 100% SAT recovery to DAO (all saturates go to DAO)
    - Assume 0% ASP recovery to DAO (all asphaltenes go to pitch)
    - Solve for ARO and RES mass flows in DAO using measured DAO SARA wt%
    """
    feed_sara: SARAComposition
    dao_sara: SARAComposition
    feed_flow: float = 100.0  # kg/h basis

    def compute(self) -> dict:
        f = self.feed_sara.as_fractions()
        d = self.dao_sara.as_fractions()

        # Feed component mass flows
        sat_feed = f['SAT'] * self.feed_flow
        aro_feed = f['ARO'] * self.feed_flow
        res_feed = f['RES'] * self.feed_flow
        asp_feed = f['ASP'] * self.feed_flow

        # Known: all SAT goes to DAO, all ASP goes to pitch
        sat_dao = sat_feed
        asp_dao = 0.0

        # From DAO SARA composition (asphaltene-free):
        # d['ARO'] = aro_dao / (sat_dao + aro_dao + res_dao)
        # d['RES'] = res_dao / (sat_dao + aro_dao + res_dao)
        # This is a 2x2 linear system: A @ [aro_dao, res_dao]^T = b

        # Equation 1: aro_dao * (1 - d['ARO']) - res_dao * d['ARO'] = sat_dao * d['ARO']
        # Equation 2: -aro_dao * d['RES'] + res_dao * (1 - d['RES']) = sat_dao * d['RES']

        import numpy as np
        A = np.array([
            [1 - d['ARO'], -d['ARO']],
            [-d['RES'],     1 - d['RES']]
        ])
        b = np.array([sat_dao * d['ARO'], sat_dao * d['RES']])

        x = np.linalg.solve(A, b)
        aro_dao = x[0]
        res_dao = x[1]

        dao_flow = sat_dao + aro_dao + res_dao + asp_dao
        asp_flow = self.feed_flow - dao_flow

        # Recovery fractions
        aro_recovery = aro_dao / aro_feed if aro_feed > 0 else 0
        res_recovery = res_dao / res_feed if res_feed > 0 else 0

        return {
            'feed_flow': self.feed_flow,
            'dao_flow': dao_flow,
            'asphalt_flow': asp_flow,
            'dao_yield_wt_pct': dao_flow / self.feed_flow * 100,

            'sat_feed': sat_feed, 'sat_dao': sat_dao,
            'aro_feed': aro_feed, 'aro_dao': aro_dao,
            'res_feed': res_feed, 'res_dao': res_dao,
            'asp_feed': asp_feed, 'asp_dao': asp_dao,

            'sat_recovery': 1.0,
            'aro_recovery': aro_recovery,
            'res_recovery': res_recovery,
            'asp_recovery': 0.0,

            'aro_to_asphalt': aro_feed - aro_dao,
            'res_to_asphalt': res_feed - res_dao,
        }


# ====================================================================
# SECTION 4: BIP ESTIMATION LOGIC
# ====================================================================

def estimate_bip_adjustments(mass_balance: dict,
                              pure_params: dict) -> dict:
    """
    Estimate BIP adjustments needed to match DAO composition.

    Physical reasoning for WHY kij adjustment is the right lever:

    1. Pure component params (m, σ, ε/k) represent the AVERAGE molecular
       structure of each SARA fraction. These come from MW and γ via
       well-established correlations (Panuganti Table 6). Changing these
       would mean claiming the molecules have different structure than
       what MW + aromaticity imply. That's wrong.

    2. Binary interaction params (kij) represent the DEPARTURE of the
       real cross-interaction from the geometric mean combining rule.
       For pseudo-components that are MIXTURES of hundreds of molecules,
       the "effective" kij is NOT the same as for any single pair.

    3. In Panuganti's framework, kij(C3, all liquid) = 0.010 uniformly.
       This was established from binary VLE of pure propane + pure
       hydrocarbons (pentane, benzene, decane, etc.). But our "ARO"
       pseudo-component at MW=590 is NOT a pure compound — it's a
       mixture of mono-ring alkylbenzenes (propane-soluble) through
       4-ring condensed PAHs (propane-insoluble). The effective kij
       for this mixture should be LOWER than 0.010 because the
       propane-soluble sub-fraction pulls the average toward compatibility.

    4. Similarly, "RES" at MW=900 contains misclassified Aro-3 material
       (from standard SARA methods), which means RES includes some
       propane-partially-soluble material. Its effective kij should
       also be lower than 0.010.

    Adjustment direction:
      - DECREASE kij → increase cross dispersion energy → more compatible → more soluble in C3
      - kij(C3,SAT) stays at 0.010 (SAT recovery already ~100%)
      - kij(C3,ASP) stays at 0.010 (ASP rejection already ~100%)
      - kij(C3,ARO) and kij(C3,RES) are decreased
    """

    aro_rec = mass_balance['aro_recovery']
    res_rec = mass_balance['res_recovery']

    # Heuristic initial estimates based on recovery fraction
    # These provide STARTING POINTS for Aspen Plus tuning
    # The relationship: lower kij → higher recovery to DAO
    #
    # Physical bounds: kij typically -0.02 to +0.05 for hydrocarbon systems
    # Current: 0.010 → ~0% recovery for ARO and RES
    # Target: ~9% ARO recovery, ~16% RES recovery
    #
    # Empirical mapping (needs validation in Aspen):
    # Recovery ~0%  → kij = 0.010 (current)
    # Recovery ~5%  → kij ≈ 0.005
    # Recovery ~10% → kij ≈ 0.000
    # Recovery ~20% → kij ≈ -0.005
    # Recovery ~50% → kij ≈ -0.015

    def recovery_to_kij_estimate(recovery: float) -> float:
        """Rough mapping from target recovery to kij starting point."""
        # Linear interpolation as first approximation
        # This is NOT a physical law — it's a numerical starting point
        if recovery <= 0.001:
            return 0.010
        elif recovery <= 0.05:
            return 0.010 - (recovery / 0.05) * 0.005
        elif recovery <= 0.15:
            return 0.005 - ((recovery - 0.05) / 0.10) * 0.010
        elif recovery <= 0.30:
            return -0.005 - ((recovery - 0.15) / 0.15) * 0.010
        else:
            return -0.020

    kij_c3_aro = recovery_to_kij_estimate(aro_rec)
    kij_c3_res = recovery_to_kij_estimate(res_rec)

    adjusted_bips = dict(BASE_BIPS)
    adjusted_bips[('C3', 'ARO')] = kij_c3_aro
    adjusted_bips[('C3', 'RES')] = kij_c3_res

    return {
        'base_bips': BASE_BIPS,
        'adjusted_bips': adjusted_bips,
        'kij_c3_aro': kij_c3_aro,
        'kij_c3_res': kij_c3_res,
        'aro_recovery_target': aro_rec,
        'res_recovery_target': res_rec,
        'note': (
            "These are STARTING ESTIMATES. Run Aspen Plus with these values, "
            "compare DAO composition, then fine-tune kij(C3-ARO) and kij(C3-RES) "
            "until measured DAO SARA is matched. kij(C3-SAT)=0.010 and "
            "kij(C3-ASP)=0.010 should NOT be changed."
        ),
    }


# ====================================================================
# SECTION 5: FULL PARAMETER SET GENERATOR
# ====================================================================

def generate_aspen_parameters(
    feed_sara: SARAComposition,
    dao_sara: SARAComposition,
    vtb_MW: float = 728.9,
    MW_SAT: float = 400,
    MW_ARO: float = 590,
    MW_RES: float = 900,
    MW_ASP: float = 1700,
    gamma_SAT: float = 0.0,
    gamma_ARO: float = 0.30,
    gamma_RES: float = 0.50,
) -> dict:
    """
    Master function: generates complete PC-SAFT parameter set for Aspen Plus.

    Inputs:
      - Feed SARA composition (wt%)
      - DAO SARA composition (wt%)
      - VTB molecular weight (from lab or design)
      - MW for each pseudo-component
      - Aromaticity (γ) for ARO and RES

    MW selection:
      Must satisfy harmonic mean closure: 1/MW_VTB = Σ(wᵢ/MWᵢ)
      Given SAT, RES, ASP MWs and feed SARA, MW_ARO is back-calculated.

    Aromaticity (γ) selection:
      γ is NOT crude-dependent per se — it depends on the MOLECULAR
      CHARACTER of the fraction. But since different crudes have different
      molecular populations in each SARA cut:
        - For Middle East crudes (Arab Light/Heavy, Basra):
          γ_ARO ≈ 0.25-0.35, γ_RES ≈ 0.45-0.55
        - For naphthenic crudes (Venezuelan, Canadian):
          γ_ARO ≈ 0.15-0.25, γ_RES ≈ 0.35-0.45
      The Panuganti paper adjusts γ to match crude oil density and
      bubble pressure. For dead oil (no gas), density is the primary target.
    """

    f = feed_sara.as_fractions()

    # Step 1: Verify/adjust MW_ARO for harmonic mean closure
    inv_MW_others = f['SAT']/MW_SAT + f['RES']/MW_RES + f['ASP']/MW_ASP
    target_inv_MW_aro = 1/vtb_MW - inv_MW_others
    MW_ARO_calculated = f['ARO'] / target_inv_MW_aro

    print("=" * 70)
    print("PC-SAFT PARAMETER GENERATION")
    print("=" * 70)

    if abs(MW_ARO_calculated - MW_ARO) > 10:
        print(f"\n  NOTE: MW_ARO adjusted from {MW_ARO:.0f} to {MW_ARO_calculated:.0f}")
        print(f"  to satisfy harmonic mean MW closure = {vtb_MW}")
        MW_ARO = MW_ARO_calculated

    # Step 2: Pure component parameters
    params = {
        'C3':  LIGHT_PARAMS['C3'],
        'SAT': calc_saturates_params(MW_SAT),
        'ARO': calc_ar_params(MW_ARO, gamma_ARO),
        'RES': calc_ar_params(MW_RES, gamma_RES),
        'ASP': calc_asphaltene_params(MW_ASP),
    }

    print(f"\n--- Pure Component Parameters (PCES-1) ---")
    print(f"{'Comp':<6} {'MW':>8} {'γ':>6} {'m (PCSFTM)':>12} {'σ (PCSFTV)':>12} {'ε/k (PCSFTU)':>14}")
    print("-" * 65)
    for name in ['C3', 'SAT', 'ARO', 'RES', 'ASP']:
        p = params[name]
        g = p.get('gamma', None)
        g_str = f"{g:.2f}" if g is not None else "—"
        print(f"{name:<6} {p['MW']:8.1f} {g_str:>6} {p['m']:12.3f} {p['sigma']:12.3f} {p['ek']:14.2f}")

    # Step 3: Mass balance
    print(f"\n--- Mass Balance ---")
    mb = PDAMassBalance(feed_sara, dao_sara)
    balance = mb.compute()

    print(f"  Feed: {balance['feed_flow']:.1f} kg/h")
    print(f"  DAO:  {balance['dao_flow']:.3f} kg/h ({balance['dao_yield_wt_pct']:.2f}%)")
    print(f"  Pitch: {balance['asphalt_flow']:.3f} kg/h")
    print(f"\n  Component recovery to DAO:")
    print(f"    SAT: {balance['sat_recovery']*100:.1f}%")
    print(f"    ARO: {balance['aro_recovery']*100:.2f}%")
    print(f"    RES: {balance['res_recovery']*100:.2f}%")
    print(f"    ASP: {balance['asp_recovery']*100:.1f}%")

    # Step 4: BIP estimation
    print(f"\n--- BIP Estimates ---")
    bip_result = estimate_bip_adjustments(balance, params)

    print(f"  kij(C3-SAT) = 0.010  (fixed — SAT fully soluble)")
    print(f"  kij(C3-ARO) = {bip_result['kij_c3_aro']:.4f}  ← ADJUSTED (target: {balance['aro_recovery']*100:.1f}% ARO recovery)")
    print(f"  kij(C3-RES) = {bip_result['kij_c3_res']:.4f}  ← ADJUSTED (target: {balance['res_recovery']*100:.1f}% RES recovery)")
    print(f"  kij(C3-ASP) = 0.010  (fixed — ASP fully rejected)")

    # Step 5: Full BIP matrix
    adj = bip_result['adjusted_bips']
    comps = ['C3', 'SAT', 'ARO', 'RES', 'ASP']
    print(f"\n--- PCSAIJ Matrix for Aspen Plus ---")
    print(f"{'':>6}", end="")
    for c in comps:
        print(f"  {c:>6}", end="")
    print()
    for i, ci in enumerate(comps):
        print(f"{ci:<6}", end="")
        for j, cj in enumerate(comps):
            if i == j:
                val = 0.0
            else:
                key = (ci, cj) if (ci, cj) in adj else (cj, ci)
                val = adj.get(key, 0.0)
            print(f"  {val:6.3f}", end="")
        print()

    # Step 6: Feed composition for Aspen
    print(f"\n--- VTB-FEED Stream Composition (mass fraction) ---")
    for name in ['SAT', 'ARO', 'RES', 'ASP']:
        print(f"  {name}: {f[name]:.4f}")

    return {
        'pure_params': params,
        'mass_balance': balance,
        'bip_result': bip_result,
        'feed_fractions': f,
    }


# ====================================================================
# SECTION 6: SENSITIVITY ANALYSIS
# ====================================================================

# ====================================================================
# SECTION 7: 7-COMPONENT FRAMEWORK
# ====================================================================

# 7-component BIP matrix (PCSAIJ) — Panuganti baseline
# kij = 0.010 for ALL C3-pseudocomponent pairs (non-negotiable).
# Differential solubility is driven by MW/γ (chain term), NOT BIP tuning.
BIP_7COMP = {
    ('C3',    'SAT'):   0.010,
    ('C3',    'ARO_L'): 0.010,
    ('C3',    'ARO_H'): 0.010,
    ('C3',    'RES_L'): 0.010,
    ('C3',    'RES_H'): 0.010,
    ('C3',    'ASP'):   0.010,
    ('SAT',   'ARO_L'): 0.005,  # light fractions: similar alkyl character
    ('SAT',   'ARO_H'): 0.007,  # heavy fractions: Richon 1991 value
    ('SAT',   'RES_L'): 0.005,
    ('SAT',   'RES_H'): 0.007,
    ('SAT',   'ASP'):   0.004,  # weak vdW across very different MW
    ('ARO_L', 'ARO_H'): 0.000,  # same A+R family — Panuganti convention
    ('ARO_L', 'RES_L'): 0.000,
    ('ARO_L', 'RES_H'): 0.000,
    ('ARO_L', 'ASP'):   0.000,
    ('ARO_H', 'RES_L'): 0.000,
    ('ARO_H', 'RES_H'): 0.000,
    ('ARO_H', 'ASP'):   0.000,
    ('RES_L', 'RES_H'): 0.000,
    ('RES_L', 'ASP'):   0.000,
    ('RES_H', 'ASP'):   0.000,
}

COMPS_7 = ['C3', 'SAT', 'ARO_L', 'ARO_H', 'RES_L', 'RES_H', 'ASP']

GAMMA_DEFAULTS_7COMP = {
    'SAT':   0.00,   # pure saturates
    'ARO_L': 0.15,   # mono/di-ring + heavy alkyl chains
    'ARO_H': 0.45,   # condensed 3-4+ fused ring PAHs
    'RES_L': 0.30,   # moderate-MW polar aromatics (SARA-misclassified)
    'RES_H': 0.55,   # true heavy resins + heteroatoms
    'ASP':   None,   # fixed params
}


def compute_mw_subfractions(
    MW_ARO: float, f_aro_L: float, MW_ARO_L: float,
    MW_RES: float, f_res_L: float, MW_RES_L: float,
) -> Tuple[float, float]:
    """
    Compute MW_ARO_H and MW_RES_H from harmonic mean constraints.

    Constraint (ARO): f_L/MW_L + (1-f_L)/MW_H = 1/MW_parent
    Solved:           MW_H = (1 - f_L) / (1/MW_parent - f_L/MW_L)

    Parameters
    ----------
    MW_ARO   : parent ARO molecular weight (g/mol)
    f_aro_L  : light-ARO mass fraction = aro_dao / aro_feed
    MW_ARO_L : user-set MW for ARO_L sub-fraction (primary tuning knob)
    MW_RES   : parent RES molecular weight (g/mol)
    f_res_L  : light-RES mass fraction = res_dao / res_feed
    MW_RES_L : user-set MW for RES_L sub-fraction (primary tuning knob)

    Returns
    -------
    (MW_ARO_H, MW_RES_H)
    """
    denom_aro = 1.0 / MW_ARO - f_aro_L / MW_ARO_L
    if denom_aro <= 1e-9:
        raise ValueError(
            f"MW_ARO_L={MW_ARO_L} is too large for f_aro_L={f_aro_L:.4f}, "
            f"MW_ARO={MW_ARO}. Reduce MW_ARO_L."
        )
    MW_ARO_H = (1.0 - f_aro_L) / denom_aro

    denom_res = 1.0 / MW_RES - f_res_L / MW_RES_L
    if denom_res <= 1e-9:
        raise ValueError(
            f"MW_RES_L={MW_RES_L} is too large for f_res_L={f_res_L:.4f}, "
            f"MW_RES={MW_RES}. Reduce MW_RES_L."
        )
    MW_RES_H = (1.0 - f_res_L) / denom_res

    return MW_ARO_H, MW_RES_H


def verify_bulk_mw(
    feed_fractions: dict,
    mw_dict: dict,
    vtb_MW: float,
) -> Tuple[float, float]:
    """
    Verify harmonic mean MW closure over 6 pseudo-components (excl. C3).

    Parameters
    ----------
    feed_fractions : mass fractions keyed by component name
    mw_dict        : MW (g/mol) keyed by component name
    vtb_MW         : target bulk MW (g/mol)

    Returns
    -------
    (computed_MW, error_pct)
    """
    inv_sum = sum(feed_fractions[k] / mw_dict[k] for k in feed_fractions)
    computed_MW = 1.0 / inv_sum if inv_sum > 1e-12 else float('inf')
    error_pct = abs(computed_MW - vtb_MW) / vtb_MW * 100.0
    return computed_MW, error_pct


def verify_bulk_sg(
    feed_fractions: dict,
    sg_dict: dict,
    vtb_SG: float,
) -> Tuple[float, float]:
    """
    Verify weighted-average SG closure over 6 pseudo-components (excl. C3).

    Uses weight-fraction averaging (not volume-fraction) since feed_fractions
    are mass fractions and SG is close to unity. For refinery accuracy a more
    rigorous approach would use volume-weighted averaging of density, but
    weight-average SG is within ~0.5 % for petroleum fractions with SG range
    0.85-1.15 — adequate for Aspen hypothetical definition.

    Parameters
    ----------
    feed_fractions : mass fractions keyed by component name
    sg_dict        : SG keyed by component name
    vtb_SG         : target bulk VTB SG

    Returns
    -------
    (computed_SG, error_pct)
    """
    computed_SG = sum(feed_fractions[k] * sg_dict[k] for k in feed_fractions)
    error_pct = abs(computed_SG - vtb_SG) / vtb_SG * 100.0
    return computed_SG, error_pct


def Tb_riazi_daubert(MW: float, SG: float) -> float:
    """
    Normal boiling point from MW and SG via the Riazi-Daubert correlation
    (API Technical Data Book, Procedure 2B2.1; Riazi & Daubert, Ind. Eng. Chem.
    Proc. Des. Dev. 19, 1980; and Riazi, "Characterization and Properties of
    Petroleum Fractions", ASTM 2005).

        Tb [K] = 9.3369 · exp(1.6514e-4·MW + 1.4103·SG − 7.5152e-4·MW·SG)
                       · MW^0.5369 · SG^−0.7276

    Validity range (Riazi 2005):
        MW : ~70 to 700 g/mol
        SG : ~0.63 to 0.97
        Expected output: ~300 K to ~850 K

    NOTE: For MW > 1200 the correlation becomes NON-MONOTONIC (the exponential
    term dominates and Tb starts to fall with MW). DO NOT apply it to
    asphaltene-scale MWs (>~1200). Validated against n-alkanes to <0.5 %
    error and against PAHs (pyrene) to <5 %.

    Parameters
    ----------
    MW : molecular weight (g/mol)
    SG : specific gravity at 15.6 °C (water = 1)

    Returns
    -------
    Tb in Kelvin
    """
    Tb_K = (9.3369
            * math.exp(1.6514e-4 * MW + 1.4103 * SG - 7.5152e-4 * MW * SG)
            * (MW ** 0.5369)
            * (SG ** -0.7276))
    return Tb_K


def default_SG(MW: float, gamma: Optional[float]) -> float:
    """
    Default specific gravity for a pseudo-component from MW and aromaticity.

    These are starting values based on typical petroleum fraction data;
    the user should override them in the UI when a measured SG is available
    (for the parent fraction). The weighted-average SG of all 7 components
    must equal the measured bulk VTB SG — this is verified separately.

    Trends captured:
      - γ = 0 (saturates): base 0.88, slight increase with MW
      - Light (MW < 600) with γ > 0: 0.88 + 0.15·γ, slight MW term
      - Heavy (MW ≥ 600) with γ > 0: 0.95 + 0.12·γ, slight MW term
      - ASP (γ None): 1.15 convention (no measurement possible)
    """
    if gamma is None:
        return 1.15

    if gamma == 0.0:
        SG = 0.88 + 0.0001 * max(0.0, MW - 400.0)
    elif MW < 600.0:
        SG = 0.88 + 0.15 * gamma + 0.0001 * max(0.0, MW - 400.0)
    else:
        SG = 0.95 + 0.12 * gamma + 0.00005 * max(0.0, MW - 700.0)
    return max(0.85, min(1.20, SG))


def estimate_Tb_SG(MW: float,
                   gamma: Optional[float],
                   SG_override: Optional[float] = None) -> Tuple[float, float]:
    """
    Return (Tb_C, SG) for Aspen Plus hypothetical component definition.

    Tb is computed from Riazi-Daubert (MW + SG). The formula is calibrated
    against TBP / atmospheric-equivalent-temperature (AET) data, so it gives
    the *atmospheric boiling point* that Aspen Plus expects — NOT the
    observed vapor temperature at D1160 vacuum conditions.

    ASPHALTENE (gamma is None) SPECIAL CASE:
      Asphaltenes do not have a physical boiling point — they crack / coke
      above ~350-400 °C. Any "Tb" for ASP in Aspen is a numerical
      convention. We use Tb = 800 °C and SG = 1.15. This is chosen to:
        (a) place ASP well above the heaviest distillable fraction (RES-H)
        (b) remain non-volatile in vapor-liquid flash calculations
        (c) match industry practice for asphaltene hypotheticals
      Riazi-Daubert CANNOT be used for ASP (MW=1700 is outside validity
      range and the correlation is non-monotonic there).

    Parameters
    ----------
    MW          : molecular weight (g/mol)
    gamma       : aromaticity (0.0-1.0) for A+R family, 0.0 for saturates,
                  None for asphaltene (triggers convention path)
    SG_override : optional measured/user-set SG. If None, default_SG() is used.

    Returns
    -------
    (Tb_C, SG)
    """
    # Asphaltene: convention only
    if gamma is None:
        SG = SG_override if SG_override is not None else 1.15
        return 800.0, SG

    # Normal path: SG from user override or default; Tb from Riazi-Daubert
    SG = SG_override if SG_override is not None else default_SG(MW, gamma)
    Tb_K = Tb_riazi_daubert(MW, SG)
    Tb_C = Tb_K - 273.15

    # Safety clamp — well outside any physically meaningful range
    Tb_C = max(100.0, min(900.0, Tb_C))
    return Tb_C, SG


def build_bip_matrix_7comp() -> dict:
    """
    Return the symmetric 7x7 BIP matrix as a 2-D dict.
    Diagonal = 0.0. Off-diagonal from BIP_7COMP (symmetric lookup).

    Returns
    -------
    dict[comp_i][comp_j] = kij  (float)
    """
    matrix = {ci: {cj: 0.0 for cj in COMPS_7} for ci in COMPS_7}
    for (ci, cj), val in BIP_7COMP.items():
        matrix[ci][cj] = val
        matrix[cj][ci] = val
    return matrix


def generate_7comp_params(
    feed_sara: 'SARAComposition',
    dao_sara: 'SARAComposition',
    vtb_MW: float = 728.9,
    vtb_SG: float = 1.031,
    MW_SAT: float = 400.0,
    MW_ARO: float = 590.0,
    MW_RES: float = 900.0,
    MW_ASP: float = 1700.0,
    MW_ARO_L: float = 420.0,
    MW_RES_L: float = 500.0,
    gamma_SAT: float = 0.00,
    gamma_ARO_L: float = 0.15,
    gamma_ARO_H: float = 0.45,
    gamma_RES_L: float = 0.30,
    gamma_RES_H: float = 0.55,
    sg_override: Optional[dict] = None,
) -> dict:
    """
    Generate complete 7-component PC-SAFT parameter set for Aspen Plus.

    Steps
    -----
    1. Mass balance  → f_ARO_L, f_RES_L (from feed + DAO SARA)
    2. MW constraint → MW_ARO_H, MW_RES_H (harmonic mean per parent fraction)
    3. PC-SAFT params for all 7 components via Panuganti correlations
    4. 7x7 BIP matrix (Panuganti baseline — no tuning)
    5. Feed mass fractions for 7-component Aspen stream
    6. Hypothetical component properties (MW, Tb via Riazi-Daubert, SG)
    7. Bulk MW and SG verification

    Parameters
    ----------
    feed_sara   : SARAComposition (wt%) for VTB feed
    dao_sara    : SARAComposition (wt%) for DAO product
    vtb_MW      : measured bulk VTB molecular weight (g/mol)
    vtb_SG      : measured bulk VTB specific gravity (target for bulk check)
    MW_SAT      : parent SAT pseudo-component MW (g/mol)
    MW_ARO      : parent ARO pseudo-component MW (g/mol)
    MW_RES      : parent RES pseudo-component MW (g/mol)
    MW_ASP      : asphaltene aggregate MW (g/mol), default 1700
    MW_ARO_L    : PRIMARY TUNING KNOB — light-ARO sub-fraction MW
    MW_RES_L    : PRIMARY TUNING KNOB — light-RES sub-fraction MW
    gamma_*     : aromaticity for each sub-fraction
    sg_override : dict keyed by component name ('SAT', 'ARO_L', ...). If a
                  component is present, its value is used directly for the
                  Aspen hypothetical SG. Missing components fall back to the
                  default_SG() correlation.

    Returns
    -------
    dict with keys: mass_balance, split_fractions, mw_dict, pure_params,
                    feed_fractions, hypo_props, bip_matrix, bulk_mw, bulk_sg,
                    gamma_map
    """
    sg_override = sg_override or {}

    # Step 1: Mass balance
    mb = PDAMassBalance(feed_sara, dao_sara)
    balance = mb.compute()

    f_aro_L = balance['aro_recovery']   # = aro_dao / aro_feed
    f_res_L = balance['res_recovery']   # = res_dao / res_feed

    # Step 2: MW sub-fractions from harmonic mean constraints
    MW_ARO_H, MW_RES_H = compute_mw_subfractions(
        MW_ARO, f_aro_L, MW_ARO_L,
        MW_RES, f_res_L, MW_RES_L,
    )

    # Step 3: 7-component feed mass fractions (basis 100 kg feed)
    f = feed_sara.as_fractions()
    aro_dao  = balance['aro_dao']
    res_dao  = balance['res_dao']
    aro_feed = balance['aro_feed']
    res_feed = balance['res_feed']

    feed_fracs = {
        'SAT':   f['SAT'],
        'ARO_L': aro_dao  / 100.0,
        'ARO_H': (aro_feed - aro_dao) / 100.0,
        'RES_L': res_dao  / 100.0,
        'RES_H': (res_feed - res_dao) / 100.0,
        'ASP':   f['ASP'],
    }

    mw_dict = {
        'SAT':   MW_SAT,
        'ARO_L': MW_ARO_L,
        'ARO_H': MW_ARO_H,
        'RES_L': MW_RES_L,
        'RES_H': MW_RES_H,
        'ASP':   MW_ASP,
    }

    # Step 4: PC-SAFT parameters (Panuganti correlations — MW-based, not SG)
    pure_params = {
        'C3':    LIGHT_PARAMS['C3'],
        'SAT':   calc_saturates_params(MW_SAT),
        'ARO_L': calc_ar_params(MW_ARO_L, gamma_ARO_L),
        'ARO_H': calc_ar_params(MW_ARO_H, gamma_ARO_H),
        'RES_L': calc_ar_params(MW_RES_L, gamma_RES_L),
        'RES_H': calc_ar_params(MW_RES_H, gamma_RES_H),
        'ASP':   calc_asphaltene_params(MW_ASP),
    }

    # Step 5: Hypothetical component properties for Aspen (Tb + SG)
    # Tb via Riazi-Daubert; SG from override dict or default correlation.
    gamma_map = {
        'SAT': gamma_SAT, 'ARO_L': gamma_ARO_L, 'ARO_H': gamma_ARO_H,
        'RES_L': gamma_RES_L, 'RES_H': gamma_RES_H, 'ASP': None,
    }
    hypo_props = {}
    sg_dict = {}
    for comp in ['SAT', 'ARO_L', 'ARO_H', 'RES_L', 'RES_H', 'ASP']:
        sg_user = sg_override.get(comp)
        Tb_C, SG = estimate_Tb_SG(mw_dict[comp], gamma_map[comp], SG_override=sg_user)
        hypo_props[comp] = {'MW': mw_dict[comp], 'Tb_C': Tb_C, 'SG': SG}
        sg_dict[comp] = SG

    # Step 6: BIP matrix
    bip_matrix = build_bip_matrix_7comp()

    # Step 7: Bulk MW and SG verification
    computed_MW, mw_error_pct = verify_bulk_mw(feed_fracs, mw_dict, vtb_MW)
    computed_SG, sg_error_pct = verify_bulk_sg(feed_fracs, sg_dict, vtb_SG)

    return {
        'mass_balance':    balance,
        'split_fractions': {'f_ARO_L': f_aro_L, 'f_RES_L': f_res_L},
        'mw_dict':         mw_dict,
        'sg_dict':         sg_dict,
        'pure_params':     pure_params,
        'feed_fractions':  feed_fracs,
        'hypo_props':      hypo_props,
        'bip_matrix':      bip_matrix,
        'bulk_mw': {
            'computed':   computed_MW,
            'target':     vtb_MW,
            'error_pct':  mw_error_pct,
        },
        'bulk_sg': {
            'computed':   computed_SG,
            'target':     vtb_SG,
            'error_pct':  sg_error_pct,
        },
        'gamma_map': gamma_map,
    }

def kij_sensitivity_table():
    """
    Generate a table showing expected behavior for different kij values.
    This helps the user iterate in Aspen Plus.
    """
    print("\n" + "=" * 70)
    print("kij SENSITIVITY GUIDE (for Aspen Plus iteration)")
    print("=" * 70)
    print("""
    kij(C3-X)   Effect on component X
    ---------   ---------------------
     0.015      More rejection than baseline (X less soluble in C3)
     0.010      Panuganti baseline (Table 7)
     0.005      Slight increase in X solubility in C3
     0.000      Moderate increase — cross energy at geometric mean
    -0.005      Significant increase in X partitioning to DAO
    -0.010      Strong shift — substantial X in DAO
    -0.015      Very strong — use with caution (may over-dissolve)

    Physical meaning of negative kij:
    ε_ij = sqrt(ε_i × ε_j) × (1 - kij)
    Negative kij → ε_ij LARGER than geometric mean
    → C3 and X attract each other more than predicted
    → More X dissolves in the C3-rich DAO phase

    This is physically reasonable for pseudo-components because:
    The "ARO" and "RES" fractions contain a DISTRIBUTION of molecules.
    Some are propane-soluble, some are not. The effective kij for the
    mixture is lower than for any individual heavy aromatic.

    TUNING PROCEDURE in Aspen Plus:
    1. Start with estimated kij values from this framework
    2. Run the 4-stage extractor
    3. Compare DAO SARA with measured values
    4. If ARO in DAO too low: decrease kij(C3-ARO) by 0.002
    5. If RES in DAO too low: decrease kij(C3-RES) by 0.002
    6. Repeat until DAO composition matches within ±2%
    7. Typically converges in 3-5 iterations
    """)


# ====================================================================
# MAIN EXECUTION
# ====================================================================

if __name__ == "__main__":

    print("=" * 70)
    print("PDA UNIT — PC-SAFT PARAMETER FRAMEWORK")
    print("=" * 70)

    # ---- INPUT: Feed SARA (average of 15/12/25 and 16/12/25 samples) ----
    feed = SARAComposition(
        sat=6.85,
        aro=43.15,
        res=33.40,
        asp=16.60,
    )

    # ---- INPUT: DAO SARA (average of two samples) ----
    dao = SARAComposition(
        sat=43.2,   # (41.5 + 44.9) / 2
        aro=23.7,   # (22.5 + 24.9) / 2
        res=33.1,   # (36.0 + 30.2) / 2
        asp=0.0,
    )

    # ---- INPUT: VTB properties ----
    vtb_MW = 728.9

    # ---- GENERATE PARAMETERS ----
    result = generate_aspen_parameters(
        feed_sara=feed,
        dao_sara=dao,
        vtb_MW=vtb_MW,
        MW_SAT=400,
        MW_ARO=590,     # will be verified against harmonic mean
        MW_RES=900,
        MW_ASP=1700,
        gamma_ARO=0.30,  # Panuganti: A+R correlation
        gamma_RES=0.50,  # Panuganti: A+R correlation (more aromatic)
    )

    kij_sensitivity_table()

    # ---- ALTERNATIVE CRUDE EXAMPLE ----
    print("\n" + "=" * 70)
    print("EXAMPLE: Different crude (hypothetical Kuwait Heavy)")
    print("=" * 70)

    feed_kh = SARAComposition(sat=8.0, aro=38.0, res=30.0, asp=24.0)
    dao_kh = SARAComposition(sat=50.0, aro=20.0, res=30.0, asp=0.0)

    result_kh = generate_aspen_parameters(
        feed_sara=feed_kh,
        dao_sara=dao_kh,
        vtb_MW=750,
        MW_SAT=420,
        MW_ARO=600,
        MW_RES=950,
        MW_ASP=1700,
        gamma_ARO=0.30,
        gamma_RES=0.50,
    )

