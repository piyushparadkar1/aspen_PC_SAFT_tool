"""
Aspen Plus stream-result parser and comparison helper.
=======================================================
Reads an Aspen stream-summary export (xlsx) and extracts component
mass flows, phase densities, stream identities, and partition fractions.

Key design points:
  - Aspen's stream labels (DAO / ASPHALT) can be swapped relative to the
    physical phase. We auto-identify streams by density so the user's
    label doesn't matter.
  - The parser is tolerant of the two formats the user actually sends:
    the xlsx has a block structure with property-name in col A, units in
    col B, and stream values in cols C..F (C3, VTBFEED, stream1, stream2).
  - Output is a clean dict that the Streamlit layer can render.
"""

from __future__ import annotations

import io
from typing import Optional, Tuple

import pandas as pd
import numpy as np


EXPECTED_COMPONENTS = ["PROPANE", "SAT", "ASP", "ARO-L", "ARO-H", "RES-L", "RES-H"]
EXPECTED_COMPONENTS_ALT = ["PROPANE", "SAT", "ARO", "RES", "ASP"]  # 4-comp fallback


def parse_aspen_stream_xlsx(file_source) -> dict:
    """
    Parse an Aspen stream-results xlsx into a structured dict.

    Parameters
    ----------
    file_source : str | file-like
        Path to xlsx or UploadedFile from Streamlit.

    Returns
    -------
    dict with keys:
        'n_components'   : 7 or 4
        'components'     : list of component names detected
        'streams'        : dict keyed by Aspen stream name (e.g. 'C3', 'VTBFEED', 'DAO', 'ASPHALT')
                           Each stream dict has:
                               'T_C', 'P_bar', 'mass_density_g_cc', 'avg_MW',
                               'total_mass_flow_kg_hr',
                               'mass_flows': { component -> kg/h },
                               'mass_fracs': { component -> - }
        'phase_identity' : dict keyed by stream name → 'propane_rich' | 'oil_rich' | 'feed' | 'solvent'
        'warnings'       : list of sanity-check strings
    """
    df = pd.read_excel(file_source, sheet_name=0, header=None)

    # Row 0 has stream labels in cols 2..N. Find them.
    header_row = df.iloc[0].tolist()
    # Cols 0='(blank)', 1='Units', 2..N = stream names
    stream_names = []
    stream_cols = []
    for c in range(2, len(header_row)):
        v = header_row[c]
        if isinstance(v, str) and v.strip():
            stream_names.append(v.strip())
            stream_cols.append(c)
    if not stream_names:
        raise ValueError("Could not find stream names in row 0 (cols 2+).")

    # Build property index: col 0 = property name, col 1 = units
    # We care about a specific set of rows.
    def find_row(property_name: str, section: Optional[str] = None,
                 after_row: int = 0) -> Optional[int]:
        """Return 0-indexed row number matching the property name (first
        occurrence after `after_row`). If section is given, require that
        a section header appears between start and the found row."""
        section_seen = (section is None)
        for r in range(after_row, len(df)):
            v = df.iat[r, 0]
            if section is not None and isinstance(v, str):
                if v.strip() == section:
                    section_seen = True
                    continue
            if not section_seen:
                continue
            if isinstance(v, str) and v.strip() == property_name:
                return r
        return None

    # Locate property rows (first occurrence — "Liquid Phase" repeats are for L2)
    r_temp = find_row("Temperature")
    r_pres = find_row("Pressure")
    r_density = find_row("Mass Density")
    r_avgmw = find_row("Average MW")
    r_totalmass = find_row("Mass Flows")
    r_mole_flows = find_row("Mole Flows")
    # "Mass Fractions" appears AFTER "Mass Flows" in the file.
    # Find mass fractions section start
    r_mass_fracs = find_row("Mass Fractions", after_row=(r_totalmass or 0) + 1)

    if any(x is None for x in [r_temp, r_pres, r_density, r_totalmass, r_mass_fracs]):
        raise ValueError(
            "xlsx does not look like an Aspen stream export. Missing one of: "
            "Temperature, Pressure, Mass Density, Mass Flows, Mass Fractions rows."
        )

    # Component rows follow Mass Flows header. They are the rows between
    # r_totalmass and the next non-component row.
    # Easiest: the components are the named rows after r_totalmass that appear
    # in col A. We know expected names.
    def component_rows(after_row: int) -> dict:
        """Return {component_name: row_index} for rows immediately after after_row."""
        out = {}
        for r in range(after_row + 1, len(df)):
            v = df.iat[r, 0]
            if not isinstance(v, str):
                continue
            name = v.strip()
            if name in EXPECTED_COMPONENTS or name in EXPECTED_COMPONENTS_ALT:
                out[name] = r
            else:
                # Stop when we hit a non-component row (e.g. "Mole Fractions")
                # but tolerate blank rows
                if name and not name.startswith("  "):
                    break
        return out

    mf_rows = component_rows(r_totalmass)
    fr_rows = component_rows(r_mass_fracs)

    # Detect n_components
    components = list(mf_rows.keys())
    n_components = len(components)

    warnings = []
    if n_components == 7:
        expected = set(EXPECTED_COMPONENTS)
        missing = expected - set(components)
        if missing:
            warnings.append(f"Expected 7-component, missing: {sorted(missing)}")
    elif n_components == 5:
        warnings.append("Detected 5 components — this looks like a 4-component SARA model (SAT, ARO, RES, ASP + PROPANE).")
    else:
        warnings.append(f"Unexpected component count: {n_components}")

    # Extract per-stream data
    streams = {}
    for sname, col in zip(stream_names, stream_cols):
        def val(row):
            v = df.iat[row, col]
            try:
                return float(v)
            except Exception:
                return None

        mass_flows = {}
        for comp, row in mf_rows.items():
            v = val(row)
            mass_flows[comp] = v if v is not None else 0.0
        mass_fracs = {}
        for comp, row in fr_rows.items():
            v = val(row)
            mass_fracs[comp] = v if v is not None else 0.0

        streams[sname] = {
            'T_C':                    val(r_temp),
            'P_bar':                  val(r_pres),
            'mass_density_g_cc':      val(r_density),
            'avg_MW':                 val(r_avgmw),
            'total_mass_flow_kg_hr':  val(r_totalmass),
            'mass_flows':             mass_flows,
            'mass_fracs':             mass_fracs,
        }

    # Phase identification by density + composition
    # The key distinguishing rule: the *inlet* solvent stream has PROPANE
    # mole fraction = 1.0000 exactly, while a propane-rich *outlet* has
    # <1.0 (because dissolved oil reduces it). We use mole fractions for
    # this (not mass), which requires parsing the 'Mole Fractions' section.
    r_mole_fracs = find_row("Mole Fractions", after_row=(r_mole_flows or 0) + 1)
    mole_fracs = {}
    if r_mole_fracs is not None:
        mole_fr_rows = component_rows(r_mole_fracs)
        for sname, col in zip(stream_names, stream_cols):
            propane_r = mole_fr_rows.get('PROPANE')
            if propane_r is not None:
                try:
                    mole_fracs[sname] = float(df.iat[propane_r, col])
                except Exception:
                    mole_fracs[sname] = None

    phase_identity = {}
    for sname, s in streams.items():
        d = s['mass_density_g_cc'] or 0
        prop_mass_frac = s['mass_fracs'].get('PROPANE', 0) or 0
        prop_mole_frac = mole_fracs.get(sname)
        # Inlet solvent: mole fraction propane EXACTLY 1 (within 1e-6)
        is_inlet = (prop_mole_frac is not None and
                    abs(prop_mole_frac - 1.0) < 1e-6 and d < 0.55)
        is_feed = (prop_mass_frac < 0.01)
        if is_inlet:
            phase_identity[sname] = 'solvent'
        elif is_feed:
            phase_identity[sname] = 'feed'
        elif d < 0.60 and prop_mass_frac > 0.4:
            phase_identity[sname] = 'propane_rich'
        elif d > 0.80:
            phase_identity[sname] = 'oil_rich'
        else:
            phase_identity[sname] = 'unknown'

    # Sanity: exactly one feed, exactly one solvent, ideally one of each phase
    role_counts = {}
    for r in phase_identity.values():
        role_counts[r] = role_counts.get(r, 0) + 1
    if role_counts.get('feed', 0) != 1:
        warnings.append(f"Expected exactly 1 feed stream, got {role_counts.get('feed', 0)}.")
    if role_counts.get('solvent', 0) != 1:
        warnings.append(f"Expected exactly 1 solvent stream, got {role_counts.get('solvent', 0)}.")
    if role_counts.get('propane_rich', 0) != 1:
        warnings.append(
            f"Expected 1 propane-rich product stream, got {role_counts.get('propane_rich', 0)}. "
            "Either the extractor has not split into two liquid phases, or stream labels are unusual."
        )
    if role_counts.get('oil_rich', 0) != 1:
        warnings.append(f"Expected 1 oil-rich product stream, got {role_counts.get('oil_rich', 0)}.")

    # Label-swap detection: compare Aspen's label vs our phase identity
    for sname, phase in phase_identity.items():
        upper = sname.upper()
        if "DAO" in upper and phase == 'oil_rich':
            warnings.append(
                f"Stream labeled '{sname}' is physically OIL-RICH (density > 0.80). "
                "In PDA the DAO should be propane-rich. Check the Aspen flowsheet — "
                "outlet labels may be swapped."
            )
        if "ASPHALT" in upper and phase == 'propane_rich':
            warnings.append(
                f"Stream labeled '{sname}' is physically PROPANE-RICH. "
                "The Aspen outlet labels are swapped vs. physical identity."
            )

    return {
        'n_components':    n_components,
        'components':      components,
        'streams':         streams,
        'phase_identity':  phase_identity,
        'warnings':        warnings,
    }


