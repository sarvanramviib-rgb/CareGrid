"""Train the CareGrid ICU outcome model without changing the source data."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, average_precision_score, brier_score_loss,
                             confusion_matrix, f1_score, precision_score, recall_score,
                             roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.model_selection import train_test_split

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data" / "icu"
MODELS_DIR = PROJECT_ROOT / "backend" / "models"
MODEL_PATH = MODELS_DIR / "caregrid_icu_model.joblib"
METADATA_PATH = MODELS_DIR / "model_metadata.json"
RANDOM_STATE = 42


def _json_number(value):
    """Turn numpy values into JSON-compatible values while retaining unavailable metrics."""
    return None if value is None or (isinstance(value, float) and np.isnan(value)) else float(value)


def build_pipeline(numeric_columns: list[str], categorical_columns: list[str]) -> Pipeline:
    transformers = []
    if numeric_columns:
        transformers.append(("numeric", Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
        ]), numeric_columns))
    if categorical_columns:
        transformers.append(("categorical", Pipeline([
            ("imputer", SimpleImputer(strategy="most_frequent")),
            ("onehot", OneHotEncoder(handle_unknown="ignore")),
        ]), categorical_columns))

    return Pipeline([
        ("preprocessor", ColumnTransformer(transformers=transformers, remainder="drop")),
        ("model", LogisticRegression(max_iter=2000, class_weight="balanced", random_state=RANDOM_STATE)),
    ])


def _metric_or_none(metric, y_true, scores, **kwargs):
    try:
        return _json_number(metric(y_true, scores, **kwargs))
    except ValueError as exc:
        print(f"Warning: could not calculate {metric.__name__}: {exc}")
        return None


def train() -> dict:
    x_path, y_path = DATA_DIR / "X_train_2025.csv", DATA_DIR / "y_train_2025.csv"
    X = pd.read_csv(x_path)
    y_frame = pd.read_csv(y_path)
    if len(X) != len(y_frame):
        raise ValueError(f"Row count mismatch: X has {len(X)} rows; y has {len(y_frame)} rows.")
    if y_frame.shape[1] != 1:
        raise ValueError("Outcome file must contain exactly one outcome column.")

    target_column = y_frame.columns[0]
    y_raw = y_frame[target_column]
    print(f"Outcome column: {target_column}")
    print(f"Unique outcome values: {sorted(y_raw.dropna().unique().tolist())}")
    if y_raw.isna().any():
        raise ValueError("Outcome column contains missing values.")
    unique_values = set(y_raw.unique())
    if unique_values == {0, 1}:
        y = y_raw.astype(int)
    elif unique_values == {False, True}:
        y = y_raw.astype(int)
    else:
        raise ValueError(f"Outcome must be binary (0/1 or boolean); found {sorted(unique_values)}.")

    excluded_columns = [column for column in ("recordid", target_column) if column in X.columns]
    X = X.drop(columns=excluded_columns, errors="ignore")
    if X.empty:
        raise ValueError("No predictive columns remain after exclusions.")
    duplicate_rows = int(X.duplicated().sum())
    print(f"Duplicate feature rows reported (not removed): {duplicate_rows}")

    numeric_columns = X.select_dtypes(include=[np.number, "bool"]).columns.tolist()
    categorical_columns = [column for column in X.columns if column not in numeric_columns]
    print(f"Features: {len(X.columns)} ({len(numeric_columns)} numeric, {len(categorical_columns)} categorical)")
    class_distribution = {str(int(label)): int(count) for label, count in y.value_counts().sort_index().items()}
    print(f"Class distribution: {class_distribution}")

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=RANDOM_STATE
    )
    pipeline = build_pipeline(numeric_columns, categorical_columns)
    pipeline.fit(X_train, y_train)
    probabilities = pipeline.predict_proba(X_test)[:, 1]
    predictions = (probabilities >= 0.5).astype(int)

    metrics = {
        "roc_auc": _metric_or_none(roc_auc_score, y_test, probabilities),
        "pr_auc": _metric_or_none(average_precision_score, y_test, probabilities),
        "accuracy": _json_number(accuracy_score(y_test, predictions)),
        "precision": _json_number(precision_score(y_test, predictions, zero_division=0)),
        "recall": _json_number(recall_score(y_test, predictions, zero_division=0)),
        "sensitivity": _json_number(recall_score(y_test, predictions, zero_division=0)),
        "specificity": _json_number(recall_score(y_test, predictions, pos_label=0, zero_division=0)),
        "f1": _json_number(f1_score(y_test, predictions, zero_division=0)),
        "brier_score": _metric_or_none(brier_score_loss, y_test, probabilities),
    }
    probability_distribution = {
        "min": _json_number(probabilities.min()), "max": _json_number(probabilities.max()),
        "mean": _json_number(probabilities.mean()), "median": _json_number(np.median(probabilities)),
        "histogram": {"bin_edges": np.linspace(0, 1, 11).tolist(), "counts": np.histogram(probabilities, bins=np.linspace(0, 1, 11))[0].tolist()},
    }
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, MODEL_PATH)
    metadata = {
        "model_type": "LogisticRegression", "training_timestamp": datetime.now(timezone.utc).isoformat(),
        "feature_count": len(X.columns), "feature_names": X.columns.tolist(),
        "excluded_columns": excluded_columns, "target_column": target_column,
        "train_record_count": len(X_train), "test_record_count": len(X_test),
        "class_distribution": class_distribution, "positive_class_prevalence": _json_number(y.mean()),
        "metrics": metrics, "confusion_matrix": confusion_matrix(y_test, predictions).tolist(),
        "predicted_probability_distribution": probability_distribution,
        "duplicate_feature_rows_reported": duplicate_rows, "random_state": RANDOM_STATE,
        "preprocessing_description": "Numeric columns: median SimpleImputer then StandardScaler. Categorical columns: most-frequent SimpleImputer then one-hot encoding. LogisticRegression uses class_weight=balanced.",
    }
    METADATA_PATH.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print("\nCareGrid ICU model training complete")
    print(f"Train/test records: {len(X_train)}/{len(X_test)}; positive prevalence: {y.mean():.4f}")
    print("Metrics: " + ", ".join(f"{name}={value:.4f}" if value is not None else f"{name}=unavailable" for name, value in metrics.items()))
    print(f"Saved model: {MODEL_PATH}")
    print(f"Saved metadata: {METADATA_PATH}")
    return metadata


if __name__ == "__main__":
    train()
