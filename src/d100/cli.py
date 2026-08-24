"""Command line interface: ``d100 <command>``."""

from __future__ import annotations

import argparse
import copy
import dataclasses
import logging
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PIL import Image

from . import __version__, pdl
from .config import Config, default_config_path, default_log_path, load_config
from .escpos import FORM_FEEDS
from .identify import DIALECTS, DIALECTS_BY_KEY
from .job import build_page_job, build_raster_job, print_pages, rasterize
from .protocol import device_state_cmd, feed_cmd, stop_print_cmd
from .server import serve
from .transport import PrinterLink, PrinterUnavailable, list_serial_ports, resolve_port

log = logging.getLogger("d100")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _add_file_logging(config: Config) -> Path | None:
    """Mirror the log to a file so failures can be inspected after the fact."""
    target = Path(config.server.log_file) if config.server.log_file else default_log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(target, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError as exc:
        log.warning("could not open the log file %s: %s", target, exc)
        return None
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    return target


def _apply_overrides(config: Config, args: argparse.Namespace) -> Config:
    if getattr(args, "port", None):
        config.printer.port = args.port
    if getattr(args, "width", None):
        config.printer.width_px = args.width
    if getattr(args, "dialect", None):
        config.printer.dialect = args.dialect
    if getattr(args, "dither", None):
        config.image.dither = args.dither
    if getattr(args, "rotate", None) is not None:
        config.image.rotate = args.rotate
    if getattr(args, "no_trim", False):
        config.image.trim_margins = False
    if getattr(args, "fit", None):
        config.image.fit = args.fit
    if getattr(args, "page_height", None) is not None:
        config.image.page_height_px = args.page_height
    if getattr(args, "top_offset", None) is not None:
        config.image.top_offset_dots = args.top_offset
    if getattr(args, "blackening", None):
        config.protocol = dataclasses.replace(config.protocol, blackening=args.blackening)
    if getattr(args, "energy", None) is not None:
        config.protocol = dataclasses.replace(config.protocol, energy=args.energy)
    if getattr(args, "speed", None) is not None:
        config.protocol = dataclasses.replace(config.protocol, speed=args.speed)
    if getattr(args, "encoding", None):
        config.protocol = dataclasses.replace(config.protocol, encoding=args.encoding)
    if getattr(args, "escpos_mode", None):
        config.escpos = dataclasses.replace(config.escpos, mode=args.escpos_mode)
    if getattr(args, "form_feed", None):
        config.escpos = dataclasses.replace(config.escpos, form_feed=args.form_feed)
    if getattr(args, "form_feed_at", None):
        config.escpos = dataclasses.replace(config.escpos, form_feed_at=args.form_feed_at)
    if getattr(args, "density", None) is not None:
        config.escpos = dataclasses.replace(config.escpos, density=args.density)
    if getattr(args, "msb_first", False):
        config.protocol = dataclasses.replace(config.protocol, lsb_first=False)
    if getattr(args, "invert_bits", False):
        config.protocol = dataclasses.replace(config.protocol, invert_bits=True)
        config.escpos = dataclasses.replace(config.escpos, invert_bits=True)
    if getattr(args, "text_mode", False):
        config.protocol = dataclasses.replace(config.protocol, text_mode=True)
    return config


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def cmd_ports(args: argparse.Namespace, config: Config) -> int:
    ports = list_serial_ports()
    if not ports:
        print("No COM ports found.")
        return 1
    print(f"{'PORT':<8} {'KIND':<20} {'BT DEVICE':<24} DESCRIPTION")
    for port in ports:
        if not port.is_bluetooth:
            kind = "serial"
        elif port.is_outgoing:
            kind = "bluetooth outgoing"
        else:
            kind = "bluetooth incoming"
        name = port.device_name or ("-" if port.is_bluetooth else "")
        print(f"{port.device:<8} {kind:<20} {name:<24} {port.description}")
    print("\nOnly an 'outgoing' port can reach the printer.")
    try:
        print(f"Configured port '{config.printer.port}' resolves to: {resolve_port(config.printer.port)}")
    except PrinterUnavailable as exc:
        print(f"\n{exc}")
        return 1
    return 0


def cmd_config(args: argparse.Namespace, config: Config) -> int:
    print(f"config source : {config.source}")
    print(f"default path  : {default_config_path()}")
    print(f"log file      : {config.server.log_file or default_log_path()}")
    for name in ("printer", "image", "escpos", "protocol", "server"):
        section = getattr(config, name)
        active = ""
        if name == "escpos" and config.printer.dialect != "escpos":
            active = "   (inactive: printer.dialect is 'tiny')"
        elif name == "protocol" and config.printer.dialect != "tiny":
            active = "   (inactive: printer.dialect is 'escpos')"
        print(f"\n[{name}]{active}")
        for field in dataclasses.fields(section):
            print(f"  {field.name} = {getattr(section, field.name)!r}")
    return 0


def cmd_serve(args: argparse.Namespace, config: Config) -> int:
    target = _add_file_logging(config)
    if target:
        log.info("logging to %s", target)
    serve(config)
    return 0


def _load_pages(path: Path, config: Config):
    data = path.read_bytes()
    if path.suffix.lower() in {".txt", ".log", ".md", ".csv"} and pdl.sniff(data) == "unknown":
        return pdl.decode_text(data, target_width=config.printer.width_px)
    return pdl.decode(data, target_width=config.printer.width_px, dpi=config.printer.dpi)


def cmd_print(args: argparse.Namespace, config: Config) -> int:
    path = Path(args.file)
    if not path.is_file():
        print(f"No such file: {path}", file=sys.stderr)
        return 2
    pages = _load_pages(path, config)

    if args.preview:
        out_dir = Path(args.preview)
        out_dir.mkdir(parents=True, exist_ok=True)
        count = 0
        for index, raster in enumerate(rasterize(pages, config), start=1):
            image = Image.frombytes("L", (raster.width, raster.height), bytes(255 - b * 255 for b in raster.pixels))
            target = out_dir / f"page-{index:03d}.png"
            image.save(target)
            print(f"wrote {target} ({raster.width}x{raster.height})")
            count = index
        return 0 if count else 1

    if args.dry_run:
        total = 0
        for index, raster in enumerate(rasterize(pages, config), start=1):
            payload = build_page_job(raster, config)
            total += len(payload)
            print(f"page {index}: {raster.width}x{raster.height} dots -> {len(payload)} bytes")
        print(f"total {total} bytes (nothing was sent)")
        return 0

    result = print_pages(pages, config)
    print(f"printed {result.pages} page(s), {result.rows} dot rows, {result.bytes_sent} bytes sent")
    return 0


def cmd_feed(args: argparse.Namespace, config: Config) -> int:
    with PrinterLink(config.printer) as link:
        link.write(feed_cmd(args.dots))
    print(f"fed {args.dots} dot rows")
    return 0


def cmd_stop(args: argparse.Namespace, config: Config) -> int:
    with PrinterLink(config.printer) as link:
        link.write(stop_print_cmd())
    print("stop command sent")
    return 0


def cmd_status(args: argparse.Namespace, config: Config) -> int:
    with PrinterLink(config.printer) as link:
        print(f"connected on {link.port_name}")
        link.write(device_state_cmd())
        replies = list(link.read_replies(timeout_s=args.timeout))
    if not replies:
        print("no reply (the printer may not answer status queries while idle)")
        return 1
    for reply in replies:
        print("reply:", reply.hex(" "))
    return 0


def cmd_selftest(args: argparse.Namespace, config: Config) -> int:
    width = config.printer.width_px
    if args.solid:
        image = Image.new("L", (width, args.rows), 0)
    else:
        height = 240
        image = Image.new("L", (width, height), 255)
        from PIL import ImageDraw

        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, width - 1, height - 1), outline=0, width=3)
        draw.text((16, 16), f"D100 self test  {width}px @ {config.printer.dpi}dpi", fill=0)
        for index in range(8):
            top = 48 + index * 20
            shade = int(255 * index / 7)
            draw.rectangle((16, top, width - 17, top + 16), fill=shade)
    saved_trim = config.image.trim_margins
    config.image.trim_margins = False
    try:
        result = print_pages([image], config)
    finally:
        config.image.trim_margins = saved_trim
    print(f"self test sent: {result.rows} dot rows, {result.bytes_sent} bytes")
    return 0


