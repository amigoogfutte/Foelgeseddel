"""Laver en A4-side af et foto og sætter den bagerst i sagens PDF med bogmærke."""

from __future__ import annotations

import io

from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter

A4_MM = (210, 297)
MAX_PX = 3000


def foto_til_pdf(data: bytes) -> bytes:
    """Foto (JPEG/PNG) → én A4-side. Drejes efter EXIF, max 3000 px, JPEG-kvalitet 85 (som på pc'en)."""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((MAX_PX, MAX_PX))
    w, h = img.size
    liggende = w > h
    side_w, side_h = (A4_MM[1], A4_MM[0]) if liggende else A4_MM
    # Lærred i A4-forhold med billedet centreret, så siden bliver præcis A4.
    skala = max(w / side_w, h / side_h)
    cw, ch = round(side_w * skala), round(side_h * skala)
    laerred = Image.new(img.mode, (cw, ch), "white")
    laerred.paste(img, ((cw - w) // 2, (ch - h) // 2))
    dpi = cw / (side_w / 25.4)
    ud = io.BytesIO()
    laerred.save(ud, "PDF", resolution=dpi, quality=85)
    return ud.getvalue()


def er_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


def saml(eksisterende: bytes | None, ny: bytes, titel: str) -> tuple[bytes, int, int]:
    """Sæt de nye sider bagerst. Returnerer (pdf, første nye sidenummer, sider i alt)."""
    w = PdfWriter()
    if eksisterende and er_pdf(eksisterende):
        w.append(PdfReader(io.BytesIO(eksisterende)))  # bevarer de bogmærker, der er i forvejen
    start = len(w.pages)
    w.append(PdfReader(io.BytesIO(ny)), import_outline=False)
    w.add_outline_item(titel, start)
    w.page_mode = "/UseOutlines"
    ud = io.BytesIO()
    w.write(ud)
    return ud.getvalue(), start + 1, len(w.pages)
