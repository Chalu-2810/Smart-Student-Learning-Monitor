# Phase 6 ML audit (read-only)

Nothing was retrained; no training script, dataset, artifact, feature definition or hyperparameter was changed.
Evidence was produced by loading the saved artifact and re-running the data generator with its own seed.

## What exists
| Item | Finding |
|---|---|
| Risk model | `models_ml/student_risk_model.joblib` (3,057 bytes): scikit-learn 1.8.0 Pipeline(StandardScaler, LogisticRegression C=0.1, balanced class weights), 22 features. Chosen from Logistic Regression, Random Forest and Gradient Boosting. |
| Data | `data/student_risk_synthetic.csv`: 1,400 synthetic rows, 37.1% at risk. Identical to `generate()` output (verified). |
| Split | One stratified 80/20 hold-out (`random_state=42`): 1,120 train, 280 test (104 positives). Test rows are disjoint from training rows. |
| Stored metrics | recall 0.923, F1 0.893, ROC-AUC 0.975, accuracy 0.918 (`training_metrics.json`). **Reproduced exactly** from the artifact on the regenerated test split, so the hold-out is valid for this artifact. |
| Doubt classifier | `doubt_classifier.joblib`, TF-IDF + logistic regression on 48 templated texts. Not used by any route (keyword rules are used). Its only score is on 12 texts, all prefixed copies of training phrases, with heuristic labels and categories that differ from the application's. No valid evaluation exists. |
| Explainability | `services/ml/explainability.py` is a set of threshold rules on feature values. It is not model-derived and is not SHAP. |
| Dependencies | numpy 2.5.4, pandas 3.1.1, scikit-learn 1.8.0, scipy 1.18.1, joblib 1.6.0. `shap` is **not** installed. |

## Risks found
1. **Target leakage in the generator (high).** The docstring says "without target leakage", but `doubt_count`, `open_doubt_count`, `days_since_last_attempt`
   and `score_std` are sampled from N(4 + 2y, 2) (y = the label), and every other behaviour feature carries a -1.5y shift or latent ability/engagement.
   These four are also the model's top four features by coefficient and by permutation importance. The reported scores measure recovery of the simulation, not prediction.
2. **Train-serve mismatch (high).** Simulated features take values the live definitions cannot produce (e.g. `engagement_score` is capped at 1.0 live, about 5 in the simulation; `avg_doubt_difficulty` at most 3).
   Live predictions are extrapolations; on demo data most students are flagged High.
3. **Selection on the test set (medium).** The final model was ranked by test recall; there is no validation split.
4. **Uncalibrated risk bands (medium).** `class_weight="balanced"` inflates probabilities; the 0.35 / 0.65 cut-offs were never calibrated.
5. **No real labels (high).** There is no independent real-world outcome to evaluate against.

## Capability audit
| Capability | Status | Basis |
|---|---|---|
| Hold-out evaluation, confusion matrix, P/R/F1, ROC and PR curves, calibration, Brier | Implemented (synthetic, verified) | Existing dependencies; no retraining |
| Permutation importance and standardised coefficients | Implemented | scikit-learn |
| Feature distributions, data-quality diagnostics, range check | Implemented (synthetic data) | pandas / numpy |
| Model version information | Implemented | file hash and library versions |
| Drift (PSI) | Implemented, data-gated (30+ students) | numpy; reference is synthetic |
| Risk distribution | Implemented with small-group suppression | existing |
| Per-prediction SHAP | Planned | needs a new dependency and approval |
| Real-world evaluation | Planned | needs real outcome labels |
| Doubt-classifier evaluation | Unavailable | no valid split or labels |

## Proposals (not implemented; each needs separate approval)
- Fix the generator so features are caused by latent state, not by the label; retrain with a separate validation split, and report calibration (e.g. isotonic) and thresholds chosen on validation data.
- Align synthetic feature scales with the live definitions before any live use.
- Collect real, independently recorded outcomes before making any real-world accuracy claim.
- SHAP: for this linear model exact per-feature contributions (coefficient times standardised value) need no new package. The `shap` wheel is small, but its dependency chain (numba, llvmlite, ~100 MB) is heavy; alternatives are the exact linear contributions or `sklearn.inspection` tools already installed.