DEFAULT_PROBE_WIDTHS = [96, 192, 384, 576, 832, 864]


def cmd_identify(args: argparse.Namespace, config: Config) -> int:
    """Send one labelled test job per candidate command language."""
    selected = (
        [DIALECTS_BY_KEY[key] for key in args.only]
        if args.only
        else [d for d in DIALECTS if d.key not in args.skip]
    )
    width = config.printer.width_px
    dpi = config.printer.dpi

    print(f"Trying {len(selected)} command languages at {width} dots / {dpi} dpi.")
    print("Watch the paper: whichever step produces output is the one your printer speaks.\n")

    with PrinterLink(config.printer) as link:
        for index, dialect in enumerate(selected, start=1):
            payload = dialect.payload(width, dpi)
            print(f"  {index:>2}. {dialect.key:<18} {dialect.name:<28} {len(payload):>7} bytes  ({dialect.marker})")
            link.write(payload)
            time.sleep(args.pause)

    print(
        "\nNote the number that printed, then tell the tool to use it. For example if\n"
        "step 5 (TSPL) worked, this printer is not a 51 78 packet device at all and the\n"
        "backend needs the TSPL emitter rather than the tiny one.\n"
        "If a 'tiny-*' step worked, set the matching protocol.encoding / packet_prefix\n"
        "in config.toml."
    )
    return 0


