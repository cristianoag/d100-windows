"""Configuration loading for the D100 backend.

Settings come from (lowest to highest precedence):

1. Built-in defaults (see :class:`Config`).
2. ``config.toml`` in the per-user config directory
   (``%APPDATA%\\d100-windows\\config.toml``) or a path given with ``--config``.
3. ``D100_*`` environment variables.
4. Command line options.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from .escpos import FORM_FEEDS, EscPosSettings
from .protocol import ProtocolSettings

CONFIG_FILENAME = "config.toml"
APP_DIR_NAME = "d100-windows"


def default_config_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(base) / APP_DIR_NAME


def default_config_path() -> Path:
    return default_config_dir() / CONFIG_FILENAME


@dataclass
class PrinterConfig:
    port: str = "auto"            # "auto" or a COM port name, e.g. "COM7"
    baud: int = 115200
    width_px: int = 864           # printable dots per line
    dpi: int = 203
    # Which command language the printer speaks. Run `d100 identify` to find out.
    dialect: str = "escpos"       # "escpos" or "tiny"
    chunk_size: int = 180         # bytes written per SPP burst
    chunk_delay_ms: int = 4       # pause between bursts
    # RFCOMM needs a moment to settle after the port opens; bytes written
    # immediately can be dropped, which silently loses the job preamble.
    connect_delay_ms: int = 300
    write_timeout_s: float = 10.0
    flow_control: bool = True     # honour 0xAE pause/resume notifications
    flow_timeout_s: float = 30.0


@dataclass
class ImageConfig:
    dither: str = "floyd"         # floyd | threshold | none
    threshold: int = 128
    invert: bool = False
    rotate: int = 0               # 0 | 90 | 180 | 270
    trim_margins: bool = True
    trim_tolerance: int = 250     # pixels lighter than this count as blank
    fit: str = "width"            # width | contain | cover | fill
    align: str = "center"         # left | center | right
    valign: str = "top"           # top | center | bottom, used by fit = contain
    top_offset_dots: int = 0      # shift content down (+) or up (-) on the label
    page_height_px: int = 0       # 0 = follow the document; else pad/crop to this
    max_height_px: int = 20000    # safety limit per page
    page_gap_dots: int = 0        # extra feed inserted between pages of one job


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 9100
    max_job_bytes: int = 256 * 1024 * 1024
    idle_timeout_s: float = 60.0
    spool_dir: str = ""           # when set, every received job is saved here
    log_file: str = ""            # empty = %LOCALAPPDATA%\\d100-windows\\d100.log


def default_log_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / APP_DIR_NAME / "d100.log"


@dataclass
class Config:
    printer: PrinterConfig = field(default_factory=PrinterConfig)
    image: ImageConfig = field(default_factory=ImageConfig)
    protocol: ProtocolSettings = field(default_factory=ProtocolSettings)
    escpos: EscPosSettings = field(default_factory=EscPosSettings)
    server: ServerConfig = field(default_factory=ServerConfig)
    source: str = "<defaults>"

    def protocol_settings(self) -> ProtocolSettings:
        """Protocol settings with the printer DPI applied."""
        return replace(self.protocol, dpi=self.printer.dpi)


_SECTIONS = {
    "printer": PrinterConfig,
    "image": ImageConfig,
    "protocol": ProtocolSettings,
    "escpos": EscPosSettings,
    "server": ServerConfig,
}


def _coerce(target_type: Any, value: Any) -> Any:
    # Dataclass field types are strings here because of `from __future__ import annotations`.
    name = target_type if isinstance(target_type, str) else getattr(target_type, "__name__", "str")
    if name == "bool":
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)
    if name == "int":
        return int(value)
    if name == "float":
        return float(value)
    if name == "str":
        return str(value)
    return value


def _build_section(cls: Any, data: dict[str, Any], where: str) -> Any:
    known = {f.name: f.type for f in fields(cls)}
    kwargs: dict[str, Any] = {}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"{where}: unknown option '{key}'")
        kwargs[key] = _coerce(known[key], value)
    return cls(**kwargs)


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Load configuration from ``path`` (or the default location)."""
    config_path = Path(path) if path else default_config_path()
    config = Config()
    if config_path.is_file():
        with config_path.open("rb") as handle:
            data = tomllib.load(handle)
        for name, cls in _SECTIONS.items():
            if name in data:
                setattr(config, name, _build_section(cls, data[name], f"{config_path}:[{name}]"))
        config.source = str(config_path)
    elif path:
        raise FileNotFoundError(f"Config file not found: {config_path}")
    _apply_env(config)
    _validate(config)
    return config


