"""Adgang til OneDrive (personal) med den nøgle, `rclone authorize "onedrive"` giver.

Nøglen fornyes af sig selv. Den nye nøgle gemmes i opsætningen, så den overlever genstart.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

_LOGGER = logging.getLogger(__name__)

TOKEN_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
GRAPH = "https://graph.microsoft.com/v1.0"
# rclones egen app hos Microsoft – nøglen fra `rclone authorize` hører til den.
RCLONE_CLIENT_ID = "b15665d9-eda6-4092-8539-0eec376afd59"
_RCLONE_SECRET_OBSCURED = "_JUdzh3LnKNqSPcf4Wu5fgMFIQOI8glZu_akYgR8yf6egowNBg-R"
_RCLONE_KEY = bytes([
    0x9C, 0x93, 0x5B, 0x48, 0x73, 0x0A, 0x55, 0x4D, 0x6B, 0xFD, 0x7C, 0x63, 0xC8, 0x86, 0xA9, 0x2B,
    0xD3, 0x90, 0x19, 0x8E, 0xB8, 0x12, 0x8A, 0xFB, 0xF4, 0xDE, 0x16, 0x2B, 0x8B, 0x95, 0xF6, 0x38,
])
SIMPEL_MAX = 4 * 1024 * 1024
BLOK = 5 * 320 * 1024  # upload-session skal være multiplum af 320 KiB


class _IngenOmdirigering(urllib.request.HTTPRedirectHandler):
    """OneDrive svarer på /content med en omdirigering til en færdig download-adresse.
    Den må ikke få vores Authorization med (så svarer den 401), så vi følger den selv."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


_UDEN_OMDIR = urllib.request.build_opener(_IngenOmdirigering)


class OneDriveFejl(Exception):
    """Fejl med en tekst, der kan vises i genvejen."""


def _rclone_secret() -> str:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    s = _RCLONE_SECRET_OBSCURED
    raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    iv, data = raw[:16], raw[16:]
    dec = Cipher(algorithms.AES(_RCLONE_KEY), modes.CTR(iv)).decryptor()
    return (dec.update(data) + dec.finalize()).decode()


def tolk_noegle(tekst: str) -> dict:
    """Tager imod det, rclone skriver – med eller uden linjerne omkring – og finder JSON'en."""
    t = (tekst or "").strip()
    start, slut = t.find("{"), t.rfind("}")
    if start < 0 or slut < start:
        raise OneDriveFejl("Det ligner ikke nøglen fra rclone. Kopiér hele linjen, der starter med {\"access_token\"")
    try:
        d = json.loads(t[start:slut + 1])
    except ValueError as err:
        raise OneDriveFejl("Nøglen er ikke kopieret helt. Kopiér hele linjen fra { til }") from err
    if not d.get("refresh_token"):
        raise OneDriveFejl("Nøglen mangler refresh_token. Kør rclone authorize \"onedrive\" igen")
    return {"refresh_token": d["refresh_token"], "access_token": d.get("access_token", ""), "udloeb": 0}


def sti_url(sti: str) -> str:
    sti = "/".join(p for p in sti.replace("\\", "/").split("/") if p)
    return f"{GRAPH}/me/drive/root:/{urllib.parse.quote(sti)}"


