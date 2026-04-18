# PDA PC-SAFT Calibration Tool

A Streamlit web application for calibrating 7-component PC-SAFT thermodynamic parameters for industrial Propane Deasphalting (PDA) units, for direct use in Aspen Plus simulations.

---

## What It Does

Propane Deasphalting (PDA) separates vacuum residue (VTB) into deasphalted oil (DAO) and asphalt using liquid propane as solvent. Accurate Aspen Plus simulation requires thermodynamic parameters tuned to the actual VTB composition for each operating period.

This tool:
1. Reads SARA analysis data (Saturates, Aromatics, Resins, Asphaltenes) for the VTB feed and DAO product
2. Decomposes the VTB into 7 PC-SAFT pseudo-components via mass balance
3. Computes PC-SAFT parameters (m, σ, ε/k) using the Panuganti (2012) correlations
4. Outputs parameters ready to paste into Aspen Plus PC-SAFT property environment
5. Compares Aspen simulation results against plant DAO yield targets

---

## Seven-Component Model

| Component | Description                        | Phase destination |
|-----------|------------------------------------|-------------------|
| **C3**    | Liquid propane (pure solvent)      | —                 |
| **SAT**   | Saturates (paraffins + naphthenes) | → DAO             |
| **ARO-L** | Light aromatics                    | → DAO             |
| **ARO-H** | Heavy aromatics                    | → Asphalt         |
| **RES-L** | Light resins                       | → DAO             |
| **RES-H** | Heavy resins                       | → Asphalt         |
| **ASP**   | Asphaltenes (C7-insoluble)         | → Asphalt         |

The light/heavy sub-fraction split is computed from the mass balance between feed SARA and DAO SARA — it is not a user input.

---

## App Tabs

| Tab | Name | Purpose |
|-----|------|---------|
| 1 | Data Overview | Summary of loaded SARA data and extractor conditions |
| 2 | Calibration Point | Select a date, set DAO IBP reliability flag |
| 3 | Calculator | Set MW tuning knobs, view PC-SAFT parameters and closure checks |
| 4 | Aspen Tables | Export PC-SAFT params, BIPs, hypo properties, stream composition |
| 5 | History & Drift | Trend plots of calibration parameters over time |
| 6 | Aspen Results | Upload Aspen output, compare DAO yield vs. plant target |
| 7 | Sensitivity | MW sensitivity analysis |
| 8 | Help | Full in-app documentation (11 sections) |
| 9 | Input Data | Download data templates |

---

## Calibration Workflow

```
1. Upload SARA data (feed + DAO for each date)
2. Select calibration date (Tab 2)
3. Set bulk VTB MW and SG in sidebar
4. Set MW tuning knobs: MW_ARO-L and MW_RES-L (Tab 3)
5. Auto-computed PC-SAFT parameters appear (Tab 3)
6. Check bulk MW and SG closure errors (target: < 0.5%)
7. Export Aspen parameter tables (Tab 4 → Download TSV)
8. Run Aspen Plus simulation
9. Upload Aspen results (Tab 6)
10. Compare predicted DAO yield vs. plant target
11. Adjust MW_ARO-L / MW_RES-L and repeat until gap ≤ 1 wt%
```

---

## Tuning Knobs

**MW_ARO-L** and **MW_RES-L** are the two primary calibration parameters.

- Higher MW_ARO-L → more aromatics partition to DAO → higher predicted yield
- Typical starting range: MW_ARO-L = 300–600 g/mol, MW_RES-L = 400–700 g/mol
- Rule of thumb: +50 g/mol in MW_ARO-L ≈ +1 to +2 wt% in DAO yield

After changing MW_ARO-L, the heavy sub-fraction MW (MW_ARO-H) is automatically back-calculated via harmonic mean. If MW_ARO-H ≤ MW_ARO-L, the chosen value is too high for the given SARA split — reduce it.

---

## Data File Format

### Sara_analysis.xlsx
- Sheet name: `sara`
- Each row = one calibration date
- Columns: Date, VTB SARA wt%, DAO SARA wt%, DAO yield wt%
- Download the template from **Tab 9 → Input Data**

### extractor_parameters.xlsx
- Sheet name: `pda_data`
- Hourly extractor operating data (temperature, pressure, solvent flow, etc.)
- Download the template from **Tab 9 → Input Data**

> ⚠ **Do not commit your actual plant data files** (`Sara_analysis.xlsx`, `extractor_parameters.xlsx`) to this repository. They contain operational data. Use the templates to set up your own data files.

---

## PC-SAFT Parameter Sources

| Component | m, σ, ε/k source |
|-----------|-----------------|
| SAT, ARO-L/H, RES-L/H | Panuganti et al., *Fuel* 93 (2012) |
| ASP | Gonzalez et al., *Energy & Fuels* 21 (2007) — fixed: m=33, σ=4.3 Å, ε/k=400 K |
| C3 (propane) | Pure component — m=2.002, **σ=3.6180 Å**, ε/k=208.11 K |