def _mm_to_dots(mm: float, dpi: int, align_to: int = 1) -> int:
    dots = mm / 25.4 * dpi
    return max(align_to, round(dots / align_to) * align_to)


def cmd_media(args: argparse.Namespace, config: Config) -> int:
    """Work out the dot geometry for a label size and print the settings to use."""
    try:
        width_mm, height_mm = (float(part) for part in args.size.lower().replace("mm", "").split("x"))
    except ValueError:
        print(f"Could not read a size from '{args.size}'. Use e.g. 100x150.", file=sys.stderr)
        return 2

    dpi = args.dpi or config.printer.dpi
    width_dots = _mm_to_dots(width_mm, dpi, align_to=8)
    exact_height = _mm_to_dots(height_mm, dpi)
    # The printable area stops short of the die cut, so a page at the full label
    # height overruns it and the printer feeds onto the next label.
    margin_mm = max(0.0, args.margin_mm)
    height_dots = max(1, exact_height - round(margin_mm / 25.4 * dpi))

    print(f"{width_mm:g} x {height_mm:g} mm at {dpi} dpi\n")
    print(f"  width  {width_mm:g} mm -> {width_dots} dots  ({width_dots / dpi * 25.4:.1f} mm)")
    print(f"  height {height_mm:g} mm -> {exact_height} dots  ({exact_height / dpi * 25.4:.1f} mm)")
    if margin_mm:
        print(
            f"         less a {margin_mm:g} mm safety margin -> {height_dots} dots "
            f"({height_dots / dpi * 25.4:.1f} mm)"
        )
    print(f"\n  {dpi / 25.4:.1f} dots per mm")
    if dpi not in (203, 300):
        print(
            f"\n  Warning: {dpi} dpi is unusual. Nearly every ESC/POS head is 203 dpi\n"
            f"  (8 dots/mm). Verify with:  d100 probe --widths {width_dots}\n"
            "  then measure the printed block. If it is exactly the label width, the\n"
            "  dpi is right; if it is wider, lower the dpi and try again."
        )

    print("\n1. Register the paper size with Windows (elevated PowerShell):\n")
    print(
        f"   .\\scripts\\Add-D100PaperSize.ps1 -FormName 'D100 {width_mm:g}x{height_mm:g}mm' "
        f"-WidthMm {width_mm:g} -HeightMm {height_mm:g}"
    )
    print("   (optional; no in-box driver honours server forms, and fit = \"contain\"")
    print("    makes the Windows page size irrelevant anyway)")

    print(f"\n2. Put this in {default_config_path()}:\n")
    print("   [printer]")
    print(f"   width_px = {width_dots}")
    print(f"   dpi = {dpi}")
    print("\n   [image]")
    print(f"   page_height_px = {height_dots}")
    print("   top_offset_dots = 0    # negative pulls content up if it starts too low")
    print("   fit = \"contain\"        # scale the whole page into the label, never crop")
    print("   trim_margins = true    # ignore the page size Windows used")
    print("   align = \"center\"")
    print("   valign = \"top\"")
    print("\n   [escpos]")
    print("   feed_lines = 0")

    print(
        "\n3. Print a ruled frame and measure it against a real label:\n"
        "\n   d100 calibrate\n"
        "\n   Frame too tall or the print runs onto the next label -> lower page_height_px.\n"
        "   Print starts below the label's top edge -> negative top_offset_dots."
    )
    return 0