class OneDrive:
    def __init__(self, noegle: dict, gem_noegle: Callable[[dict], None]) -> None:
        self.noegle = dict(noegle)
        self._gem = gem_noegle
        self._laas = threading.Lock()

    # ---------- nøgle ----------
    def _token(self) -> str:
        with self._laas:
            if self.noegle.get("access_token") and self.noegle.get("udloeb", 0) > time.time() + 120:
                return self.noegle["access_token"]
            body = urllib.parse.urlencode({
                "client_id": RCLONE_CLIENT_ID,
                "client_secret": _rclone_secret(),
                "grant_type": "refresh_token",
                "refresh_token": self.noegle["refresh_token"],
            }).encode()
            req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    d = json.loads(r.read())
            except urllib.error.HTTPError as err:
                tekst = err.read().decode(errors="replace")[:300]
                _LOGGER.error("OneDrive-nøglen kunne ikke fornyes: %s %s", err.code, tekst)
                raise OneDriveFejl("OneDrive-nøglen virker ikke længere. Kør rclone authorize \"onedrive\" "
                                   "igen og indsæt den nye nøgle under Følgeseddel → Konfigurer") from err
            except OSError as err:
                raise OneDriveFejl("Home Assistant kunne ikke komme i kontakt med Microsoft") from err
            self.noegle = {"access_token": d["access_token"],
                           "refresh_token": d.get("refresh_token") or self.noegle["refresh_token"],
                           "udloeb": time.time() + int(d.get("expires_in", 3600))}
            try:
                self._gem(dict(self.noegle))
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Kunne ikke gemme den fornyede OneDrive-nøgle")
            return self.noegle["access_token"]

    def _kald(self, url: str, method: str = "GET", data: bytes | None = None,
              headers: dict | None = None, auth: bool = True) -> tuple[int, bytes]:
        h = dict(headers or {})
        if auth:
            h["Authorization"] = f"Bearer {self._token()}"
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with _UDEN_OMDIR.open(req, timeout=120) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as err:
            if err.code in (301, 302, 303, 307, 308) and method == "GET" and err.headers.get("Location"):
                return self._kald(err.headers["Location"], "GET", auth=False)
            return err.code, err.read()
        except OSError as err:
            raise OneDriveFejl("Home Assistant kunne ikke komme i kontakt med OneDrive") from err

    # ---------- filer ----------
    def findes(self, sti: str) -> dict | None:
        kode, body = self._kald(sti_url(sti))
        if kode == 404:
            return None
        if kode != 200:
            raise OneDriveFejl(f"OneDrive svarede {kode} for {sti}")
        return json.loads(body)

    def hent(self, sti: str) -> bytes | None:
        kode, body = self._kald(sti_url(sti) + ":/content")
        if kode == 404:
            return None
        if kode != 200:
            raise OneDriveFejl(f"Kunne ikke hente {sti} fra OneDrive ({kode})")
        return body

    def gem(self, sti: str, data: bytes) -> dict:
        """Gemmer (overskriver) filen. Manglende mapper oprettes af OneDrive."""
        if len(data) <= SIMPEL_MAX:
            kode, body = self._kald(sti_url(sti) + ":/content", "PUT", data,
                                    {"Content-Type": "application/octet-stream"})
            if kode not in (200, 201):
                raise OneDriveFejl(f"Kunne ikke gemme {sti} i OneDrive ({kode})")
            return json.loads(body)
        kode, body = self._kald(sti_url(sti) + ":/createUploadSession", "POST",
                                json.dumps({"item": {"@microsoft.graph.conflictBehavior": "replace"}}).encode(),
                                {"Content-Type": "application/json"})
        if kode != 200:
            raise OneDriveFejl(f"Kunne ikke starte upload af {sti} ({kode})")
        upload_url = json.loads(body)["uploadUrl"]
        i, n = 0, len(data)
        while i < n:
            stk = data[i:i + BLOK]
            kode, body = self._kald(upload_url, "PUT", stk, {
                "Content-Length": str(len(stk)),
                "Content-Range": f"bytes {i}-{i + len(stk) - 1}/{n}"}, auth=False)
            if kode not in (200, 201, 202):
                raise OneDriveFejl(f"Upload af {sti} stoppede ({kode})")
            i += len(stk)
        return json.loads(body)

    def slet(self, sti: str) -> None:
        """Lægger filen i OneDrives papirkurv."""
        kode, _ = self._kald(sti_url(sti), "DELETE")
        if kode not in (204, 404):
            raise OneDriveFejl(f"Kunne ikke slette {sti} i OneDrive ({kode})")
