"""Ret en følgeseddel fra telefonen – samme regler som 'Ret seddel' i Tommestokken.

Ændres sag eller dato, flyttes sedlens side(r) til den rigtige fil (År/måned/Sag x.pdf eller
År/måned/Uden sagsnummer/Leverandør dd-mm-åååå.pdf). Ellers rettes kun registret og bogmærkerne.
Tommestokkens foelgesedler-register.json i OneDrive rettes med, og filernes ændringstid skrives
i registret, så Tommestokken ikke læser filerne forfra (og glemmer rettelsen).
"""

from __future__ import annotations

import io
import json
from datetime import date, datetime

from pypdf import PdfReader, PdfWriter

from . import laes
from .arkiv import REGISTER
from .onedrive import OneDriveFejl


def _noegle(rel: str) -> str:
    return rel.replace("\\", "/").lower()


def _win(rel: str) -> str:
    return rel.replace("/", "\\")


def _mtime(item: dict) -> float:
    t = ((item.get("fileSystemInfo") or {}).get("lastModifiedDateTime") or item.get("lastModifiedDateTime") or "")
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _titel(p: dict) -> str:
    return " ".join(x for x in (p.get("lev") or "Ukendt leverandør", p.get("dato") or "") if x)


def _byg(sider: list, poster: list[dict]) -> bytes:
    """Ny PDF af de givne sider med bogmærker fra posterne."""
    w = PdfWriter()
    for s in sider:
        w.add_page(s)
    for p in sorted(poster, key=lambda p: p["side"]):
        if 1 <= p["side"] <= len(w.pages):
            w.add_outline_item(_titel(p), p["side"] - 1)
    w.page_mode = "/UseOutlines"
    ud = io.BytesIO()
    w.write(ud)
    return ud.getvalue()


def _ryd(poster: list[dict], n: int, prioritet: dict | None = None) -> list[dict]:
    """Ingen overlap, ingen sider uden seddel (som Tommestokkens ryd_poster)."""
    ejer: list = [None] * (n + 1)
    for p in sorted(poster, key=lambda p: (p is prioritet, p["side"])):
        for s in range(p["side"], min(n, p["side"] + p.get("sider", 1) - 1) + 1):
            ejer[s] = p
    ud, forrige = [], None
    for s in range(1, n + 1):
        p = ejer[s]
        if p is None:
            base = forrige or {}
            p = {"lev": "", "dato": base.get("dato", ""), "sag": base.get("sag", ""), "tekst": "", "ny": True}
            ejer[s] = p
        if p is not forrige:
            ud.append(dict(p, side=s, sider=1))
        else:
            ud[-1]["sider"] += 1
        forrige = p
    return ud


