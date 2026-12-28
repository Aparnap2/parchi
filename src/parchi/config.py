"""Configuration loading for parchi.

Business configuration (units, tax policy, roles, export column maps, runtime
provider settings) lives in versioned YAML files under ``configs/``.
Credentials and environment-specific values come from environment variables
(optionally via a local ``.env``) and are never committed.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

from parchi.domain.landed_cost_anomaly import AnomalyThresholds

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Environment-backed application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = (
        "postgresql+psycopg://parchi_app:parchi_app_local_password@127.0.0.1:55432/parchi"
    )
    admin_database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:55432/parchi"
    test_database_url: str = (
        "postgresql+psycopg://parchi_app:parchi_app_test_pw@127.0.0.1:55432/parchi_test"
    )
    test_admin_database_url: str = (
        "postgresql+psycopg://postgres:postgres@127.0.0.1:55432/parchi_test"
    )

    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    telegram_bot_id: int = 0
    telegram_api_base_url: str = "https://api.telegram.org"

    sarvam_api_key: str = ""
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_llm_endpoint: str = "/v1/chat/completions"
    sarvam_llm_model: str = "sarvam-105b"
    provider_mode: str = "recorded"
    mockoon_base_url: str = "http://localhost:3100"
    sarvam_llm_input_paise_per_1k_tokens: int = 0
    sarvam_llm_output_paise_per_1k_tokens: int = 0
    sarvam_ocr_extract_paise_per_document: int = 0
    sarvam_ocr_parse_paise_per_document: int = 0
    sarvam_stt_paise_per_minute: int = 0

    storage_root: Path = Path("./var/media")
    configs_dir: Path = Path("./configs")
    fixtures_dir: Path = Path("./replay/fixtures")
    recorded_provider_dir: Path = Path("./mocks/recorded")

    default_timezone: str = "Asia/Kolkata"
    business_day_cutoff: str = "03:00"
    max_upload_bytes: int = 20 * 1024 * 1024
    telegram_callback_max_bytes: int = 64
    db_echo: bool = False

    @property
    def is_test(self) -> bool:
        return self.app_env.lower() in {"test", "ci"}

    @property
    def live_providers(self) -> bool:
        return self.provider_mode.lower() == "live"


def get_settings() -> Settings:
    """Return settings loaded from the environment (cached per process)."""
    return _cached_settings()


@lru_cache(maxsize=1)
def _cached_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    """Clear the settings cache (used by tests)."""
    _cached_settings.cache_clear()


def resolve_path(path: Path) -> Path:
    """Resolve a possibly-relative path against the project root."""
    if path.is_absolute():
        return path
    return (PROJECT_ROOT / path).resolve()


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"YAML configuration at {path} must be a mapping")
    return cast(dict[str, Any], data)


def load_yaml_config(name: str, configs_dir: Path | None = None) -> dict[str, Any]:
    """Load a versioned YAML config file from ``configs_dir``."""
    base = resolve_path(configs_dir or get_settings().configs_dir)
    path = base / name
    if not path.exists() and name == "settings.yaml":
        path = base / "settings.example.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    return _read_yaml(path)


# --------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class UnitDef:
    name: str
    canonical: str | None
    factor: Decimal
    pack_resolved: bool = False
    dimension: str | None = None


class UnitsRegistry:
    """Explicit, auditable unit conversion registry."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.version: int = int(data.get("version", 1))
        self.canonical_units: dict[str, dict[str, str]] = cast(
            dict[str, dict[str, str]], data.get("canonical_units", {})
        )
        self.units: dict[str, UnitDef] = {}
        for name, raw in cast(dict[str, dict[str, Any]], data.get("units", {})).items():
            canonical = raw.get("canonical")
            factor_raw = raw.get("factor", "1")
            self.units[name.lower()] = UnitDef(
                name=name.lower(),
                canonical=str(canonical) if canonical is not None else None,
                factor=Decimal(str(factor_raw)),
                pack_resolved=bool(raw.get("pack_resolved", False)),
                dimension=self.canonical_units.get(str(canonical), {}).get("dimension")
                if canonical
                else None,
            )
        self.synonyms: dict[str, str] = {}
        for canonical_unit, synonyms in cast(
            dict[str, list[str]], data.get("unit_synonyms", {})
        ).items():
            target = canonical_unit.lower()
            self.synonyms[target] = target
            for synonym in synonyms:
                self.synonyms[synonym.lower()] = target
        for name in self.units:
            self.synonyms.setdefault(name, name)
        self.kitchen_terms: tuple[str, ...] = tuple(
            str(term).lower() for term in cast(list[str], data.get("kitchen_terms", []))
        )
        self._validate_factors()

    def _validate_factors(self) -> None:
        for unit in self.units.values():
            if unit.pack_resolved:
                continue
            if unit.canonical is None:
                raise ValueError(f"Unit {unit.name} has no canonical target")
            if unit.factor <= 0:
                raise ValueError(f"Unit {unit.name} must have a positive factor")

    def normalize(self, unit: str) -> str:
        key = unit.strip().lower().rstrip(".")
        if key in self.synonyms:
            return self.synonyms[key]
        return key

    def get(self, unit: str) -> UnitDef:
        key = self.normalize(unit)
        if key not in self.units:
            raise UnknownUnitError(f"Unknown unit: {unit!r}")
        return self.units[key]

    def is_known(self, unit: str) -> bool:
        return self.normalize(unit) in self.units

    def is_pack_unit(self, unit: str) -> bool:
        return self.get(unit).pack_resolved

    def canonical_unit_for(self, unit: str) -> str:
        definition = self.get(unit)
        if definition.pack_resolved or definition.canonical is None:
            raise UnknownUnitError(
                f"Unit {unit!r} is pack-resolved and cannot be converted without a pack"
            )
        return definition.canonical

    def factor_for(self, unit: str) -> Decimal:
        definition = self.get(unit)
        if definition.pack_resolved:
            raise UnknownUnitError(f"Unit {unit!r} requires an explicit SKU pack conversion")
        return definition.factor


