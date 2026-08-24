"""Glue between decoded pages and the printer link."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable, Iterator

from PIL import Image

from . import escpos
from .config import Config
from .protocol import (
    blackening_cmd,
    build_job,
    device_state_cmd,
    encode_rows,
    energy_cmd,
    feed_cmd,
    print_mode_cmd,
    speed_cmd,
)
from .raster import Raster, blank_rows, image_to_raster
from .transport import PrinterLink

log = logging.getLogger(__name__)


@dataclass
class JobResult:
    pages: int
    rows: int
    bytes_sent: int


def rasterize(pages: Iterable[Image.Image], config: Config) -> Iterator[Raster]:
    width = config.printer.width_px
    for page in pages:
        yield image_to_raster(page, width, config.image)


def _count(stats: dict[str, int], index: int, raster: Raster) -> None:
    stats["rows"] += raster.height
    stats["pages"] += 1
    log.info("page %d: %d x %d dots", index + 1, raster.width, raster.height)


def _all_rows(rasters: Iterable[Raster], config: Config, stats: dict[str, int]) -> Iterator[bytes]:
    """Concatenate every page's rows, inserting the configured inter-page gap."""
    width = config.printer.width_px
    gap = max(0, config.image.page_gap_dots)
    for index, raster in enumerate(rasters):
        if index and gap:
            yield from blank_rows(width, gap)
            stats["rows"] += gap
        yield from raster.rows()
        _count(stats, index, raster)


def _tiny_stream(rows: Iterable[bytes], config: Config) -> Iterator[bytes]:
    settings = config.protocol_settings()
    width = config.printer.width_px
    prefix = settings.prefix

    yield blackening_cmd(settings.blackening, prefix)
    yield energy_cmd(settings.energy, prefix)
    yield print_mode_cmd(settings.text_mode, prefix)
    yield speed_cmd(settings.speed, prefix)
    yield from encode_rows(rows, width, settings)
    yield speed_cmd(settings.feed_padding, prefix)
    advance = 0x48 if settings.dpi == 300 else 0x30
    for _ in range(max(0, settings.post_print_feed_count)):
        yield feed_cmd(advance, prefix=prefix)
    yield speed_cmd(settings.feed_padding, prefix)
    yield device_state_cmd(prefix)


def job_stream(
    rasters: Iterable[Raster],
    config: Config,
    stats: dict[str, int],
    skip_first_form_feed: bool = False,
) -> Iterator[bytes]:
    """Yield the bytes of one print job.

    On die-cut media every page must be its own positioned ESC/POS job,
    otherwise page 2 starts wherever page 1 finished and lands across the gap.
    On a continuous roll the pages are streamed as one job instead, with
    ``image.page_gap_dots`` between them.
    """
    width = config.printer.width_px
    if config.printer.dialect != "escpos":
        yield from _tiny_stream(_all_rows(rasters, config, stats), config)
        return

    cfg = config.escpos
    if not escpos.uses_labels(cfg):
        yield from escpos.job_prologue(cfg)
        yield from escpos.encode_rows(_all_rows(rasters, config, stats), width, cfg)
        yield from escpos.job_epilogue(cfg)
        return

    for index, raster in enumerate(rasters):
        position = not (index == 0 and skip_first_form_feed)
        yield from escpos.job_prologue(cfg, position=position, initialize=index == 0)
        yield from escpos.encode_rows(raster.rows(), width, cfg)
        yield from escpos.job_epilogue(cfg)
        _count(stats, index, raster)


def build_raster_job(rows: Iterable[bytes], width: int, config: Config) -> bytes:
    """Build one complete job in the configured dialect."""
    if config.printer.dialect == "escpos":
        return escpos.build_job(rows, width, config.escpos)
    return build_job(rows, width, config.protocol_settings())


def print_pages(
    pages: Iterable[Image.Image],
    config: Config,
    link: PrinterLink | None = None,
    skip_first_form_feed: bool = False,
) -> JobResult:
    """Rasterize and send ``pages`` as one print job."""
    stats = {"pages": 0, "rows": 0}
    stream = job_stream(rasterize(pages, config), config, stats, skip_first_form_feed)
    if link is not None:
        sent = link.write_stream(stream)
    else:
        with PrinterLink(config.printer) as owned:
            sent = owned.write_stream(stream)
    return JobResult(pages=stats["pages"], rows=stats["rows"], bytes_sent=sent)


def build_page_job(raster: Raster, config: Config) -> bytes:
    """Build the full byte stream for a single page (useful for dry runs)."""
    return build_raster_job(raster.rows(), raster.width, config)