def cmd_calibrate(args: argparse.Namespace, config: Config) -> int:
    """Print a ruled frame the exact size of the configured label."""
    from PIL import ImageDraw

    width = config.printer.width_px
    dpi = config.printer.dpi
    height = config.image.page_height_px or args.height or round(150 / 25.4 * dpi)

    def build(number: int) -> Image.Image:
        image = Image.new("L", (width, height), 255)
        draw = ImageDraw.Draw(image)

        # Solid bar on the first rows: where the printer actually starts burning.
        draw.rectangle((0, 0, width - 1, 7), fill=0)
        draw.rectangle((0, 0, width - 1, height - 1), outline=0, width=2)

        per_10mm = 10 / 25.4 * dpi
        index = 1
        while index * per_10mm < height:
            y = round(index * per_10mm)
            long_tick = index % 5 == 0
            draw.line((0, y, 60 if long_tick else 30, y), fill=0, width=2)
            draw.line((width - (60 if long_tick else 30), y, width - 1, y), fill=0, width=2)
            if long_tick:
                draw.text((70, y - 8), f"{index * 10} mm", fill=0)
            index += 1

        draw.line((0, height - 1, width - 1, height - 1), fill=0, width=3)
        draw.text((70, 20), f"#{number}  {width} dots @ {dpi} dpi = {width / dpi * 25.4:.1f} mm", fill=0)
        draw.text((70, 40), f"{height} dots tall = {height / dpi * 25.4:.1f} mm", fill=0)
        return image

    saved = (config.image.trim_margins, config.image.fit, config.image.page_height_px)
    config.image.trim_margins = False
    config.image.fit = "width"
    config.image.page_height_px = height
    try:
        copies = max(1, args.repeat)
        with PrinterLink(config.printer) as link:
            for number in range(1, copies + 1):
                # One job per copy, so the top-of-form command runs between them.
                result = print_pages([build(number)], config, link=link)
                print(f"  copy {number}/{copies}: {width} x {height} dots, {result.bytes_sent} bytes")
                if number < copies:
                    time.sleep(args.pause)
    finally:
        config.image.trim_margins, config.image.fit, config.image.page_height_px = saved

    print("\nMeasure the label and adjust config.toml:\n")
    print("  Frame wider or narrower than the label   -> printer.width_px")
    print("  10 mm ticks do not measure 10 mm         -> printer.dpi")
    print("  Frame runs onto the next label           -> lower image.page_height_px")
    print("  Solid bar does not start at the very top -> image.top_offset_dots")
    print(f"                                              ({dpi / 25.4:.1f} dots per mm; "
          f"negative moves content up)")
    if args.repeat > 1:
        print("\n  Frames drifting down the roll            -> escpos.form_feed")
        print("                                              (d100 probe --formfeed)")
    return 0


