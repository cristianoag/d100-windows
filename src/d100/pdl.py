"""Decode the data Windows sends to the print port into page images.

Supported inputs:

* **PWG Raster** (``RaS2``/``2SaR``) - produced by the in-box
  *Microsoft PWG Raster Class Driver*. This is the primary path and needs no
  external tools.
* **PDF** (``%PDF``) - produced by *Microsoft Print To PDF*. Requires
  ``pypdfium2``.
* **PostScript / PCL** - produced by the *Microsoft PS/PCL6 Class Driver*.
  Requires Ghostscript (``gswin64c.exe``) on PATH.
* **Raster images** (PNG/JPEG/BMP/TIFF/GIF) and **plain text** - for direct
  printing from the CLI.
"""

from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Iterator

from PIL import Image, ImageDraw, ImageFont, ImageOps

PWG_HEADER_SIZE = 1796
PWG_MAGIC_BE = (b"RaS2", b"RaS3")
PWG_MAGIC_LE = (b"2SaR", b"3SaR")
APPLE_MAGIC = b"UNIRAST\x00"


class UnsupportedFormat(RuntimeError):
    """Raised when the incoming spool data is not a format we can render."""


def sniff(data: bytes) -> str:
    """Return a short identifier for the page description language in ``data``."""
    head = data[:16]
    if head[:4] in PWG_MAGIC_BE or head[:4] in PWG_MAGIC_LE or head[:8] == APPLE_MAGIC:
        return "pwg"
    if head[:5] == b"%PDF-":
        return "pdf"
    if head[:2] == b"%!" or head[:4] == b"\xc5\xd0\xd3\xc6":
        return "ps"
    if head[:2] == b"\x1b%" or head[:2] == b"\x1b&" or head[:9] == b") HP-PCL ":
        return "pcl"
    if head[:2] == b"\x1b\x01" or head[:2] == b"\x1b\x45":
        return "pcl"
    if head[:2] == b"BM" or head[:8] == b"\x89PNG\r\n\x1a\n" or head[:3] == b"\xff\xd8\xff":
        return "image"
    if head[:4] in (b"II*\x00", b"MM\x00*") or head[:4] == b"GIF8":
        return "image"
    # A leading PJL block is common; look past it.
    if head[:9] == b"\x1b%-12345X":
        marker = data.find(b"\x1b%-12345X", 1)
        body = data[9 : marker if marker > 0 else len(data)]
        for token in (b"%PDF-", b"%!", b"RaS2"):
            index = body.find(token)
            if 0 <= index < 4096:
                return sniff(body[index:])
        return "pcl"
    return "unknown"


def decode(data: bytes, *, target_width: int, dpi: int) -> Iterator[Image.Image]:
    """Yield one grayscale image per page."""
    kind = sniff(data)
    if kind == "pwg":
        yield from decode_pwg(data)
    elif kind == "pdf":
        yield from decode_pdf(data, target_width=target_width)
    elif kind in ("ps", "pcl"):
        yield from decode_with_ghostscript(data, kind, target_width=target_width, dpi=dpi)
    elif kind == "image":
        with Image.open(io.BytesIO(data)) as image:
            for frame in range(getattr(image, "n_frames", 1)):
                image.seek(frame)
                yield image.convert("L")
    else:
        yield from decode_text(data, target_width=target_width)