> ⚠ **Propane σ = 3.6180 Å** (not 3.168 Å — a known typo in some Aspen built-in databases). Always verify before importing.

All C3–pseudo-component BIPs are fixed at k_ij = 0.010.

---

## Aspen Plus Export

Tab 4 generates four tables:

| Table | Content | Aspen destination |
|-------|---------|-------------------|
| 1 | PC-SAFT parameters (m, σ, ε/k) | Component specification |
| 2 | Hypothetical component properties (Tb, SG, MW) | Hypo component |
| 3 | Binary interaction parameter matrix | PC-SAFT BIPs |
| 4 | Feed stream composition (mass fractions) | Stream specification |

Download as TSV for direct paste into Aspen's tabular editors.

**Recommended Aspen settings:**
- Property method: PC-SAFT
- Operating temperature: 70–85 °C
- Operating pressure: 32–38 bar
- Feed basis: mass fractions
- C3 purity: 99.5 mol%

---

## Installation & Local Run

### Requirements
- Python 3.11
- Dependencies listed in `requirements.txt`

### Setup

```bash
git clone https://github.com/piyushparadkar1/PDA_Aspen_PC-SAFT_tool.git
cd PDA_Aspen_PC-SAFT_tool
pip install -r requirements.txt
```

### Add your data files
Copy your `Sara_analysis.xlsx` and `extractor_parameters.xlsx` into the project root (they are git-ignored). Use the templates in `templates/` as a starting point.

### Run

```bash
python -m streamlit run app.py
```

The app opens at `http://localhost:8501`.

---

## Streamlit Community Cloud Deployment

This app is deployed at: **[PDA PC-SAFT Tool on Streamlit Cloud](https://pda-aspen-pc-saft-tool.streamlit.app)** *(update this link after deployment)*

To deploy your own instance:
1. Fork this repository
2. Go to [share.streamlit.io](https://share.streamlit.io)
3. Click **New app** → select this repo → set main file to `app.py`
4. Deploy

> Note: The deployed app starts without data files. Upload your `Sara_analysis.xlsx` and `extractor_parameters.xlsx` via the sidebar file uploaders.

---

## Data Quality Notes

- **DAO IBP < 300 °C** → contaminated sample; mark as unreliable in Tab 2, exclude from trend plots
- **Bulk MW closure error > 0.5%** → adjust parent component MWs
- **Bulk SG closure** → Panuganti correlation under-predicts SG by ~0.01 (known limitation); use per-component SG overrides in Tab 3 if needed
- **Asphaltene Tb = 800 °C** → numerical convention only, not a physical measurement; asphaltenes crack before vaporising

---

## Repository Structure

```
app.py                          # Streamlit entry point
pda_pcsaft_framework.py         # Core PC-SAFT computation engine
aspen_result_parser.py          # Aspen output parser
requirements.txt
runtime.txt                     # Python 3.11
pda/
  config.py                     # Constants and defaults
  framework.py                  # Framework wrapper
  compute/
    parameters.py               # Panuganti + Gonzalez correlations
    merge.py                    # Component merging logic
    redistribution.py           # MW redistribution solver (brentq)
  data/
    sara_loader.py              # SARA xlsx loader
    extractor_loader.py         # Extractor data loader
    signature.py                # Data fingerprinting for cache
  tabs/
    overview.py                 # Tab 1
    calibration.py              # Tab 2
    calculator.py               # Tab 3
    aspen_tables.py             # Tab 4
    history.py                  # Tab 5
    aspen_results.py            # Tab 6
    sensitivity.py              # Tab 7
    help.py                     # Tab 8 — in-app documentation
    input_data.py               # Tab 9
  ui/
    formatters.py               # Table formatting helpers
    copy_buttons.py             # TSV/CSV download buttons
    warnings.py                 # Reusable warning widgets
templates/
  Sara_analysis_TEMPLATE.xlsx
  extractor_parameters_TEMPLATE.xlsx
tools/
  build_extractor_template.py
```

---

## Key References

1. Panuganti, S. R. et al. (2012). PC-SAFT characterization of crude oils and modeling of asphaltene phase behavior. *Fuel*, 93, 658–669. https://doi.org/10.1016/j.fuel.2011.09.028
2. Gonzalez, D. L. et al. (2007). Modeling study of CO₂-induced asphaltene precipitation. *Energy & Fuels*, 22(2), 757–762. https://doi.org/10.1021/ef700272d
3. Gross, J. & Sadowski, G. (2001). Perturbed-chain SAFT. *Ind. Eng. Chem. Res.*, 40(4), 1244–1260. https://doi.org/10.1021/ie0003887
4. Riazi, M. R. & Daubert, T. E. (1980). Simplify property predictions. *Hydrocarbon Processing*, 59(3), 115–116. (API 2B2.1)

---

*This tool does not contain client-specific plant names or operational data. All feed compositions and operating conditions are user-supplied.*
