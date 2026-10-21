"""Bot configuration: defaults here, overridden by a TOML file (see config.example.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path


@dataclass
class ScanConfig:
    max_pages: int = 20
    min_volume_24h: int = 500
    max_spread_cents: int = 4
    min_hours_to_close: float = 1.0
    max_days_to_close: float = 30.0
    exclude_ticker_prefixes: list[str] = field(default_factory=lambda: ["KXMVE"])


@dataclass
class StrategyConfig:
    min_edge: float = 0.03
    kelly_multiplier: float = 0.25
    fee_rate: float = 0.07
    estimates_file: str = "estimates.json"
    use_longshot_bias: bool = True
    longshot_threshold: float = 0.10
    longshot_shrink: float = 0.35


@dataclass
class RiskConfig:
    floor: float = 600.0
    daily_loss_limit: float = 100.0
    max_trade_fraction: float = 0.05
    max_event_fraction: float = 0.10
    max_total_exposure_fraction: float = 0.60
    max_open_positions: int = 20
    max_orders_per_cycle: int = 5


@dataclass
class Config:
    mode: str = "paper"
    env: str = "prod"
    live_trading_enabled: bool = False
    starting_bankroll: float = 1000.0
    data_dir: str = "data"
    scan: ScanConfig = field(default_factory=ScanConfig)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)

    @classmethod
    def load(cls, path: str | Path | None) -> "Config":
        cfg = cls()
        if path and Path(path).exists():
            with open(path, "rb") as f:
                raw = tomllib.load(f)
            sections = {"scan": cfg.scan, "strategy": cfg.strategy, "risk": cfg.risk}
            for key, value in raw.items():
                if key in sections:
                    _apply(sections[key], value, key)
                else:
                    _apply(cfg, {key: value}, "top level")
        if cfg.mode not in ("paper", "live"):
            raise ValueError(f"mode must be 'paper' or 'live', got {cfg.mode!r}")
        return cfg


def _apply(target, values: dict, where: str) -> None:
    known = {f.name for f in fields(target)}
    for key, value in values.items():
        if key not in known:
            raise ValueError(f"Unknown config key {key!r} in {where}")
        setattr(target, key, value)