def compute_partition_comparison(
    aspen_result: dict,
    predicted_split: dict,
) -> pd.DataFrame:
    """
    Build the component-level partition comparison table.

    For each oil component (SAT, ARO-L, ARO-H, RES-L, RES-H, ASP) compute:
        - Mass in feed (kg/h)
        - Mass in propane-rich (DAO) phase (kg/h)
        - Mass in oil-rich (ASPHALT) phase (kg/h)
        - Actual fraction to DAO (%)
        - Target fraction to DAO from tool mass balance (%)
        - Gap (percentage points)

    Parameters
    ----------
    aspen_result : dict returned by parse_aspen_stream_xlsx
    predicted_split : dict with keys 'f_ARO_L' and 'f_RES_L' (mass balance
        split fractions from the 7-component tool). Can be None if Tab 3
        has not been run yet — then target column will be NaN.

    Returns
    -------
    pandas DataFrame sorted by component.
    """
    streams = aspen_result['streams']
    phases = aspen_result['phase_identity']

    feed_name = next((n for n, p in phases.items() if p == 'feed'), None)
    dao_name = next((n for n, p in phases.items() if p == 'propane_rich'), None)
    pitch_name = next((n for n, p in phases.items() if p == 'oil_rich'), None)

    if feed_name is None:
        raise ValueError("Could not identify feed stream.")
    feed_flows = streams[feed_name]['mass_flows']

    # Build per-component target partition. Framework assumption:
    #   SAT -> 100% DAO, ASP -> 0% DAO, ARO-H -> 0%, RES-H -> 0%,
    #   ARO-L -> 100% DAO (it is the sub-fraction that went to DAO in SARA balance),
    #   RES-L -> 100% DAO.
    # Target is therefore binary: any "light" sub-fraction is 100 % predicted
    # to go to DAO; any "heavy" sub-fraction is 0 %. Deviations vs this
    # binary target are what we want to see.
    target_map = {
        'SAT':   100.0,
        'ARO-L': 100.0,
        'ARO-H':   0.0,
        'RES-L': 100.0,
        'RES-H':   0.0,
        'ASP':     0.0,
    }

    rows = []
    for comp in [c for c in feed_flows.keys() if c != 'PROPANE']:
        feed_mass = feed_flows.get(comp, 0) or 0
        dao_mass = 0.0
        pitch_mass = 0.0
        if dao_name:
            dao_mass = streams[dao_name]['mass_flows'].get(comp, 0) or 0
        if pitch_name:
            pitch_mass = streams[pitch_name]['mass_flows'].get(comp, 0) or 0

        actual_pct_dao = (dao_mass / feed_mass * 100.0) if feed_mass > 0 else 0.0
        if predicted_split is not None:
            target_pct_dao = target_map.get(comp, np.nan)
            gap = actual_pct_dao - target_pct_dao if not pd.isna(target_pct_dao) else np.nan
        else:
            target_pct_dao = np.nan
            gap = np.nan

        rows.append({
            'Component':       comp,
            'Feed (kg/h)':     round(feed_mass, 1),
            'DAO (kg/h)':      round(dao_mass, 1),
            'Pitch (kg/h)':    round(pitch_mass, 1),
            'Actual → DAO %':  round(actual_pct_dao, 2),
            'Target → DAO %':  round(target_pct_dao, 2) if not pd.isna(target_pct_dao) else np.nan,
            'Gap (pp)':        round(gap, 2) if not pd.isna(gap) else np.nan,
        })

    df = pd.DataFrame(rows)
    order = {c: i for i, c in enumerate(['SAT', 'ARO-L', 'ARO-H', 'RES-L', 'RES-H', 'ASP',
                                          'SAT_', 'ARO', 'RES'])}
    df['_order'] = df['Component'].map(lambda x: order.get(x, 99))
    df = df.sort_values('_order').drop(columns='_order').reset_index(drop=True)
    return df