def cmd_probe(args: argparse.Namespace, config: Config) -> int:
    """Print solid blocks while sweeping one parameter, to find what works."""
    escpos_mode = config.printer.dialect == "escpos"
    width = config.printer.width_px
    jobs: list[tuple[str, int, Config]] = []

    def variant(label: str, block_width: int, **changes: object) -> None:
        clone = copy.deepcopy(config)
        section = "escpos" if escpos_mode else "protocol"
        setattr(clone, section, dataclasses.replace(getattr(clone, section), **changes))
        jobs.append((label, block_width, clone))

    if args.polarity:
        variant("bit 1 burns", width, invert_bits=False)
        variant("bit 0 burns", width, invert_bits=True)
    elif args.formfeed:
        if not escpos_mode:
            print("--formfeed only applies to the escpos dialect.", file=sys.stderr)
            return 2
        for name in FORM_FEEDS:
            variant(f"form_feed {name}", width, form_feed=name)
    elif args.darkness:
        if escpos_mode:
            for level in range(0, 8, 2):
                variant(f"density {level}", width, density=level)
        else:
            for level in range(1, 6):
                variant(f"darkness {level}", width, blackening=level)
    elif args.energy_sweep:
        if escpos_mode:
            for heat in (40, 80, 120, 180, 240):
                variant(f"heating {heat}", width, set_heating=True, heating_time=heat)
        else:
            for energy in (2000, 5000, 8000, 12000, 20000):
                variant(f"energy {energy}", width, energy=energy)
    else:
        for candidate in args.widths or DEFAULT_PROBE_WIDTHS:
            if candidate % 8:
                print(f"skipping width {candidate}: not a multiple of 8")
                continue
            variant(f"width {candidate}", candidate)

    if not jobs:
        print("Nothing to probe.")
        return 2

    if escpos_mode:
        print(f"dialect=escpos mode={config.escpos.mode} invert_bits={config.escpos.invert_bits}")
    else:
        settings = config.protocol_settings()
        print(
            f"dialect=tiny encoding={settings.encoding} lsb_first={settings.lsb_first} "
            f"invert_bits={settings.invert_bits} prefix={settings.packet_prefix}"
        )
        if settings.encoding == "rle":
            print("Note: if RLE lines do not even move the paper, re-run with --encoding raw.")
    print("Each step prints a solid black block, then feeds. Watch which ones appear.\n")

    with PrinterLink(config.printer) as link:
        for index, (label, block_width, step) in enumerate(jobs, start=1):
            rows = [b"\x01" * block_width] * args.rows
            payload = build_raster_job(rows, block_width, step)
            print(f"  {index}/{len(jobs)}  {label:<16} {args.rows} rows, {len(payload)} bytes")
            link.write(payload)
            time.sleep(args.pause)

    if args.formfeed:
        print(
            "\nEach bar should land at the top of its own label. Whichever setting does\n"
            "that is the one to put in config.toml:\n\n  [escpos]\n  form_feed = \"ff\""
        )
        return 0

    print(
        "\nNothing printed at all?  Check the paper is not upside down, then run\n"
        "  d100 identify\n"
        "to confirm which command language the printer speaks.\n"
        "Some blocks printed?      Use the settings of the first one that worked."
    )
    return 0


def cmd_decode(args: argparse.Namespace, config: Config) -> int:
    data = Path(args.file).read_bytes()
    kind = pdl.sniff(data)
    print(f"{args.file}: {len(data)} bytes, detected format: {kind}")
    out_dir = Path(args.out) if args.out else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
    pages = pdl.decode(data, target_width=config.printer.width_px, dpi=config.printer.dpi)
    for index, page in enumerate(pages, start=1):
        print(f"  page {index}: {page.width}x{page.height} {page.mode}")
        if out_dir:
            page.save(out_dir / f"page-{index:03d}.png")
    return 0


