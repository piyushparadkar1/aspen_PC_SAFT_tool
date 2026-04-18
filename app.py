"""
app.py — PDA PC-SAFT Calibration Tool
======================================
Thin entry point: sets page config, builds sidebar, loads data, and
dispatches to tab modules in pda/tabs/.

Run with:
    python -m streamlit run app.py
"""

import streamlit as st

from pda.config import (
    DEFAULT_SARA_PATH,
    DEFAULT_EXT_PATH,
    VTB_MW_DEFAULT,
    VTB_SG_DEFAULT,
)
from pda.data.sara_loader import load_sara, parse_sara_sheet
from pda.data.extractor_loader import load_extractor
from pda.tabs import (
    overview,
    calibration,
    calculator,
    aspen_tables,
    history,
    aspen_results,
    sensitivity,
    help,
    input_data,
)

st.set_page_config(
    page_title="PDA PC-SAFT Calibration Tool",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─────────────────────────────────────────────────────────────────────────────
# SIDEBAR
# ─────────────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("PDA PC-SAFT Tool")
    st.caption("Industrial PDA | 7-Component Model")
    st.divider()

    st.subheader("Bulk VTB Properties")
    vtb_MW = st.number_input(
        "VTB Molecular Weight (g/mol)",
        min_value=400.0, max_value=1200.0,
        value=VTB_MW_DEFAULT, step=1.0,
        help="Measured bulk VTB MW used for harmonic mean closure check.",
    )
    vtb_SG = st.number_input(
        "VTB Specific Gravity @ 15 °C",
        min_value=0.900, max_value=1.150,
        value=VTB_SG_DEFAULT, step=0.001, format="%.4f",
        help="Measured bulk VTB SG used for mass-weighted SG closure check.",
    )

    st.divider()
    st.subheader("Data Files")
    sara_upload = st.file_uploader(
        "Sara_analysis.xlsx (optional override)",
        type=["xlsx"],
        help="Upload to override the default Sara_analysis.xlsx on disk.",
    )
    ext_upload = st.file_uploader(
        "extractor_parameters.xlsx (optional override)",
        type=["xlsx"],
        help="Upload to override the default extractor file on disk. "
             "Accepts both legacy dual-extractor and generic single-column format.",
    )

    st.divider()
    if st.button("Reset caches", help="Clear all cached data and recompute from disk."):
        st.cache_data.clear()
        st.rerun()

# ─────────────────────────────────────────────────────────────────────────────
# SESSION STATE DEFAULTS
# ─────────────────────────────────────────────────────────────────────────────
if "selected_calib_idx" not in st.session_state:
    st.session_state.selected_calib_idx = 0
if "reliability" not in st.session_state:
    st.session_state.reliability = {}   # date_str -> bool
if "dao_ibp" not in st.session_state:
    st.session_state.dao_ibp = {}       # date_str -> float (IBP in degC)
if "sg_overrides" not in st.session_state:
    st.session_state.sg_overrides = {}  # comp -> float
if "last_result" not in st.session_state:
    st.session_state.last_result = None
if "last_cp" not in st.session_state:
    st.session_state.last_cp = None
if "last_vtb_mw" not in st.session_state:
    st.session_state.last_vtb_mw = VTB_MW_DEFAULT
if "last_vtb_sg" not in st.session_state:
    st.session_state.last_vtb_sg = VTB_SG_DEFAULT
if "last_sig" not in st.session_state:
    st.session_state.last_sig = None
if "aspen_runs" not in st.session_state:
    st.session_state.aspen_runs = []    # list of run dicts

# ─────────────────────────────────────────────────────────────────────────────
# LOAD DATA — defensive init prevents NameError in tabs
# ─────────────────────────────────────────────────────────────────────────────

# Decorated with st.cache_data here (not in loader module) so the loader
# module is importable and testable outside Streamlit context.
@st.cache_data(show_spinner="Loading SARA data...", max_entries=4)
def _cached_load_sara(file_source):
    return load_sara(file_source)


@st.cache_data(show_spinner="Loading extractor data...", max_entries=4)
def _cached_load_extractor(file_source):
    return load_extractor(file_source)


# SARA
vr_table, calib_points = __import__("pandas").DataFrame(), []
sara_err = None
try:
    sara_src = sara_upload if sara_upload else DEFAULT_SARA_PATH
    df_sara_raw = _cached_load_sara(sara_src)
    vr_table, calib_points = parse_sara_sheet(df_sara_raw)
except Exception as e:
    sara_err = str(e)

# Extractor
df_ext, ext_err = None, None
try:
    ext_src = ext_upload if ext_upload else DEFAULT_EXT_PATH
    df_ext = _cached_load_extractor(ext_src)
except Exception as e:
    ext_err = str(e)

# ─────────────────────────────────────────────────────────────────────────────
# CONTEXT DICT passed to every tab
# ─────────────────────────────────────────────────────────────────────────────
ctx = {
    "vr_table":     vr_table,
    "calib_points": calib_points,
    "df_ext":       df_ext,
    "vtb_MW":       vtb_MW,
    "vtb_SG":       vtb_SG,
    "sara_err":     sara_err,
    "ext_err":      ext_err,
}

# ─────────────────────────────────────────────────────────────────────────────
# TABS
# ─────────────────────────────────────────────────────────────────────────────
t1, t2, t3, t4, t5, t6, t7, t8, t9 = st.tabs([
    "Data Overview",
    "Calibration Point",
    "Calculator",
    "Aspen Tables",
    "History & Drift",
    "Aspen Results",
    "Sensitivity",
    "Help",
    "Input Data",
])

with t1: overview.render(ctx)
with t2: calibration.render(ctx)
with t3: calculator.render(ctx)
with t4: aspen_tables.render(ctx)
with t5: history.render(ctx)
with t6: aspen_results.render(ctx)
with t7: sensitivity.render(ctx)
with t8: help.render(ctx)
with t9: input_data.render(ctx)

# ─────────────────────────────────────────────────────────────────────────────
# FOOTER
# ─────────────────────────────────────────────────────────────────────────────
st.divider()
st.caption(
    "PDA PC-SAFT Calibration Tool | 7-component model "
    "(C3, SAT, ARO-L, ARO-H, RES-L, RES-H, ASP) | "
    "Panuganti et al. Fuel 93 (2012) · Riazi & Daubert (1980) · "
    "Gonzalez et al. E&F 21 (2007)"
)
