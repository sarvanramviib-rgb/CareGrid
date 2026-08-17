"""Safe, path-relative inspection and prototype transformation for CareGrid datasets."""
from pathlib import Path
from typing import Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = PROJECT_ROOT / "data"
ICU_FILES = {"features": DATA_ROOT / "icu" / "X_train_2025.csv", "outcomes": DATA_ROOT / "icu" / "y_train_2025.csv"}
HOSPITAL_FILES = {
    "staff": DATA_ROOT / "hospital" / "hospital_staff.csv",
    "patients": DATA_ROOT / "hospital" / "hospital_patients.csv",
    "service_records": DATA_ROOT / "hospital" / "hospital_service_weekly.csv",
    "schedule_records": DATA_ROOT / "hospital" / "hospital_staff_schedule.csv",
}


class DatasetLoadError(RuntimeError):
    pass


def _pandas():
    try:
        import pandas as pd
        return pd
    except ImportError as exc:
        raise DatasetLoadError("pandas is required for dataset loading; install backend requirements.") from exc


def missing_files() -> Dict[str, str]:
    paths = {**ICU_FILES, **HOSPITAL_FILES}
    return {name: str(path.relative_to(PROJECT_ROOT)) for name, path in paths.items() if not path.is_file()}


def require_files():
    missing = missing_files()
    if missing:
        listed = ", ".join(f"{name}: {path}" for name, path in missing.items())
        raise DatasetLoadError(f"Required dataset file(s) missing: {listed}")


def inspect_csv(path: Path):
    pd = _pandas()
    frame = pd.read_csv(path)
    return {
        "path": str(path.relative_to(PROJECT_ROOT)),
        "records": int(len(frame)),
        "columns": frame.columns.tolist(),
        "feature_count": int(len(frame.columns)),
        "missing_values": {key: int(value) for key, value in frame.isna().sum().items()},
        "missing_value_total": int(frame.isna().sum().sum()),
    }, frame


def load_icu_data():
    require_files()
    x_meta, features = inspect_csv(ICU_FILES["features"])
    y_meta, outcomes = inspect_csv(ICU_FILES["outcomes"])
    if "recordid" not in features.columns:
        raise DatasetLoadError("ICU features CSV must contain required column: recordid")
    if "In-hospital_death" not in outcomes.columns:
        raise DatasetLoadError("ICU outcome CSV must contain required column: In-hospital_death")
    if "recordid" in outcomes.columns:
        joined = features.merge(outcomes, on="recordid", how="inner", validate="one_to_one")
        relationship = "joined on recordid"
    else:
        if len(features) != len(outcomes):
            raise DatasetLoadError("ICU feature and outcome files have unequal rows and no outcome recordid for a safe join")
        joined = features.copy()
        joined["In-hospital_death"] = outcomes["In-hospital_death"].to_numpy()
        relationship = "row-aligned outcome labels (validated equal row count)"
    return {"features": features, "outcomes": outcomes, "joined": joined, "features_metadata": x_meta, "outcomes_metadata": y_meta, "relationship": relationship}


def dataset_summary():
    missing = missing_files()
    if missing:
        return {"available": False, "missing_files": missing, "message": "Dataset files are not yet available. Copy them to the listed project-relative paths."}
    icu = load_icu_data()
    hospital = {name: inspect_csv(path)[0] for name, path in HOSPITAL_FILES.items()}
    return {
        "available": True,
        "icu_dataset": {"records": int(len(icu["joined"])), "features": icu["features_metadata"]["feature_count"], "outcome_column": "In-hospital_death", "outcome_available": True, "join_relationship": icu["relationship"], "missing_values": icu["features_metadata"]["missing_value_total"] + icu["outcomes_metadata"]["missing_value_total"], "columns": icu["features_metadata"]["columns"], "observed_outcome_only": True},
        "hospital_dataset": {name: meta["records"] for name, meta in hospital.items()} | {"synthetic_educational": True, "files": hospital},
        "caregrid_mapping": {"patient_id": "recordid", "severity": "Not automatically mapped; candidate SAPS-I/SOFA require a documented prototype transform.", "survival_likelihood": "Not mapped from In-hospital_death; observed outcome retained separately.", "waiting_minutes": "No valid field identified; simulation-only synthetic field if needed.", "arrival_timestamp": "No suitable field assumed; simulation-only synthetic timestamp if needed."},
    }