# --------------------------------------------------------------------------- #
# PWG Raster
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class PwgPageHeader:
    width: int
    height: int
    bits_per_color: int
    bits_per_pixel: int
    bytes_per_line: int
    color_space: int
    resolution: tuple[int, int]

    @property
    def bytes_per_pixel(self) -> int:
        return max(1, self.bits_per_pixel // 8)


# CUPS colour space identifiers used by PWG Raster.
_CSPACE_W = 0        # luminance, 0 = black
_CSPACE_RGB = 1
_CSPACE_BLACK = 3    # ink coverage, 0 = white
_CSPACE_CMYK = 6
_CSPACE_SGRAY = 18
_CSPACE_SRGB = 19
_CSPACE_ADOBERGB = 20


def _parse_pwg_header(blob: bytes, endian: str) -> PwgPageHeader:
    fmt = ">" if endian == "big" else "<"

    def u32(offset: int) -> int:
        return struct.unpack_from(fmt + "I", blob, offset)[0]

    return PwgPageHeader(
        width=u32(372),
        height=u32(376),
        bits_per_color=u32(384),
        bits_per_pixel=u32(388),
        bytes_per_line=u32(392),
        color_space=u32(400),
        resolution=(u32(276), u32(280)),
    )


def _decompress_pwg_page(data: bytes, pos: int, header: PwgPageHeader) -> tuple[bytes, int]:
    bpl = header.bytes_per_line
    bpp = header.bytes_per_pixel
    out = bytearray()
    produced = 0
    while produced < header.height:
        if pos >= len(data):
            raise UnsupportedFormat("truncated PWG raster stream")
        repeat = data[pos] + 1
        pos += 1
        line = bytearray()
        while len(line) < bpl:
            if pos >= len(data):
                raise UnsupportedFormat("truncated PWG raster line")
            control = data[pos]
            pos += 1
            if control < 128:
                line += data[pos : pos + bpp] * (control + 1)
                pos += bpp
            elif control > 128:
                count = (257 - control) * bpp
                line += data[pos : pos + count]
                pos += count
            else:
                raise UnsupportedFormat("reserved PWG raster control byte 0x80")
        row = bytes(line[:bpl])
        repeat = min(repeat, header.height - produced)
        out += row * repeat
        produced += repeat
    return bytes(out), pos


def _pwg_page_to_image(raw: bytes, header: PwgPageHeader) -> Image.Image:
    size = (header.width, header.height)
    space = header.color_space
    stride = header.bytes_per_line
    if header.bits_per_pixel == 1:
        rawmode = "1;I" if space == _CSPACE_BLACK else "1"
        return Image.frombytes("1", size, raw, "raw", rawmode, stride, 1).convert("L")
    if header.bits_per_pixel == 8:
        image = Image.frombytes("L", size, raw, "raw", "L", stride, 1)
        return ImageOps.invert(image) if space == _CSPACE_BLACK else image
    if header.bits_per_pixel == 24 and space in (_CSPACE_RGB, _CSPACE_SRGB, _CSPACE_ADOBERGB):
        return Image.frombytes("RGB", size, raw, "raw", "RGB", stride, 1).convert("L")
    if header.bits_per_pixel == 32 and space == _CSPACE_CMYK:
        return Image.frombytes("CMYK", size, raw, "raw", "CMYK", stride, 1).convert("L")
    if header.bits_per_pixel == 16 and header.bits_per_color == 16 and space in (_CSPACE_W, _CSPACE_SGRAY):
        return Image.frombytes("I;16B", size, raw, "raw", "I;16B", stride, 1).convert("L")
    raise UnsupportedFormat(
        f"unsupported PWG raster pixel format: {header.bits_per_pixel} bpp, colour space {space}"
    )


def decode_pwg(data: bytes) -> Iterator[Image.Image]:
    """Yield each page of a PWG Raster stream as a grayscale image."""
    magic = data[:4]
    if data[:8] == APPLE_MAGIC:
        pos, endian = 8, "big"
    elif magic in PWG_MAGIC_BE:
        pos, endian = 4, "big"
    elif magic in PWG_MAGIC_LE:
        pos, endian = 4, "little"
    else:
        raise UnsupportedFormat("not a PWG raster stream")

    while pos + PWG_HEADER_SIZE <= len(data):
        header = _parse_pwg_header(data[pos : pos + PWG_HEADER_SIZE], endian)
        pos += PWG_HEADER_SIZE
        if header.width == 0 or header.height == 0:
            break
        raw, pos = _decompress_pwg_page(data, pos, header)
        yield _pwg_page_to_image(raw, header)


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #

def decode_pdf(data: bytes, *, target_width: int) -> Iterator[Image.Image]:
    try:
        import pypdfium2
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise UnsupportedFormat(
            "PDF input needs pypdfium2. Install it with: pip install pypdfium2"
        ) from exc

    document = pypdfium2.PdfDocument(data)
    try:
        for page in document:
            scale = max(0.1, min(8.0, target_width / max(1.0, page.get_width())))
            bitmap = page.render(scale=scale, grayscale=True)
            yield bitmap.to_pil().convert("L")
    finally:
        document.close()


# --------------------------------------------------------------------------- #
# PostScript / PCL via Ghostscript
# --------------------------------------------------------------------------- #

def find_ghostscript() -> str | None:
    for name in ("gswin64c", "gswin32c", "gs"):
        found = shutil.which(name)
        if found:
            return found
    for root in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        base = os.path.join(root, "gs")
        if not os.path.isdir(base):
            continue
        for entry in sorted(os.listdir(base), reverse=True):
            candidate = os.path.join(base, entry, "bin", "gswin64c.exe")
            if os.path.isfile(candidate):
                return candidate
    return None


def decode_with_ghostscript(data: bytes, kind: str, *, target_width: int, dpi: int) -> Iterator[Image.Image]:
    executable = find_ghostscript()
    if not executable:
        raise UnsupportedFormat(
            f"{kind.upper()} input needs Ghostscript. Install it with: "
            "winget install --id ArtifexSoftware.GhostScript"
        )
    with tempfile.TemporaryDirectory(prefix="d100-") as workdir:
        source = os.path.join(workdir, "input.prn")
        pattern = os.path.join(workdir, "page-%04d.png")
        with open(source, "wb") as handle:
            handle.write(data)
        command = [
            executable,
            "-dSAFER",
            "-dBATCH",
            "-dNOPAUSE",
            "-dQUIET",
            "-sDEVICE=pnggray",
            f"-r{dpi}",
            f"-sOutputFile={pattern}",
            source,
        ]
        result = subprocess.run(command, capture_output=True, check=False)
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", "replace").strip()[:500]
            raise UnsupportedFormat(f"Ghostscript failed ({result.returncode}): {detail}")
        for name in sorted(os.listdir(workdir)):
            if not name.startswith("page-"):
                continue
            with Image.open(os.path.join(workdir, name)) as page:
                yield page.convert("L")
    _ = target_width


# --------------------------------------------------------------------------- #
# Plain text
# --------------------------------------------------------------------------- #

def decode_text(data: bytes, *, target_width: int, font_size: int = 24, margin: int = 8) -> Iterator[Image.Image]:
    text = data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x0c", "\n")
    font = _load_font(font_size)
    char_width = max(1, font.getbbox("M")[2])
    columns = max(8, (target_width - 2 * margin) // char_width)

    lines: list[str] = []
    for raw_line in text.split("\n"):
        expanded = raw_line.expandtabs(4)
        if not expanded:
            lines.append("")
        while expanded:
            lines.append(expanded[:columns])
            expanded = expanded[columns:]

    line_height = font_size + 4
    height = max(1, len(lines) * line_height + 2 * margin)
    page = Image.new("L", (target_width, height), 255)
    draw = ImageDraw.Draw(page)
    for index, line in enumerate(lines):
        draw.text((margin, margin + index * line_height), line, font=font, fill=0)
    yield page


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("consola.ttf", "cour.ttf", "DejaVuSansMono.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()
