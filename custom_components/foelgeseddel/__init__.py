"""Følgeseddel: fotografér en følgeseddel på iPhonen og læg den i Tommestokkens sagsarkiv i OneDrive.

Genvejen på telefonen tager billedet og læser teksten. Home Assistant finder sag, dato
og leverandør, henter sagens PDF direkte i OneDrive (År/måned/Sag 12345.pdf), sætter
siden bagerst med bogmærke og lægger den tilbage. Telefonen skal ikke ind i OneDrive.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
import time
from datetime import date
from pathlib import Path
from urllib.parse import quote

from aiohttp import web

from homeassistant.components import frontend
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from . import laes
from .const import APP_URL, CONF_MAPPE, CONF_NOEGLE, DOMAIN, STANDARD_MAPPE, MAX_FIL_BYTES, PANEL_URL_PATH, STORAGE_DIR, TIMER_DIR, VERSION

_LOGGER = logging.getLogger(__name__)
_USER_RE = re.compile(r"^[A-Za-z0-9]{8,64}$")
WWW = Path(__file__).parent / "www"


class Store:
    """Pr. Home Assistant-bruger: /config/foelgeseddel/<bruger-id>.json
    {"leverandoerer": [...], "ignorer": [...], "sedler": [...seneste 300]}"""

    def __init__(self, root: str, timer_root: str) -> None:
        self.root = Path(root)
        self.timer_root = Path(timer_root)
        self._laas = threading.Lock()
        self.sidste_tekst: dict[str, str] = {}

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    def _fil(self, user_id: str) -> Path:
        if not _USER_RE.match(user_id):
            raise ValueError("ugyldig bruger")
        return self.root / f"{user_id}.json"

    def laes(self, user_id: str) -> dict:
        f = self._fil(user_id)
        d: dict = {}
        if f.exists():
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _LOGGER.warning("Kunne ikke læse %s", f)
        if not isinstance(d, dict):
            d = {}
        d.setdefault("leverandoerer", copy.deepcopy(laes.STANDARD_LEVERANDOERER))
        d.setdefault("ignorer", list(laes.STANDARD_IGNORER))
        d.setdefault("sedler", [])
        return d

    def skriv(self, user_id: str, d: dict) -> None:
        f = self._fil(user_id)
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)

    def opdater(self, user_id: str, fn) -> dict:
        with self._laas:
            d = self.laes(user_id)
            fn(d)
            self.skriv(user_id, d)
            return d

    def timer_sager(self, user_id: str) -> dict[str, dict]:
        """Åbne sager fra JCF Timer (hvis appen er installeret): nr → {adresse, bf}."""
        try:
            f = self.timer_root / f"{user_id}.json"
            if not _USER_RE.match(user_id) or not f.exists():
                return {}
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        ud = {}
        for r in (data.values() if isinstance(data, dict) else []):
            if isinstance(r, dict) and r.get("kind") == "sag" and not r.get("deleted"):
                nr = str(r.get("nr") or "").strip()
                if nr:
                    ud[nr] = {"adresse": r.get("adresse") or "", "bf": r.get("bf") or "",
                              "afsluttet": bool(r.get("arkiveret"))}
        return ud


def _ren_noegler(d: dict) -> dict:
    """Tåler stavemåder fra genvejen: 'Leverandør', 'leverandor ', 'Dato', 'Sagsnummer' osv."""
    ud = dict(d)
    for k, v in d.items():
        n = re.sub(r"[^a-zæøå]", "", str(k).lower())
        if n.startswith("lever"):
            ud.setdefault("leverandoer", v)
        elif n.startswith("dat"):
            ud.setdefault("dato", v)
        elif n.startswith("sag"):
            ud.setdefault("sag", v)
        elif n.startswith("tekst") or n == "text":
            ud.setdefault("tekst", v)
    return ud


def _json_body(raw: bytes) -> dict:
    try:
        obj = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return _ren_noegler(obj) if isinstance(obj, dict) else {}


def _sag_tekst(nr: str, info: dict | None) -> str:
    if not info:
        return f"Sag {nr}"
    t = f"Sag {nr}"
    if info.get("adresse"):
        t += f" · {info['adresse']}"
    if info.get("bf"):
        t += f" ({info['bf']})"
    if info.get("afsluttet"):
        t += " – afsluttet i JCF Timer"
    return t


def _find_billede(form) -> bytes | None:
    """Billedet fra genvejen: som fil i feltet 'billede' (eller en hvilken som helst fil),
    eller som Base64-tekst i 'billede'."""
    import base64
    import binascii

    v = form.get("billede")
    if v is not None and not isinstance(v, str):
        return v.file.read(MAX_FIL_BYTES + 1) or None
    for k, f in form.items():
        if not isinstance(f, str):
            return f.file.read(MAX_FIL_BYTES + 1) or None
    if isinstance(v, str) and len(v) > 200:
        try:
            return base64.b64decode(re.sub(r"\s", "", v.split(",", 1)[-1]), validate=False) or None
        except (binascii.Error, ValueError):
            return None
    return None


class LaesView(HomeAssistantView):
    """POST {"tekst": "..."} fra genvejen → forslag til leverandør, dato og sag + færdige spørgsmål."""

    url = "/api/foelgeseddel/laes"
    name = "api:foelgeseddel:laes"
    requires_auth = True

    def __init__(self, hass: HomeAssistant, store: Store) -> None:
        self.hass = hass
        self.store = store

    def _laes(self, user_id: str, tekst: str) -> dict:
        d = self.store.laes(user_id)
        sager = self.store.timer_sager(user_id)
        aabne = [nr for nr, s in sager.items() if not s["afsluttet"]]
        sag, hvordan_s = laes.find_sag(tekst, 5, aabne + list(sager))
        dato, fundet_d = laes.find_dato(tekst)
        lev, hvordan_l = laes.find_leverandoer(tekst, d["leverandoerer"], d["ignorer"])
        self.store.sidste_tekst[user_id] = tekst
        dato = dato or date.today()

        ok, gaet = "✓", "Gæt – ret hvis forkert"
        lev_m = {"kendt": f"{ok} Kendt leverandør", "web": f"{ok} Fra hjemmesiden på sedlen",
                 "selskab": f"{ok} Fundet på sedlen"}.get(hvordan_l, gaet if lev else "Ikke fundet – skriv den")
        dato_m = f"{ok} Fundet på sedlen" if fundet_d else "Ikke fundet – sat til i dag"
        if sag:
            s_m = {"ord": f"{ok} Fundet på sedlen", "timer": f"{ok} Åben sag i JCF Timer",
                   "eneste": gaet}.get(hvordan_s, gaet)
            s_m += "\n" + _sag_tekst(sag, sager.get(sag))
        else:
            s_m = "Ikke fundet – skriv sagsnummeret, eller lad feltet være tomt (Uden sagsnummer)"
        return {
            "leverandoer": lev,
            "dato": dato.strftime("%d-%m-%Y"),
            "sag": sag,
            "spm_leverandoer": f"Leverandør\n{lev_m}",
            "spm_dato": f"Dato (dd-mm-åååå)\n{dato_m}",
            "spm_sag": f"Sagsnummer\n{s_m}",
            "leverandoerer": [l["navn"] for l in d["leverandoerer"]],
            "sager": [_sag_tekst(nr, s) for nr, s in sager.items() if not s["afsluttet"]],
        }

    async def post(self, request: web.Request) -> web.Response:
        raw = await request.read()
        if len(raw) > 512 * 1024:
            return self.json_message("For meget tekst", 413)
        tekst = str(_json_body(raw).get("tekst") or "")
        svar = await self.hass.async_add_executor_job(self._laes, request["hass_user"].id, tekst)
        return self.json(svar)


class StiView(HomeAssistantView):
    """POST {"leverandoer","dato","sag"} → hvor sedlen skal ligge i OneDrive-mappen."""

    url = "/api/foelgeseddel/sti"
    name = "api:foelgeseddel:sti"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        b = _json_body(await request.read())
        d = laes.tolk_dato(str(b.get("dato") or ""))
        if d is None:
            return self.json_message("Datoen kunne ikke forstås. Skriv den som 04-12-2026.", 400)
        s = laes.stier(str(b.get("leverandoer") or ""), d, str(b.get("sag") or ""))
        s["dato"] = d.strftime("%d-%m-%Y")
        return self.json(s)


class GemView(HomeAssistantView):
    """POST formular fra genvejen: billede (foto eller PDF), eksisterende (sagens PDF fra OneDrive,
    hvis den findes), leverandoer, dato, sag.  Svarer med den samlede PDF, klar til at gemme."""

    url = "/api/foelgeseddel/gem"
    name = "api:foelgeseddel:gem"
    requires_auth = True

    def __init__(self, hass: HomeAssistant, store: Store) -> None:
        self.hass = hass
        self.store = store

    def _kendt_navn(self, user_id: str, lev: str) -> str:
        """Samme stavemåde som i leverandørlisten (Centrum beslag → Centrum Beslag)."""
        n = " ".join(lev.lower().split())
        return next((l["navn"] for l in self.store.laes(user_id).get("leverandoerer", [])
                     if " ".join(str(l.get("navn", "")).lower().split()) == n), lev)

    def _gem(self, user_id: str, felter: dict, billede: bytes, eksisterende: bytes | None) -> tuple[bytes, dict]:
        from . import pdf

        d = laes.tolk_dato(felter.get("dato", "")) or date.today()
        lev = self._kendt_navn(user_id, laes._fin(felter.get("leverandoer", "")) or "?")
        sag = laes.ren_sag(felter.get("sag", ""))
        st = laes.stier(lev, d, sag)
        ny = billede if pdf.er_pdf(billede) else pdf.foto_til_pdf(billede)
        samlet, side, i_alt = pdf.saml(eksisterende, ny, laes.bogmaerke(lev, d))

        tekst = self.store.sidste_tekst.pop(user_id, "")

        def husk(data: dict) -> None:
            if lev != "?":
                data["leverandoerer"] = laes.laer_leverandoer(lev, tekst, data["leverandoerer"])
            data["sedler"].insert(0, {"tid": int(time.time() * 1000), "leverandoer": lev,
                                      "dato": d.strftime("%d-%m-%Y"), "sag": sag, "sti": st["sti"],
                                      "side": side, "sider": i_alt, "tekst": tekst[:4000]})
            del data["sedler"][300:]

        self.store.opdater(user_id, husk)
        return samlet, {**st, "side": side, "sider": i_alt}

    async def post(self, request: web.Request) -> web.Response:
        if request.content_length and request.content_length > 3 * MAX_FIL_BYTES:
            return self.json_message("Filerne er for store", 413)
        try:
            form = await request.post()
        except ValueError:
            return self.json_message("Genvejen sendte noget, jeg ikke forstod", 400)

        def fil(navn: str) -> bytes | None:
            v = form.get(navn)
            if v is None or isinstance(v, str):
                return None
            data = v.file.read(MAX_FIL_BYTES + 1)
            return data or None

        billede = fil("billede")
        if not billede:
            return self.json_message("Der kom intet billede med", 400)
        if len(billede) > MAX_FIL_BYTES:
            return self.json_message("Billedet er for stort", 413)
        if not (billede[:2] == b"\xff\xd8" or billede[:8] == b"\x89PNG\r\n\x1a\n" or billede[:5] == b"%PDF-"):
            return self.json_message("Billedet skal være JPEG – tilføj 'Konvertér billede' (JPEG) i genvejen", 400)
        eksisterende = fil("eksisterende")
        alle = _ren_noegler({k: v for k, v in form.items() if isinstance(v, str)})
        felter = {k: str(alle.get(k) or "") for k in ("leverandoer", "dato", "sag")}
        try:
            samlet, info = await self.hass.async_add_executor_job(
                self._gem, request["hass_user"].id, felter, billede, eksisterende)
        except Exception:  # noqa: BLE001 – vis en forståelig fejl i genvejen
            _LOGGER.exception("Kunne ikke lave PDF'en")
            return self.json_message("PDF'en kunne ikke laves – se loggen i Home Assistant", 500)
        return web.Response(body=samlet, content_type="application/pdf", headers={
            "Content-Disposition": "attachment; filename=\"{}\"; filename*=UTF-8''{}".format(
                info["fil"].encode("ascii", "replace").decode().replace('"', ""), quote(info["fil"])),
            "X-Foelgeseddel-Side": str(info["side"]),
            "X-Foelgeseddel-Sider": str(info["sider"]),
        })


def _onedrive_for(hass: HomeAssistant):
    from . import onedrive

    entry = hass.data[DOMAIN]["entry"]
    noegle = entry.data.get(CONF_NOEGLE)
    if not noegle:
        raise onedrive.OneDriveFejl("OneDrive er ikke forbundet. Gå til Indstillinger → Enheder og tjenester "
                                    "→ Følgeseddel → Konfigurer")

    def gem_noegle(n: dict) -> None:
        def opdater() -> None:
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_NOEGLE: n})
        hass.loop.call_soon_threadsafe(opdater)

    return onedrive.OneDrive(noegle, gem_noegle), entry.data.get(CONF_MAPPE, STANDARD_MAPPE)


class ArkivView(HomeAssistantView):
    """GET ?q=&lev=&aar=&opdater=1 → søg i hele arkivet (Tommestokkens register + nye fra telefonen)."""

    url = "/api/foelgeseddel/arkiv"
    name = "api:foelgeseddel:arkiv"
    requires_auth = True

    def __init__(self, hass: HomeAssistant, store: Store) -> None:
        self.hass = hass
        self.store = store

    def _soeg(self, user_id: str, q: str, lev: str, aar: str, tving: bool) -> dict:
        od, mappe = _onedrive_for(self.hass)
        poster = self.hass.data[DOMAIN]["arkiv"].poster(od, mappe, tving)
        data = self.store.laes(user_id)
        kendte = [l.get("navn", "") for l in data.get("leverandoerer", []) if isinstance(l, dict)]
        svar = self.hass.data[DOMAIN]["arkiv"].soeg(poster, q, lev, aar, data.get("sedler", []), kendte)
        svar["register_findes"] = bool(poster)
        return svar

    async def get(self, request: web.Request) -> web.Response:
        from . import onedrive

        q = request.query
        try:
            svar = await self.hass.async_add_executor_job(
                self._soeg, request["hass_user"].id, q.get("q", "")[:200], q.get("lev", "")[:80],
                q.get("aar", "")[:4], q.get("opdater") == "1")
        except onedrive.OneDriveFejl as err:
            return self.json({"fejl": str(err)}, 502)
        return self.json(svar)


class RetView(HomeAssistantView):
    """POST {"sti","side","leverandoer","dato","sag"} → ret sedlen (flyt den, hvis sag/dato ændres)."""

    url = "/api/foelgeseddel/ret"
    name = "api:foelgeseddel:ret"
    requires_auth = True

    def __init__(self, hass: HomeAssistant, store: Store) -> None:
        self.hass = hass
        self.store = store

    def _ret(self, user_id: str, b: dict) -> dict:
        from . import arkiv, ret

        sti = arkiv.sikker_sti(str(b.get("sti") or ""))
        if not sti:
            raise ValueError("Ugyldig fil")
        d = laes.tolk_dato(str(b.get("dato") or ""))
        if d is None:
            raise ValueError("Datoen kunne ikke forstås. Skriv den som 04-12-2026.")
        lev = laes._fin(str(b.get("leverandoer") or "").strip())
        if not lev:
            raise ValueError("Skriv en leverandør")
        data = self.store.laes(user_id)
        lev = next((l["navn"] for l in data["leverandoerer"]
                    if " ".join(str(l.get("navn", "")).lower().split()) == " ".join(lev.lower().split())), lev)
        sag = laes.ren_sag(str(b.get("sag") or ""))
        od, mappe = _onedrive_for(self.hass)
        with self.hass.data[DOMAIN]["ret_laas"]:
            res = ret.ret_seddel(od, mappe, sti, int(b.get("side") or 1), lev, d, sag, data["sedler"])

        def opdater(dd: dict) -> None:
            # filerne står nu fuldt i registret – telefonens kopi af dem er ikke længere nødvendig
            berort = {sti.lower(), res["sti"].lower()}
            dd["sedler"] = [s for s in dd["sedler"] if str(s.get("sti", "")).lower() not in berort]
            if not any(l["navn"].lower() == lev.lower() for l in dd["leverandoerer"]):
                dd["leverandoerer"].append({"navn": lev, "ord": [], "cvr": []})

        self.store.opdater(user_id, opdater)
        self.hass.data[DOMAIN]["arkiv"].glem()
        return res

    async def post(self, request: web.Request) -> web.Response:
        from . import onedrive

        try:
            b = json.loads((await request.read()) or b"{}")
            if not isinstance(b, dict):
                raise ValueError
        except ValueError:
            return self.json({"fejl": "Forkert indhold"}, 400)
        try:
            res = await self.hass.async_add_executor_job(self._ret, request["hass_user"].id, _ren_noegler(b))
        except ValueError as err:
            return self.json({"fejl": str(err)}, 400)
        except onedrive.OneDriveFejl as err:
            return self.json({"fejl": str(err)}, 502)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Kunne ikke rette sedlen")
            return self.json({"fejl": "Rettelsen kunne ikke gemmes – se loggen i Home Assistant"}, 500)
        return self.json(res)


class PdfLinkView(HomeAssistantView):
    """POST {"sti"} → kort engangs-adresse, som Safari kan åbne uden login."""

    url = "/api/foelgeseddel/pdf-link"
    name = "api:foelgeseddel:pdf-link"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def post(self, request: web.Request) -> web.Response:
        from . import arkiv

        try:
            body = json.loads((await request.read()) or b"{}")
        except ValueError:
            body = {}
        sti = arkiv.sikker_sti(str(body.get("sti") or "") if isinstance(body, dict) else "")
        if not sti:
            return self.json_message("Ugyldig fil", 400)
        t = self.hass.data[DOMAIN]["arkiv"].nyt_link(sti)
        return self.json({"url": f"/foelgeseddel-pdf/{t}"})


class PdfView(HomeAssistantView):
    """GET /foelgeseddel-pdf/<engangsnøgle> → filen fra OneDrive."""

    url = "/foelgeseddel-pdf/{noegle}"
    name = "foelgeseddel:pdf"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, noegle: str) -> web.Response:
        from . import onedrive

        sti = self.hass.data[DOMAIN]["arkiv"].link(noegle)
        if not sti:
            return web.Response(status=404, text="Linket er udløbet – tryk på sedlen igen i appen.")

        def hent() -> bytes | None:
            od, mappe = _onedrive_for(self.hass)
            return od.hent(f"{mappe}/{sti}")

        try:
            data = await self.hass.async_add_executor_job(hent)
        except onedrive.OneDriveFejl as err:
            return web.Response(status=502, text=str(err))
        if data is None:
            return web.Response(status=404, text="Filen findes ikke længere i OneDrive.")
        navn = sti.rsplit("/", 1)[-1]
        typ = "application/pdf" if navn.lower().endswith(".pdf") else (
            "image/png" if navn.lower().endswith(".png") else "image/jpeg")
        return web.Response(body=data, content_type=typ, headers={
            "Content-Disposition": "inline; filename*=UTF-8''" + quote(navn),
            "Cache-Control": "private, max-age=300"})


class ArkiverView(GemView):
    """POST formular fra genvejen: billede, leverandoer, dato, sag.
    Home Assistant henter sagens PDF i OneDrive, sætter sedlen bagerst og gemmer den igen.
    Svarer med JSON {"besked", "sti", "side", "sider"}."""

    url = "/api/foelgeseddel/arkiver"
    name = "api:foelgeseddel:arkiver"

    @property
    def entry(self) -> ConfigEntry:
        return self.hass.data[DOMAIN]["entry"]

    def _onedrive(self):
        return _onedrive_for(self.hass)[0]

    def _arkiver(self, user_id: str, felter: dict, billede: bytes) -> dict:
        od = self._onedrive()
        mappe = self.entry.data.get(CONF_MAPPE, STANDARD_MAPPE)
        d = laes.tolk_dato(felter.get("dato", "")) or date.today()
        lev = self._kendt_navn(user_id, laes._fin(felter.get("leverandoer", "")) or "?")
        felter = {**felter, "leverandoer": lev}
        st = laes.stier(lev, d, laes.ren_sag(felter.get("sag", "")))
        fuld = f"{mappe}/{st['sti']}"
        eksisterende = od.hent(fuld)
        samlet, info = self._gem(user_id, felter, billede, eksisterende)
        od.gem(fuld, samlet)
        ny = "Ny PDF" if not eksisterende else f"Side {info['side']} af {info['sider']}"
        return {"besked": f"Gemt i {info['sti']}\n{ny}", "sti": info["sti"],
                "side": info["side"], "sider": info["sider"]}

    async def post(self, request: web.Request) -> web.Response:
        from . import onedrive

        if request.content_length and request.content_length > 2 * MAX_FIL_BYTES:
            return self.json_message("Billedet er for stort", 413)
        try:
            form = await request.post()
        except ValueError:
            return self.json_message("Genvejen sendte noget, jeg ikke forstod", 400)
        billede = _find_billede(form)
        if not billede:
            modtaget = ", ".join(
                f"{k}={'fil' if not isinstance(v, str) else repr(v[:30])}" for k, v in form.items()) or "ingenting"
            _LOGGER.warning("Følgeseddel: intet billede i formularen. Modtog: %s", modtaget)
            return self.json({"besked": f"Der kom intet billede med.\nModtog: {modtaget}",
                              "message": "Der kom intet billede med"}, 400)
        if len(billede) > MAX_FIL_BYTES:
            return self.json_message("Billedet er for stort", 413)
        if not (billede[:2] == b"\xff\xd8" or billede[:8] == b"\x89PNG\r\n\x1a\n" or billede[:5] == b"%PDF-"):
            return self.json_message("Billedet skal være JPEG – tilføj 'Konvertér billede' (JPEG) i genvejen", 400)
        alle = _ren_noegler({k: v for k, v in form.items() if isinstance(v, str)})
        felter = {k: str(alle.get(k) or "") for k in ("leverandoer", "dato", "sag")}
        try:
            svar = await self.hass.async_add_executor_job(self._arkiver, request["hass_user"].id, felter, billede)
        except onedrive.OneDriveFejl as err:
            return self.json({"besked": f"Ikke gemt: {err}", "fejl": str(err)}, 502)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Kunne ikke gemme følgesedlen i OneDrive")
            return self.json({"besked": "Ikke gemt – se loggen i Home Assistant", "fejl": "ukendt"}, 500)
        return self.json(svar)


class DataView(HomeAssistantView):
    """GET: seneste sedler og leverandører til web-siden. POST: gem rettede leverandører/ignorer-liste."""

    url = "/api/foelgeseddel/data"
    name = "api:foelgeseddel:data"
    requires_auth = True

    def __init__(self, hass: HomeAssistant, store: Store) -> None:
        self.hass = hass
        self.store = store

    async def get(self, request: web.Request) -> web.Response:
        u = request["hass_user"]
        d = await self.hass.async_add_executor_job(self.store.laes, u.id)
        entry = next(iter(self.hass.config_entries.async_entries(DOMAIN)), None)
        od = bool(entry and entry.data.get(CONF_NOEGLE))
        return self.json({**d, "bruger": u.name, "version": VERSION, "onedrive": od,
                          "mappe": (entry.data.get(CONF_MAPPE, STANDARD_MAPPE) if entry else STANDARD_MAPPE)})

    async def post(self, request: web.Request) -> web.Response:
        b = _json_body(await request.read())

        def ret(d: dict) -> None:
            if isinstance(b.get("leverandoerer"), list):
                ny = []
                for l in b["leverandoerer"]:
                    if isinstance(l, dict) and str(l.get("navn") or "").strip():
                        ny.append({"navn": laes._fin(str(l["navn"])),
                                   "ord": [str(x).lower()[:40] for x in l.get("ord", []) if str(x).strip()][:8],
                                   "cvr": [re.sub(r"\D", "", str(x))[:8] for x in l.get("cvr", []) if str(x).strip()][:5]})
                d["leverandoerer"] = ny
            if isinstance(b.get("ignorer"), list):
                d["ignorer"] = [str(x).strip().lower()[:60] for x in b["ignorer"] if str(x).strip()][:30]
            if b.get("slet_seddel"):
                d["sedler"] = [s for s in d["sedler"] if s.get("tid") != b["slet_seddel"]]

        d = await self.hass.async_add_executor_job(self.store.opdater, request["hass_user"].id, ret)
        return self.json(d)


class AppRedirectView(HomeAssistantView):
    """Kort adresse: /foelgeseddel-start → appen."""

    url = "/foelgeseddel-start"
    name = "foelgeseddel:start"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        raise web.HTTPFound(f"{APP_URL}/index.html")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Sæt integrationen op."""
    store = Store(hass.config.path(STORAGE_DIR), hass.config.path(TIMER_DIR))
    await hass.async_add_executor_job(store.ensure)

    data = hass.data.setdefault(DOMAIN, {})
    data["entry"] = entry
    if "arkiv" not in data:
        from .arkiv import Arkiv
        data["arkiv"] = Arkiv()
        data["ret_laas"] = threading.Lock()
    if not data.get("http_registered"):
        await hass.http.async_register_static_paths([StaticPathConfig(APP_URL, str(WWW), False)])
        for view in (LaesView(hass, store), StiView(), GemView(hass, store), ArkiverView(hass, store), ArkivView(hass, store),
                     RetView(hass, store), PdfLinkView(hass), PdfView(hass), DataView(hass, store), AppRedirectView()):
            hass.http.register_view(view)
        data["http_registered"] = True

    frontend.async_register_built_in_panel(
        hass,
        component_name="iframe",
        sidebar_title="Følgeseddel",
        sidebar_icon="mdi:file-document-outline",
        frontend_url_path=PANEL_URL_PATH,
        config={"url": f"{APP_URL}/index.html"},
        require_admin=False,
        update=True,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Fjern sidepanelet."""
    frontend.async_remove_panel(hass, PANEL_URL_PATH)
    return True