def build_diagnostic_flags(aspen_result: dict, partition_df: pd.DataFrame,
                           tool_vtb_sg: Optional[float] = None) -> list:
    """
    Generate natural-language diagnostic flags from the Aspen result.

    Returns a list of (severity, message) tuples. Severity is one of
    'error', 'warning', 'info', 'success'.
    """
    flags = []
    streams = aspen_result['streams']
    phases = aspen_result['phase_identity']

    solvent_name = next((n for n, p in phases.items() if p == 'solvent'), None)
    dao_name = next((n for n, p in phases.items() if p == 'propane_rich'), None)
    pitch_name = next((n for n, p in phases.items() if p == 'oil_rich'), None)
    feed_name = next((n for n, p in phases.items() if p == 'feed'), None)

    # 1. Propane density sanity check — catches σ_propane typos
    # We check ANY stream that is >99 mol% propane (even if phase ID
    # couldn't classify it as 'solvent' due to bad density).
    for sname, s in streams.items():
        prop_mass_frac = s['mass_fracs'].get('PROPANE', 0) or 0
        if prop_mass_frac > 0.99:
            d = s['mass_density_g_cc']
            T = s['T_C']
            if d and T is not None:
                # Propane density at 50 C, 40 bar ≈ 0.46 g/cc
                # At 82 C, 40 bar ≈ 0.39 g/cc (supercritical-ish, lower)
                expected_low, expected_high = 0.35, 0.55
                if not (expected_low <= d <= expected_high):
                    flags.append((
                        'error',
                        f"Stream '{sname}' is >99 % propane but density = {d:.3f} g/cc "
                        f"at {T:.0f} °C. Real propane at these conditions is 0.39–0.46 g/cc. "
                        f"CAUSE: σ_propane in Aspen PCES-1 is wrong. "
                        f"Correct value is 3.6180 Å — the most common typo is 3.168 (digit-swap). "
                        f"Go to Properties → Parameters → Pure Components → PCES-1 and fix PCSFTV for PROPANE."
                    ))
                else:
                    flags.append((
                        'success',
                        f"Stream '{sname}' density = {d:.3f} g/cc at {T:.0f} °C — matches real propane."
                    ))
            break  # Only report for one such stream

    # 2. Feed SG check — vs measured VTB SG
    if feed_name and tool_vtb_sg:
        d = streams[feed_name]['mass_density_g_cc']
        T = streams[feed_name]['T_C']
        if d and T is not None:
            # Rough temperature correction: SG at 80 °C ~ SG at 15 °C × 0.96
            # so feed_density_at_T ≈ tool_vtb_sg × (1 - 0.00065*(T-15))
            expected = tool_vtb_sg * (1.0 - 0.00065 * (T - 15.0))
            err_pct = abs(d - expected) / expected * 100.0
            if err_pct < 3.0:
                flags.append((
                    'success',
                    f"Feed density {d:.3f} g/cc at {T:.0f} °C matches expected "
                    f"{expected:.3f} (from VTB SG {tool_vtb_sg:.4f}) within {err_pct:.1f} %."
                ))
            else:
                flags.append((
                    'warning',
                    f"Feed density {d:.3f} g/cc at {T:.0f} °C vs expected "
                    f"{expected:.3f} — gap {err_pct:.1f} %. Check SG overrides in Tab 3."
                ))

    # 3. DAO yield check
    if dao_name and feed_name:
        oil_in_dao = sum(
            v for k, v in streams[dao_name]['mass_flows'].items() if k != 'PROPANE'
        )
        feed_total = sum(
            v for k, v in streams[feed_name]['mass_flows'].items() if k != 'PROPANE'
        )
        if feed_total > 0:
            yield_pct = oil_in_dao / feed_total * 100.0
            flags.append((
                'info',
                f"DAO yield (oil only, excluding propane): {yield_pct:.2f} % of feed."
            ))

    # 4. SAT partition check
    sat_row = partition_df[partition_df['Component'] == 'SAT']
    if not sat_row.empty:
        actual = float(sat_row.iloc[0]['Actual → DAO %'])
        if actual < 90.0:
            flags.append((
                'warning',
                f"SAT partition to DAO is only {actual:.1f} %. The framework assumes 100 %. "
                "Either feed composition was entered wrong, or propane temperature is too low "
                "(below ~50 °C pure-paraffin miscibility boundary)."
            ))

    # 5. ASP partition check
    asp_row = partition_df[partition_df['Component'] == 'ASP']
    if not asp_row.empty:
        actual = float(asp_row.iloc[0]['Actual → DAO %'])
        if actual > 5.0:
            flags.append((
                'error',
                f"ASP carryover to DAO is {actual:.1f} % — should be 0 %. "
                "Asphaltenes are breaking through. Check kij(C3-ASP) is fixed at 0.010 "
                "and σ_ASP = 4.30, ε/k = 400 K, m = 33."
            ))

    # 6. ARO-L / RES-L gap analysis
    aro_l = partition_df[partition_df['Component'] == 'ARO-L']
    if not aro_l.empty:
        gap = float(aro_l.iloc[0]['Gap (pp)'])
        if gap < -30.0:
            flags.append((
                'warning',
                f"ARO-L under-extracted by {-gap:.0f} pp vs mass-balance target. "
                "Suggests MW_ARO_L is too high — the chain term is rejecting more ARO-L "
                "than the target split predicts. Try lowering MW_ARO_L by 30–50 g/mol."
            ))

    res_l = partition_df[partition_df['Component'] == 'RES-L']
    if not res_l.empty:
        gap = float(res_l.iloc[0]['Gap (pp)'])
        if gap < -30.0:
            flags.append((
                'warning',
                f"RES-L under-extracted by {-gap:.0f} pp vs mass-balance target. "
                "Try lowering MW_RES_L by 50–100 g/mol."
            ))

    # 7. Label swap flag (elevate the parser warning into a diagnostic)
    for w in aspen_result.get('warnings', []):
        if 'labels' in w.lower() and 'swap' in w.lower():
            flags.append(('error', w))

    return flags


def format_diagnostic_flag(sev: str, msg: str) -> Tuple[str, str]:
    """Return (icon, color_name) for display."""
    return {
        'error':   ('🔴', 'red'),
        'warning': ('🟠', 'orange'),
        'info':    ('🔵', 'blue'),
        'success': ('🟢', 'green'),
    }.get(sev, ('⚪', 'grey'))