def ret_seddel(od, mappe: str, sti: str, side: int, ny_lev: str, ny_dato: date, ny_sag: str,
               telefon: list[dict]) -> dict:
    """Returnerer {"sti", "side", "besked"} for sedlens nye placering."""
    # --- registret (friskt fra OneDrive) ---
    reg_sti = f"{mappe}/{REGISTER}"
    raw = od.hent(reg_sti)
    reg = json.loads(raw.decode("utf-8-sig")) if raw else {"filer": {}}
    filer = reg.setdefault("filer", {})
    noegler = {_noegle(k): k for k in filer}

    def poster_for(rel: str) -> list[dict]:
        k = noegler.get(_noegle(rel))
        ps = [dict(p) for p in (filer[k].get("poster", []) if k else [])]
        kendte = {p.get("side") for p in ps}
        for s in telefon:      # sider fra telefonen, som registret ikke har endnu
            if _noegle(str(s.get("sti", ""))) == _noegle(rel) and int(s.get("side") or 0) not in kendte:
                ps.append({"side": int(s["side"]), "sider": 1, "lev": s.get("leverandoer", ""),
                           "dato": s.get("dato", ""), "sag": s.get("sag", ""), "tekst": s.get("tekst", "")})
        return sorted(ps, key=lambda p: p["side"])

    def registrer(rel: str, poster: list[dict] | None, item: dict | None) -> None:
        k = noegler.pop(_noegle(rel), None)
        if k:
            filer.pop(k, None)
        if poster is not None:
            filer[_win(rel)] = {"mtime": _mtime(item or {}), "poster": poster}
            noegler[_noegle(rel)] = _win(rel)

    # --- kildefilen ---
    data = od.hent(f"{mappe}/{sti}")
    if data is None:
        raise OneDriveFejl(f"{sti} findes ikke længere i OneDrive")
    if not data.startswith(b"%PDF-"):
        raise OneDriveFejl("Kun PDF-sedler kan rettes fra telefonen – brug Tommestokken til billedfiler")
    kilde = PdfReader(io.BytesIO(data))
    n = len(kilde.pages)
    poster = _ryd(poster_for(sti), n)
    gammel = next((p for p in poster if p["side"] <= side < p["side"] + p.get("sider", 1)), None)
    if gammel is None:
        raise OneDriveFejl(f"Side {side} findes ikke i {sti}")
    ny = dict(gammel, lev=ny_lev, dato=ny_dato.strftime("%d-%m-%Y"), sag=ny_sag)
    ny.pop("ny", None)

    # --- skal sedlen flyttes? ---
    aendret = ny_sag != gammel.get("sag", "") or ny["dato"] != gammel.get("dato", "")
    maal = None
    if aendret:
        maal = laes.stier(ny_lev, ny_dato, ny_sag)["sti"]
    elif not ny_sag and ny_lev != gammel.get("lev", "") and n == gammel.get("sider", 1):
        mappe_rel = sti.rsplit("/", 1)[0] if "/" in sti else ""
        maal = (mappe_rel + "/" if mappe_rel else "") + f"{laes.sikkert_navn(ny_lev)} {ny['dato']}.pdf"
    if maal and _noegle(maal) == _noegle(sti):
        maal = None

    if maal is None:       # bliver hvor den er – ret registret og bogmærkerne
        poster = [ny if p is gammel else p for p in poster]
        item = od.gem(f"{mappe}/{sti}", _byg(list(kilde.pages), poster))
        registrer(sti, poster, item)
        resultat = {"sti": sti, "side": ny["side"], "besked": "Rettet"}
    else:
        flyt = list(range(ny["side"] - 1, ny["side"] - 1 + ny.get("sider", 1)))
        flyt_sider = [kilde.pages[i] for i in flyt]
        if ny_sag:          # bagerst i sagens PDF
            eksist = od.hent(f"{mappe}/{maal}")
            mal_sider = list(PdfReader(io.BytesIO(eksist)).pages) if eksist and eksist.startswith(b"%PDF-") else []
            mal_poster = _ryd(poster_for(maal), len(mal_sider)) if mal_sider else []
        else:               # egen fil i 'Uden sagsnummer' – undgå at overskrive
            base, k = maal[:-4], 2
            while od.findes(maal):
                maal, k = f"{base} ({k}).pdf", k + 1
            mal_sider, mal_poster = [], []
        start = len(mal_sider) + 1
        mal_poster = mal_poster + [dict(ny, side=start)]
        item = od.gem(f"{mappe}/{maal}", _byg(mal_sider + flyt_sider, mal_poster))
        registrer(maal, mal_poster, item)
        # fjern siderne fra den gamle fil
        rest = [kilde.pages[i] for i in range(n) if i not in flyt]
        if rest:
            antal = len(flyt)
            tilbage = [p if p["side"] < ny["side"] else dict(p, side=p["side"] - antal)
                       for p in poster if p is not gammel]
            tilbage = _ryd(tilbage, len(rest))
            item = od.gem(f"{mappe}/{sti}", _byg(rest, tilbage))
            registrer(sti, tilbage, item)
        else:               # hele filen er flyttet – den gamle havner i OneDrives papirkurv
            od.slet(f"{mappe}/{sti}")
            registrer(sti, None, None)
        resultat = {"sti": maal, "side": start, "besked": f"Flyttet til {maal}"}

    od.gem(reg_sti, json.dumps(reg, ensure_ascii=False).encode("utf-8"))
    return resultat