# --------------------------------------------------------------------------- #
# Argument parsing
# --------------------------------------------------------------------------- #

def _add_protocol_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dialect", choices=["escpos", "tiny"], help="command language to speak")
    parser.add_argument("--escpos-mode", choices=["raster", "bitimage"], help="ESC/POS graphics command")
    parser.add_argument("--form-feed", choices=sorted(FORM_FEEDS), help="ESC/POS top-of-form command")
    parser.add_argument("--form-feed-at", choices=["start", "end"], help="run the top-of-form before or after the job")
    parser.add_argument("--density", type=int, help="ESC/POS print density (DC2 # n)")
    parser.add_argument("--blackening", type=int, choices=range(1, 6), metavar="1-5")
    parser.add_argument("--energy", type=int, help="tiny dialect burn energy, 0-65535")
    parser.add_argument("--speed", type=int, help="tiny dialect motor speed")
    parser.add_argument("--encoding", choices=["rle", "raw"], help="tiny dialect line encoding")
    parser.add_argument("--msb-first", action="store_true", help="send tiny raw lines MSB first")
    parser.add_argument("--invert-bits", action="store_true", help="the head burns on 0 rather than 1")
    parser.add_argument("--text-mode", action="store_true", help="tell the printer this is text")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="d100",
        description="Print to a D100 Bluetooth thermal printer from Windows.",
    )
    parser.add_argument("--version", action="version", version=f"d100-windows {__version__}")
    parser.add_argument("-c", "--config", help="path to config.toml")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    parser.add_argument("--port", help="COM port override, e.g. COM7 (or 'auto')")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ports", help="list COM ports and show which one will be used").set_defaults(func=cmd_ports)
    sub.add_parser("config", help="show the effective configuration").set_defaults(func=cmd_config)
    sub.add_parser("serve", help="run the print backend (listens on 127.0.0.1:9100)").set_defaults(func=cmd_serve)
    sub.add_parser("stop", help="abort the job currently printing").set_defaults(func=cmd_stop)

    selftest = sub.add_parser("selftest", help="print a built-in test pattern")
    selftest.add_argument("--solid", action="store_true", help="print a solid black block instead")
    selftest.add_argument("--rows", type=int, default=120, help="height of the solid block in dot rows")
    selftest.add_argument("--width", type=int, help="printable width in dots")
    _add_protocol_options(selftest)
    selftest.set_defaults(func=cmd_selftest)

    probe = sub.add_parser(
        "probe",
        help="print solid blocks while sweeping a setting, to find what your printer accepts",
    )
    probe.add_argument("--widths", type=int, nargs="+", metavar="N", help="widths to try (multiples of 8)")
    probe.add_argument("--polarity", action="store_true", help="test whether the head burns on 1 or on 0")
    probe.add_argument(
        "--formfeed", action="store_true",
        help="test which top-of-form command advances to the next die-cut label",
    )
    probe.add_argument("--darkness", action="store_true", help="sweep darkness 1-5 instead of width")
    probe.add_argument("--energy-sweep", action="store_true", help="sweep burn energy instead of width")
    probe.add_argument("--rows", type=int, default=48, help="height of each block in dot rows")
    probe.add_argument("--pause", type=float, default=1.0, help="seconds between steps")
    probe.add_argument("--width", type=int, help="width used by the darkness and energy sweeps")
    _add_protocol_options(probe)
    probe.set_defaults(func=cmd_probe)

    identify = sub.add_parser(
        "identify",
        help="find out which command language the printer speaks",
        description=(
            "Sends one small labelled test job per candidate command language. "
            "Whichever step produces output on paper is the language your printer speaks."
        ),
    )
    identify.add_argument(
        "--only", nargs="+", choices=sorted(DIALECTS_BY_KEY), metavar="KEY",
        help="try only these dialects: " + ", ".join(d.key for d in DIALECTS),
    )
    identify.add_argument(
        "--skip", nargs="+", choices=sorted(DIALECTS_BY_KEY), metavar="KEY", default=[],
        help="skip these dialects",
    )
    identify.add_argument("--width", type=int, help="printable width in dots")
    identify.add_argument("--pause", type=float, default=2.0, help="seconds between steps")
    identify.set_defaults(func=cmd_identify)

    media = sub.add_parser(
        "media",
        help="work out the settings for a label size, e.g. 100x150",
        description="Converts a label size in millimetres into dots and prints the settings to use.",
    )
    media.add_argument("size", help="label size in mm, e.g. 100x150")
    media.add_argument("--dpi", type=int, help="head resolution to assume (default: printer.dpi)")
    media.add_argument(
        "--margin-mm", type=float, default=2.0,
        help="how much shorter than the label to make the page (default 2 mm)",
    )
    media.set_defaults(func=cmd_media)

    calibrate = sub.add_parser(
        "calibrate",
        help="print a ruled frame the size of the configured label",
        description=(
            "Prints a frame with 10 mm ticks at exactly printer.width_px by "
            "image.page_height_px, so you can measure it against a real label and "
            "correct the width, height and top offset."
        ),
    )
    calibrate.add_argument("--height", type=int, metavar="DOTS", help="override the page height")
    calibrate.add_argument("--width", type=int, help="override the print width")
    calibrate.add_argument("--top-offset", type=int, metavar="DOTS", help="shift content down (+) or up (-)")
    calibrate.add_argument(
        "--repeat", type=int, default=1, metavar="N",
        help="print N numbered copies to check that the label pitch holds",
    )
    calibrate.add_argument("--pause", type=float, default=1.5, help="seconds between copies")
    calibrate.add_argument("--form-feed", choices=sorted(FORM_FEEDS), help="ESC/POS top-of-form command")
    calibrate.add_argument("--form-feed-at", choices=["start", "end"], help="run the top-of-form before or after the job")
    calibrate.set_defaults(func=cmd_calibrate)
    printer = sub.add_parser("print", help="print a PDF, image, text file or spool capture")
    printer.add_argument("file")
    printer.add_argument("--width", type=int, help="printable width in dots")
    printer.add_argument("--dither", choices=["floyd", "threshold", "none"])
    printer.add_argument("--rotate", type=int, choices=[0, 90, 180, 270])
    printer.add_argument("--no-trim", action="store_true", help="keep white margins")
    printer.add_argument("--fit", choices=["width", "contain", "cover", "fill"], help="how to scale onto the label")
    printer.add_argument("--page-height", type=int, metavar="DOTS", help="force each page to this many dot rows")
    printer.add_argument("--top-offset", type=int, metavar="DOTS", help="shift content down (+) or up (-)")
    printer.add_argument("--dry-run", action="store_true", help="build the job but do not send it")
    printer.add_argument("--preview", metavar="DIR", help="write the dithered pages as PNG instead of printing")
    _add_protocol_options(printer)
    printer.set_defaults(func=cmd_print)

    feed = sub.add_parser("feed", help="advance or retract paper")
    feed.add_argument("dots", type=int, help="dot rows; negative retracts")
    feed.set_defaults(func=cmd_feed)

    status = sub.add_parser("status", help="query the printer state")
    status.add_argument("--timeout", type=float, default=2.0)
    status.set_defaults(func=cmd_status)

    decode = sub.add_parser("decode", help="inspect a captured spool file")
    decode.add_argument("file")
    decode.add_argument("--out", metavar="DIR", help="write decoded pages as PNG")
    decode.set_defaults(func=cmd_decode)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    try:
        config = _apply_overrides(load_config(args.config), args)
    except (OSError, ValueError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        return args.func(args, config)
    except PrinterUnavailable as exc:
        print(f"Printer unavailable: {exc}", file=sys.stderr)
        return 3
    except pdl.UnsupportedFormat as exc:
        print(f"Unsupported input: {exc}", file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        return 130
