"""Traitements ML enregistres aupres du worker V04 (image ML).

    WORKER_TYPES=ml_forecast,ml_classify,ml_anomaly,ml_optimize python -m dsig_ml.handlers

Les payloads sont valides (types et bornes) avant tout calcul ; une entree
invalide part en DLQ (erreur permanente) au lieu d'etre rejouee.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from gateway.contracts import JobType
from gateway.worker import PermanentError, register
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import models
from .registry import ModelRegistry


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant: str = Field(alias="_tenant")


class ForecastIn(_Base):
    series: list[float] = Field(min_length=8, max_length=5000)
    horizon: int = Field(ge=1, le=365)
    season_length: int = Field(default=1, ge=1, le=366)


class ClassifyIn(_Base):
    rows: list[dict[str, Any]] = Field(min_length=30, max_length=20_000)
    target: str
    algorithm: Literal["logreg", "lightgbm", "xgboost"] = "logreg"
    data_origin: Literal["synthetic", "client_sample", "client_production"]


class AnomalyIn(_Base):
    rows: list[dict[str, float]] = Field(min_length=20, max_length=50_000)
    contamination: float = Field(default=0.02, gt=0, lt=0.5)


class OptimizeIn(_Base):
    costs: list[list[int]]
    capacities: list[int] = Field(min_length=1, max_length=200)
    demands: list[int] = Field(min_length=1, max_length=2000)
    time_limit_s: float = Field(default=10, gt=0, le=60)


def _parse(model: type[BaseModel], payload: dict[str, Any]):
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        raise PermanentError(f"invalid payload: {exc.error_count()} error(s)") from None


def registry() -> ModelRegistry:
    return ModelRegistry(os.getenv("ML_REGISTRY_DIR", "/data/models"),
                         Path(os.environ["ML_REGISTRY_KEY_FILE"]).read_bytes().strip())


@register(JobType.ML_FORECAST)
def handle_forecast(payload, still_wanted):
    p = _parse(ForecastIn, payload)
    try:
        return models.forecast(p.series, p.horizon, p.season_length)
    except ValueError as exc:
        raise PermanentError(str(exc)) from None


@register(JobType.ML_CLASSIFY)
def handle_classify(payload, still_wanted):
    p = _parse(ClassifyIn, payload)
    df = pd.DataFrame(p.rows)
    try:
        model, metrics = models.train_classifier(df, p.target, p.algorithm)
    except ValueError as exc:
        raise PermanentError(str(exc)) from None
    m = registry().save(p.tenant, "classifier", model, df, algorithm=p.algorithm,
                        data_origin=p.data_origin, params={"target": p.target}, metrics=metrics)
    return {"version": m.version, "metrics": m.metrics, "data_origin": m.data_origin,
            "qualified_for_business": m.qualified_for_business}


@register(JobType.ML_ANOMALY)
def handle_anomaly(payload, still_wanted):
    p = _parse(AnomalyIn, payload)
    try:
        return models.detect_anomalies(pd.DataFrame(p.rows), p.contamination)
    except ValueError as exc:
        raise PermanentError(str(exc)) from None


@register(JobType.ML_OPTIMIZE)
def handle_optimize(payload, still_wanted):
    p = _parse(OptimizeIn, payload)
    try:
        return models.assign(p.costs, p.capacities, p.demands, p.time_limit_s)
    except ValueError as exc:
        raise PermanentError(str(exc)) from None


if __name__ == "__main__":
    from gateway.worker import main

    main()
