"""Politiques de qualité métier par application SaaS (V31).

Une politique dit quels champs sont exigés, comment chacun se lit, quel niveau de
confiance suffit, et quels contrôles croisés doivent tenir. Elle est déclarative
(``policies.json``), validée au chargement, et ne contient aucun code exécutable.
"""
from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .values import MINOR_UNITS

FieldKind = Literal["amount", "date", "currency", "text", "identifier"]
Severity = Literal["block", "review"]
_IDENT = r"^[a-z][a-z0-9_.-]{0,63}$"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FieldRule(_Frozen):
    name: str = Field(pattern=_IDENT)
    kind: FieldKind
    required: bool = False
    # En dessous : relecture humaine obligatoire (jamais acceptation silencieuse).
    min_confidence: int = Field(default=70, ge=0, le=100)
    # Identifiants : motif que la valeur normalisée doit respecter.
    pattern: str | None = Field(default=None, max_length=200)


class SumCheck(_Frozen):
    """``total`` doit valoir exactement la somme des ``parts`` (Decimal, sans tolérance)."""

    type: Literal["sum"]
    total: str
    parts: tuple[str, ...] = Field(min_length=1)
    severity: Severity = "block"


class DateOrderCheck(_Frozen):
    """``before`` doit être antérieure ou égale à ``after``."""

    type: Literal["date_order"]
    before: str
    after: str
    severity: Severity = "block"


class DateWindowCheck(_Frozen):
    """``field`` doit tomber entre ``today - max_past_days`` et ``today + max_future_days``."""

    type: Literal["date_window"]
    field: str
    max_past_days: int | None = Field(default=None, ge=0)
    max_future_days: int | None = Field(default=None, ge=0)
    severity: Severity = "review"


class PositiveCheck(_Frozen):
    """Montant strictement positif (une valeur nulle est suspecte)."""

    type: Literal["positive"]
    field: str
    severity: Severity = "block"


Check = Annotated[SumCheck | DateOrderCheck | DateWindowCheck | PositiveCheck, Field(discriminator="type")]


class QualityPolicy(_Frozen):
    id: str = Field(pattern=_IDENT)
    app: str = Field(pattern=_IDENT)
    description: str = Field(max_length=300)
    fields: tuple[FieldRule, ...] = Field(min_length=1)
    checks: tuple[Check, ...] = ()
    currency_field: str | None = None
    allowed_currencies: frozenset[str] = frozenset(MINOR_UNITS)
    # Une valeur estimée par un modèle (origin="llm") n'est jamais certaine ; pour les
    # montants, dates et devises elle bloque, pour le texte elle impose une relecture.
    # Toujours vrai ici : la politique ne peut pas l'assouplir.
    human_validation: Literal[True] = True

    @model_validator(mode="after")
    def _coherent(self) -> QualityPolicy:
        names = [f.name for f in self.fields]
        if len(set(names)) != len(names):
            raise ValueError("champ déclaré deux fois")
        kinds = {f.name: f.kind for f in self.fields}
        if not self.allowed_currencies <= set(MINOR_UNITS):
            raise ValueError("devise autorisée non prise en charge")
        has_amount = any(f.kind == "amount" for f in self.fields)
        if has_amount and kinds.get(self.currency_field or "") != "currency":
            raise ValueError("les montants exigent un champ devise déclaré (currency_field)")

        def need(name: str, kind: str) -> None:
            if kinds.get(name) != kind:
                raise ValueError(f"contrôle sur « {name} » : champ {kind} non déclaré")

        for check in self.checks:
            if isinstance(check, SumCheck):
                for name in (check.total, *check.parts):
                    need(name, "amount")
            elif isinstance(check, DateOrderCheck):
                need(check.before, "date")
                need(check.after, "date")
            elif isinstance(check, DateWindowCheck):
                need(check.field, "date")
            else:
                need(check.field, "amount")
        return self

    def rule(self, name: str) -> FieldRule | None:
        return next((f for f in self.fields if f.name == name), None)


_POLICIES = Path(__file__).with_name("policies.json")


@cache
def load_policies(path: Path = _POLICIES) -> dict[str, QualityPolicy]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    policies = [QualityPolicy.model_validate(item) for item in raw["policies"]]
    by_id = {p.id: p for p in policies}
    if len(by_id) != len(policies):
        raise ValueError("identifiant de politique en double")
    return by_id


def get_policy(policy_id: str) -> QualityPolicy:
    try:
        return load_policies()[policy_id]
    except KeyError:
        raise KeyError(f"politique inconnue : {policy_id}") from None
