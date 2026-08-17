"""Safe loading and inference helpers for the trained ICU prototype model."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
MODEL_PATH = MODELS_DIR / "caregrid_icu_model.joblib"
METADATA_PATH = MODELS_DIR / "model_metadata.json"
DISCLAIMER = "Prototype ML estimate based on the supplied ICU dataset; not a clinical diagnosis or validated clinical prediction tool."


@lru_cache(maxsize=1)
def load_metadata() -> dict | None:
    if not METADATA_PATH.exists():
        return None
    return json.loads(METADATA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_model():
    return joblib.load(MODEL_PATH) if MODEL_PATH.exists() else None


def model_status() -> dict:
    metadata = load_metadata()
    if load_model() is None or metadata is None:
        return {"model_available": False, "message": "No trained model artifact is available. Run python -m backend.ml.train_model."}
    return {
        "model_available": True, "model_type": metadata["model_type"], "target": metadata["target_column"],
        "feature_count": metadata["feature_count"], "trained_at": metadata["training_timestamp"],
        "train_record_count": metadata["train_record_count"], "test_record_count": metadata["test_record_count"],
        "class_distribution": metadata["class_distribution"], "positive_class_prevalence": metadata["positive_class_prevalence"],
        "metrics": metadata["metrics"], "predicted_probability_distribution": metadata.get("predicted_probability_distribution"),
    }


def _feature_frame(records: list[dict]) -> pd.DataFrame:
    metadata = load_metadata()
    if metadata is None:
        raise RuntimeError("Model metadata is unavailable.")
    features = metadata["feature_names"]
    # Reindex deliberately permits absent values: the fitted pipeline imputes them.
    frame = pd.DataFrame(records).reindex(columns=features)
    frame = frame.where(frame.ne(""), np.nan)
    # JSON/form clients commonly serialize CSV blanks as strings. Convert values for
    # fitted numeric transformers so those blanks remain missing, not invalid text.
    preprocessor = load_model().named_steps["preprocessor"]
    numeric_columns = next((columns for name, _, columns in preprocessor.transformers_
                            if name == "numeric"), [])
    for column in numeric_columns:
        if column in frame:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame


def predict_icu_outcome(features: dict) -> float:
    """Return model-estimated death risk; this does not allocate an ICU bed."""
    model = load_model()
    if model is None:
        raise RuntimeError("No trained ICU model is available.")
    return float(model.predict_proba(_feature_frame([features]))[0, 1])


def predict_batch(records: list[dict]) -> list[float]:
    model = load_model()
    if model is None:
        raise RuntimeError("No trained ICU model is available.")
    return [float(value) for value in model.predict_proba(_feature_frame(records))[:, 1]]


def feature_importance() -> dict:
    model = load_model()
    metadata = load_metadata()
    if model is None or metadata is None:
        raise RuntimeError("No trained ICU model is available.")
    preprocessor = model.named_steps["preprocessor"]
    names = preprocessor.get_feature_names_out().tolist()
    coefficients = model.named_steps["model"].coef_[0]
    values = [{"feature": name, "coefficient": float(coefficient)} for name, coefficient in zip(names, coefficients)]
    return {"model_type": metadata["model_type"], "label": "Model coefficients — not clinical causal effects.",
            "top_positive": sorted(values, key=lambda value: value["coefficient"], reverse=True)[:10],
            "top_negative": sorted(values, key=lambda value: value["coefficient"])[:10]}
