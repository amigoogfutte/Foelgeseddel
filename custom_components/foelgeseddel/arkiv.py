"""Søgning i hele følgeseddel-arkivet via Tommestokkens foelgesedler-register.json i OneDrive.

Registret: {"filer": {"2026\\december\\Sag 13840.pdf": {"mtime": ..., "poster": [
    {"side": 3, "sider": 1, "lev": "Davidsen", "dato": "04-12-2026", "sag": "13840", "tekst": "...", "kilde": "..."}]}}}
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from datetime import date

from . import laes

REGISTER = "foelgesedler-register.json"
CACHE_SEK = 120
MAX_SVAR = 150
LINK_SEK = 300


class Arkiv:
    def __init__(self) -> None:
        self._laas = threading.Lock()
        self._data: list[dict] = []
        self._hentet = 0.0
        self._etag = ""
        self._links: dict[str, tuple[float, str]] = {}

    # ---------- register ----------
    def poster(self, od, mappe: str, tving: bool = False) -> list[dict]:
        with self._laas:
            if not tving and self._data and time.time() - self._hentet < CACHE_SEK:
                return self._data
            sti = f"{mappe}/{REGISTER}"
            info = od.findes(sti)
            if info is None:
                self._data, self._hentet = [], time.time()
                return self._data
            etag = info.get("eTag") or info.get("lastModifiedDateTime") or ""
            if etag and etag == self._etag and self._data:
                self._hentet = time.time()
                return self._data
            raw = od.hent(sti) or b"{}"
            try:
                d = json.loads(raw.decode("utf-8-sig"))
            except ValueError:
                d = {}
            ud = []
            for rel, f in (d.get("filer") or {}).items():
                rel = str(rel).replace("\\", "/")
                for p in (f or {}).get("poster", []) or []:
                    if not isinstance(p, dict):
                        continue
                    dt = laes.tolk_dato(str(p.get("dato") or ""))
                    ud.append({
                        "sti": rel,
                        "side": int(p.get("side") or 1),
                        "lev": str(p.get("lev") or ""),
                        "dato": str(p.get("dato") or ""),
                        "sag": str(p.get("sag") or ""),
                        "tekst": str(p.get("tekst") or ""),
                        "_d": dt.toordinal() if dt else 0,
                    })
            ud.sort(key=lambda p: (p["_d"], p["sti"], p["side"]), reverse=True)
            self._data, self._hentet, self._etag = ud, time.time(), etag
            return ud

    def glem(self) -> None:
        with self._laas:
            self._data, self._hentet, self._etag = [], 0.0, ""

    # ---------- søgning ----------
    @staticmethod
    def soeg(poster: list[dict], q: str, lev: str, aar: str, telefon: list[dict],
             kendte_navne: list[str] | None = None) -> dict:
        ord_ = [o for o in (q or "").lower().split() if o]
        kendte = {(p["sti"].lower(), p["side"]) for p in poster}
        # sedler fra telefonen, som Tommestokken ikke har i registret endnu
        nye = []
        for s in telefon:
            if (str(s.get("sti", "")).lower(), int(s.get("side") or 0)) in kendte:
                continue
            dt = laes.tolk_dato(str(s.get("dato") or ""))
            nye.append({"sti": s.get("sti", ""), "side": int(s.get("side") or 1), "lev": s.get("leverandoer", ""),
                        "dato": s.get("dato", ""), "sag": s.get("sag", ""), "tekst": s.get("tekst", ""),
                        "_d": dt.toordinal() if dt else 0, "telefon": True})
        alle = sorted(nye + poster, key=lambda p: p["_d"], reverse=True)
        navn = _samme_navn(alle, kendte_navne or [])
        alle = [dict(p, lev=navn.get(_noegle(p["lev"]), p["lev"])) for p in alle]
        levs = sorted({p["lev"] for p in alle if p["lev"]}, key=str.lower)
        aarliste = sorted({str(date.fromordinal(p["_d"]).year) for p in alle if p["_d"]}, reverse=True)
        res = []
        antal = 0
        for p in alle:
            if lev and _noegle(p["lev"]) != _noegle(lev):
                continue
            if aar and not (p["_d"] and str(date.fromordinal(p["_d"]).year) == aar):
                continue
            if ord_:
                hoe = " ".join((p["lev"], p["dato"], p["sag"], p["sti"], p["tekst"])).lower()
                if not all(o in hoe for o in ord_):
                    continue
            antal += 1
            if len(res) < MAX_SVAR:
                r = {k: v for k, v in p.items() if not k.startswith("_") and k != "tekst"}
                r["uddrag"] = _uddrag(p["tekst"], ord_)
                res.append(r)
        return {"resultater": res, "antal": antal, "i_alt": len(alle), "leverandoerer": levs, "aar": aarliste,
                "ikke_i_register": len(nye)}

    # ---------- engangs-links til PDF ----------
    def nyt_link(self, sti: str) -> str:
        nu = time.time()
        self._links = {k: v for k, v in self._links.items() if v[0] > nu}
        t = secrets.token_urlsafe(24)
        self._links[t] = (nu + LINK_SEK, sti)
        return t

    def link(self, t: str) -> str | None:
        v = self._links.get(t)
        if not v or v[0] < time.time():
            return None
        return v[1]


def _noegle(navn: str) -> str:
    """'Centrum Beslag', 'centrum  beslag ' og 'CENTRUM BESLAG' er den samme leverandør."""
    return " ".join(str(navn or "").lower().split())


def _samme_navn(poster: list[dict], kendte: list[str]) -> dict[str, str]:
    """Én stavemåde pr. leverandør: den fra leverandørlisten, ellers den der bruges oftest."""
    from collections import Counter

    taelling: dict[str, Counter] = {}
    for p in poster:
        if p["lev"].strip():
            taelling.setdefault(_noegle(p["lev"]), Counter())[" ".join(p["lev"].split())] += 1
    ud = {k: c.most_common(1)[0][0] for k, c in taelling.items()}
    for n in kendte:
        if _noegle(n):
            ud[_noegle(n)] = " ".join(str(n).split())
    return ud


def _uddrag(tekst: str, ord_: list[str]) -> str:
    t = " ".join((tekst or "").split())
    if not t:
        return ""
    i = -1
    for o in ord_:
        i = t.lower().find(o)
        if i >= 0:
            break
    start = max(0, i - 40) if i >= 0 else 0
    s = t[start:start + 160]
    return ("…" if start else "") + s + ("…" if start + 160 < len(t) else "")


def sikker_sti(sti: str) -> str | None:
    dele = [d for d in str(sti or "").replace("\\", "/").split("/") if d]
    if not dele or any(d in (".", "..") for d in dele):
        return None
    if not dele[-1].lower().endswith((".pdf", ".jpg", ".jpeg", ".png")):
        return None
    return "/".join(dele)