class UnknownUnitError(ValueError):
    """Raised when a unit is unknown or requires an explicit pack definition."""


@lru_cache(maxsize=4)
def get_units_registry(configs_dir: str | None = None) -> UnitsRegistry:
    return UnitsRegistry(load_yaml_config("units.yaml", Path(configs_dir) if configs_dir else None))


# --------------------------------------------------------------------------
# Tax / ITC
# --------------------------------------------------------------------------


ITC_STATUSES = ("eligible", "ineligible", "partial", "unknown")


@dataclass(frozen=True)
class TaxProfile:
    name: str
    description: str
    output_gst_rate_bps: int
    itc_recovery_fraction_bps: dict[str, int]


class TaxRegistry:
    """CA-configured GST/ITC policy registry."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.version: int = int(data.get("version", 1))
        self.default_profile: str = str(data.get("default_profile", "restaurant_5_no_itc"))
        self.profiles: dict[str, TaxProfile] = {}
        for name, raw in cast(dict[str, dict[str, Any]], data.get("profiles", {})).items():
            recovery = {
                str(k): int(v)
                for k, v in cast(
                    dict[str, Any],
                    raw.get(
                        "itc_recovery_fraction_bps",
                        data.get("itc_recovery_fraction_bps", {}),
                    ),
                ).items()
            }
            self.profiles[name] = TaxProfile(
                name=name,
                description=str(raw.get("description", "")),
                output_gst_rate_bps=int(raw.get("output_gst_rate_bps", 500)),
                itc_recovery_fraction_bps=recovery,
            )
        self.claim_conditions: dict[str, Any] = cast(
            dict[str, Any], data.get("claim_conditions", {})
        )

    def profile(self, name: str | None) -> TaxProfile:
        profile_name = name or self.default_profile
        if profile_name not in self.profiles:
            raise UnknownTaxProfileError(f"Unknown tax profile: {profile_name!r}")
        return self.profiles[profile_name]

    def recovery_fraction_bps(self, itc_status: str, profile_name: str | None = None) -> int:
        if itc_status not in ITC_STATUSES:
            raise InvalidItcStatusError(f"Unknown ITC status: {itc_status!r}")
        profile = self.profile(profile_name)
        return profile.itc_recovery_fraction_bps.get(itc_status, 0)


class UnknownTaxProfileError(ValueError):
    pass


class InvalidItcStatusError(ValueError):
    pass


@lru_cache(maxsize=4)
def get_tax_registry(configs_dir: str | None = None) -> TaxRegistry:
    return TaxRegistry(
        load_yaml_config("tax_profiles.yaml", Path(configs_dir) if configs_dir else None)
    )


# --------------------------------------------------------------------------
# Roles
# --------------------------------------------------------------------------


class RolesRegistry:
    def __init__(self, data: dict[str, Any]) -> None:
        self.version: int = int(data.get("version", 1))
        self.roles: dict[str, set[str]] = {}
        self.labels: dict[str, str] = {}
        for role, raw in cast(dict[str, dict[str, Any]], data.get("roles", {})).items():
            self.roles[role] = {str(p) for p in cast(list[str], raw.get("permissions", []))}
            self.labels[role] = str(raw.get("label", role))

    def has_permission(self, role: str, permission: str) -> bool:
        return permission in self.roles.get(role, set())

    def all_permissions(self) -> set[str]:
        return set().union(*self.roles.values()) if self.roles else set()


@lru_cache(maxsize=4)
def get_roles_registry(configs_dir: str | None = None) -> RolesRegistry:
    return RolesRegistry(load_yaml_config("roles.yaml", Path(configs_dir) if configs_dir else None))


# --------------------------------------------------------------------------
# Landed-cost anomaly thresholds
# --------------------------------------------------------------------------


def _thresholds_from_mapping(
    raw: dict[str, Any], base: AnomalyThresholds | None = None
) -> AnomalyThresholds:
    default = base or AnomalyThresholds()
    absolute_raw = raw.get("absolute_threshold_paise", default.absolute_threshold_paise)
    absolute = int(absolute_raw) if absolute_raw is not None else None
    thresholds = AnomalyThresholds(
        percentage_threshold_bps=int(
            raw.get("percentage_threshold_bps", default.percentage_threshold_bps)
        ),
        minimum_observations=int(raw.get("minimum_observations", default.minimum_observations)),
        baseline_window=int(raw.get("baseline_window", default.baseline_window)),
        max_baseline_age_days=int(raw.get("max_baseline_age_days", default.max_baseline_age_days)),
        suspicious_low_fraction_bps=int(
            raw.get("suspicious_low_fraction_bps", default.suspicious_low_fraction_bps)
        ),
        absolute_threshold_paise=absolute,
    )
    if thresholds.percentage_threshold_bps < 0:
        raise ValueError("percentage_threshold_bps must be non-negative")
    if thresholds.minimum_observations < 1:
        raise ValueError("minimum_observations must be at least 1")
    if thresholds.baseline_window < 1:
        raise ValueError("baseline_window must be at least 1")
    if thresholds.max_baseline_age_days < 0:
        raise ValueError("max_baseline_age_days must be non-negative")
    if thresholds.suspicious_low_fraction_bps < 0:
        raise ValueError("suspicious_low_fraction_bps must be non-negative")
    if absolute is not None and absolute < 0:
        raise ValueError("absolute_threshold_paise must be non-negative")
    return thresholds


@dataclass(frozen=True)
class AnomalyConfig:
    version: int
    default: AnomalyThresholds
    sku_overrides: dict[str, AnomalyThresholds]
    baseline_version: str

    def thresholds_for(self, sku_code: str) -> AnomalyThresholds:
        return self.sku_overrides.get(sku_code.upper(), self.default)


@lru_cache(maxsize=4)
def get_anomaly_config(configs_dir: str | None = None) -> AnomalyConfig:
    data = load_yaml_config("landed_cost_anomaly.yaml", Path(configs_dir) if configs_dir else None)
    version = int(data.get("version", 1))
    default = _thresholds_from_mapping(cast(dict[str, Any], data.get("thresholds") or {}))
    overrides_raw = cast(dict[str, dict[str, Any]], data.get("sku_overrides") or {})
    overrides: dict[str, AnomalyThresholds] = {}
    for sku_code, raw in overrides_raw.items():
        overrides[str(sku_code).upper()] = _thresholds_from_mapping(raw or {}, default)
    canonical_payload = json.dumps(
        {
            "version": version,
            "thresholds": default.__dict__,
            "sku_overrides": {k: v.__dict__ for k, v in sorted(overrides.items())},
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(canonical_payload).hexdigest()[:12]
    return AnomalyConfig(
        version=version,
        default=default,
        sku_overrides=overrides,
        baseline_version=f"landed-cost-baseline-v{version}-{digest}",
    )


# --------------------------------------------------------------------------
# Runtime provider settings
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderRuntimeConfig:
    default_mode: str
    raw: dict[str, Any] = field(default_factory=dict)

    def sarvam(self) -> dict[str, Any]:
        section = self.raw.get("provider", {})
        if not isinstance(section, dict):
            return {}
        sarvam = section.get("sarvam", {})
        return cast(dict[str, Any], sarvam) if isinstance(sarvam, dict) else {}

    def pricing(self) -> dict[str, int]:
        section = self.raw.get("provider_pricing_paise", {})
        if not isinstance(section, dict):
            return {}
        return {str(k): int(v) for k, v in cast(dict[str, Any], section).items()}


@lru_cache(maxsize=4)
def get_runtime_config(configs_dir: str | None = None) -> ProviderRuntimeConfig:
    data = load_yaml_config("settings.yaml", Path(configs_dir) if configs_dir else None)
    provider = cast(dict[str, Any], data.get("provider", {}))
    return ProviderRuntimeConfig(
        default_mode=str(provider.get("default_mode", "recorded")), raw=data
    )


def get_export_profile(name: str = "default", configs_dir: Path | None = None) -> dict[str, Any]:
    base = resolve_path(configs_dir or get_settings().configs_dir)
    path = base / "export_profiles" / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Export profile not found: {path}")
    return _read_yaml(path)