_ENV_MAP = {
    "D100_PORT": ("printer", "port"),
    "D100_BAUD": ("printer", "baud"),
    "D100_WIDTH_PX": ("printer", "width_px"),
    "D100_DPI": ("printer", "dpi"),
    "D100_DIALECT": ("printer", "dialect"),
    "D100_DITHER": ("image", "dither"),
    "D100_ROTATE": ("image", "rotate"),
    "D100_BLACKENING": ("protocol", "blackening"),
    "D100_ENERGY": ("protocol", "energy"),
    "D100_SPEED": ("protocol", "speed"),
    "D100_ESCPOS_MODE": ("escpos", "mode"),
    "D100_ESCPOS_DENSITY": ("escpos", "density"),
    "D100_LISTEN_HOST": ("server", "host"),
    "D100_LISTEN_PORT": ("server", "port"),
}


def _apply_env(config: Config) -> None:
    for env_name, (section_name, option) in _ENV_MAP.items():
        raw = os.environ.get(env_name)
        if raw is None:
            continue
        section = getattr(config, section_name)
        field_type = {f.name: f.type for f in fields(section)}[option]
        value = _coerce(field_type, raw)
        if isinstance(section, (ProtocolSettings, EscPosSettings)):
            setattr(config, section_name, replace(section, **{option: value}))
        else:
            setattr(section, option, value)


def _validate(config: Config) -> None:
    if config.printer.width_px % 8:
        raise ValueError("printer.width_px must be a multiple of 8")
    if config.printer.width_px <= 0:
        raise ValueError("printer.width_px must be positive")
    if config.printer.dialect not in ("escpos", "tiny"):
        raise ValueError("printer.dialect must be 'escpos' or 'tiny'")
    if config.image.rotate not in (0, 90, 180, 270):
        raise ValueError("image.rotate must be 0, 90, 180 or 270")
    if config.image.dither not in ("floyd", "threshold", "none"):
        raise ValueError("image.dither must be 'floyd', 'threshold' or 'none'")
    if config.image.align not in ("left", "center", "right"):
        raise ValueError("image.align must be 'left', 'center' or 'right'")
    if config.image.valign not in ("top", "center", "bottom"):
        raise ValueError("image.valign must be 'top', 'center' or 'bottom'")
    if config.image.fit not in ("width", "contain", "cover", "fill"):
        raise ValueError("image.fit must be 'width', 'contain', 'cover' or 'fill'")
    if config.image.fit != "width" and config.image.page_height_px <= 0:
        raise ValueError(f"image.fit = '{config.image.fit}' needs image.page_height_px to be set")
    if config.protocol.encoding not in ("rle", "raw"):
        raise ValueError("protocol.encoding must be 'rle' or 'raw'")
    if config.escpos.mode not in ("raster", "bitimage"):
        raise ValueError("escpos.mode must be 'raster' or 'bitimage'")
    if config.escpos.form_feed not in FORM_FEEDS:
        raise ValueError("escpos.form_feed must be one of: " + ", ".join(FORM_FEEDS))
    if config.escpos.form_feed_at not in ("start", "end"):
        raise ValueError("escpos.form_feed_at must be 'start' or 'end'")
