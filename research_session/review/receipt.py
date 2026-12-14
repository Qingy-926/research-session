"""Lossless historical views and a single checked format-1 representation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from research_session.core.jsonio import canonical_json

from .schema import FORMAT, LEGACY_SCHEMAS, SCHEMA

V1, V2 = LEGACY_SCHEMAS
CONTEXT_FIELDS = {"scope", "stage", "revision", "report_contract", "plugin_version", "review_policy", "interpretation"}


def _object(data, key):
    value = data.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"receipt {key} must be an object")
    return value


def _consistent(data, key, expected):
    # Python equality alone conflates True, 1 and 1.0, including in nested pins.
    if key in data and canonical_json(data[key]) != canonical_json(expected):
        raise ValueError(f"conflicting receipt {key}")


@dataclass(frozen=True)
class Review:
    id: str
    point: int
    cycle: int
    round: int
    revision: int
    scope: str
    stage: str
    report_contract: str | None = None
    plugin_version: str | None = None
    review_policy: str | None = None
    interpretation: str | None = None
    context_extra: Mapping[str, Any] | None = None

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip() or type(self.point) is not int or self.point not in (1, 2, 3):
            raise ValueError("invalid receipt review identity")
        for key in ("revision", "cycle", "round"):
            value = getattr(self, key)
            if type(value) is not int or value < (0 if key == "round" else 1):
                raise ValueError(f"invalid receipt {key}")
        if self.context_extra is not None and (not isinstance(self.context_extra, dict)
                                                or CONTEXT_FIELDS.intersection(self.context_extra)):
            raise ValueError("invalid receipt context_extra")

    def context_dict(self):
        return {**(self.context_extra or {}), **{key: value for key, value in vars(self).items()
                                                if key in CONTEXT_FIELDS and value is not None}}


@dataclass(frozen=True)
class Lineage:
    parent: Mapping[str, Any] | None
    previous: Any


@dataclass(frozen=True)
class Receipt:
    review: Review
    lineage: Lineage
    transport: dict
    legacy: dict

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Receipt:
        if not isinstance(data, Mapping):
            raise ValueError("receipt must be an object")
        schema = data.get("schema")
        unified = schema == SCHEMA
        if not unified and schema not in LEGACY_SCHEMAS:
            raise ValueError(f"unknown receipt schema: {schema!r}")
        binding = _object(data, "binding")
        route = binding.get("route") or {}
        if not isinstance(route, dict):
            raise ValueError("invalid receipt route")
        receipt = cls._unified(data, binding, route) if unified else cls._historical(data, binding, route)
        receipt._validate_chain(binding)
        return receipt

    @classmethod
    def _historical(cls, data, binding, route):
        context = _object(data, "context") if "context" in data else {}
        extra = {k: v for k, v in context.items() if k not in CONTEXT_FIELDS}
        revision = data.get("revision", 1)
        _consistent(context, "revision", revision)
        review = Review(id=binding.get("review_id"), point=binding.get("point"), cycle=data.get("cycle", 1),
                        round=data.get("round"), revision=revision, scope=context.get("scope", "formal"),
                        stage=context.get("stage", "initial"), context_extra=extra or None,
                        **{k: context[k] for k in CONTEXT_FIELDS - {"scope", "stage", "revision"} if k in context})
        lineage = Lineage(data.get("version_parent"), data.get("previous"))
        transport = dict(sent_at=data.get("sent_at"), created_at=data.get("created_at"),
                         model=binding.get("model"), provider=route.get("provider"))
        return cls(review, lineage, transport, dict(data))

    @classmethod
    def _unified(cls, data, binding, route):
        if type(data.get("format")) is not int or data["format"] != FORMAT:
            raise ValueError("invalid receipt format")
        try:
            review = Review(**_object(data, "review"))
            lineage = Lineage(**_object(data, "lineage"))
        except TypeError as exc:
            raise ValueError("invalid receipt review or lineage") from exc
        if binding.get("review_id") != review.id or type(binding.get("point")) is not int or binding["point"] != review.point:
            raise ValueError("receipt review identity differs from binding")
        transport = _object(data, "transport")
        _consistent(transport, "model", binding.get("model"))
        _consistent(transport, "provider", route.get("provider"))
        legacy = {k: v for k, v in data.items() if k not in {"review", "lineage", "transport", "format"}}
        legacy["schema"] = V1 if review.revision == 1 else V2
        aliases = dict(context=review.context_dict(), cycle=review.cycle, round=review.round,
                       previous=lineage.previous, sent_at=transport.get("sent_at"), created_at=transport.get("created_at"))
        if review.revision > 1:
            aliases.update(revision=review.revision, version_parent=lineage.parent)
        for key, value in aliases.items():
            _consistent(data, key, value)
            if value is not None:
                legacy[key] = value
        return cls(review, lineage, transport, legacy)

    def _validate_chain(self, binding):
        revision, parent = self.review.revision, self.lineage.parent
        if self.legacy["schema"] == V1:
            if revision != 1 or parent is not None or "version" in binding or "version_parent" in self.legacy:
                raise ValueError("v1 receipt cannot have a version parent or later revision")
            _consistent(self.legacy, "revision", 1)
        else:
            if (revision < 2 or not isinstance(parent, dict) or type(parent.get("revision")) is not int
                    or parent["revision"] != revision - 1
                    or canonical_json(_object(binding, "version").get("parent")) != canonical_json(parent)):
                raise ValueError("inconsistent receipt version chain")

    def to_legacy_dict(self) -> dict:
        return dict(self.legacy)

    def to_dict(self) -> dict:
        return {**self.legacy, "schema": SCHEMA, "format": FORMAT,
                "review": {key: value for key, value in vars(self.review).items() if value is not None},
                "lineage": dict(vars(self.lineage)), "transport": dict(self.transport)}
