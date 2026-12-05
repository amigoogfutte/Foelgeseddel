"""Læser en følgeseddel (tekst fra iPhonens tekstgenkendelse) efter de samme regler som
Sagsarkiv - Tommestokken på pc'en: sagsnummer, dato og leverandør.

Ingen Home Assistant-afhængigheder, så filen kan testes alene.
"""

from __future__ import annotations

import re
from datetime import date

MAANEDER = ["januar", "februar", "marts", "april", "maj", "juni",
            "juli", "august", "september", "oktober", "november", "december"]
_MD_KORT = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "maj": 5, "may": 5, "jun": 6, "jul": 7,
            "aug": 8, "sep": 9, "okt": 10, "oct": 10, "nov": 11, "dec": 12}

# Kendte leverandører fra start: navn -> nøgleord (små bogstaver). Flere læres, når sedler gemmes.
STANDARD_LEVERANDOERER = [
    {"navn": "Davidsen", "ord": ["davidsen"], "cvr": []},
    {"navn": "Bygma", "ord": ["bygma"], "cvr": []},
    {"navn": "STARK", "ord": ["stark", "starkgroup", "stark.dk"], "cvr": []},
    {"navn": "XL-BYG", "ord": ["xl-byg", "xlbyg", "xl byg"], "cvr": []},
    {"navn": "Johannes Fog", "ord": ["johannes fog", "fog.dk"], "cvr": []},
    {"navn": "Carl Ras", "ord": ["carl ras", "carlras"], "cvr": []},
    {"navn": "Bauhaus", "ord": ["bauhaus"], "cvr": []},
    {"navn": "Silvan", "ord": ["silvan"], "cvr": []},
    {"navn": "Jem & Fix", "ord": ["jem & fix", "jem&fix", "jemogfix", "jem og fix"], "cvr": []},
    {"navn": "Harald Nyborg", "ord": ["harald nyborg"], "cvr": []},
    {"navn": "Sanistål", "ord": ["sanistål", "sanistaal", "sanistal"], "cvr": []},
    {"navn": "Ahlsell", "ord": ["ahlsell"], "cvr": []},
    {"navn": "Solar", "ord": ["solar a/s", "solar.dk"], "cvr": []},
    {"navn": "Würth", "ord": ["würth", "wurth", "wuerth"], "cvr": []},
    {"navn": "Beslag-Experten", "ord": ["beslag-experten", "beslagexperten"], "cvr": []},
    {"navn": "Rationel", "ord": ["rationel"], "cvr": []},
    {"navn": "VELUX", "ord": ["velux"], "cvr": []},
    {"navn": "Byggecentrum", "ord": ["byggecentrum"], "cvr": []},
]
# Eget firma – står på alle sedler som modtager og må aldrig blive "leverandør".
STANDARD_IGNORER = ["mogens knudsen", "tømrermester mogens knudsen", "jcf"]

SAG_ORD = r"(deres\s*ref|jeres\s*ref|rekv(?:isition)?(?:\s*nr)?|sags?\s*nr|sagsnummer|sag|projekt(?:\s*nr)?|ref(?:erence)?\s*nr|ordre\s*ref|byggeplads)"


def ret_ocr(tekst: str) -> str:
    """Typiske fejl fra tekstgenkendelsen inde i tal: O→0, l/I/|→1."""
    def tal(m: re.Match) -> str:
        return m.group(0).translate(str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1"}))
    return re.sub(r"(?<![A-Za-zÆØÅæøå])[\dOolI|]{1,4}(?:[-./,][\dOolI|]{1,4}){1,2}(?![A-Za-zÆØÅæøå])",
                  lambda m: tal(m) if re.search(r"\d", m.group(0)) else m.group(0), tekst)


# ---------------------------------------------------------------- sagsnummer

def find_sag(tekst: str, cifre: int = 5, kendte: list[str] | None = None) -> tuple[str, str]:
    """Returnerer (sagsnummer, hvordan) – hvordan er 'ord', 'timer', 'eneste' eller ''."""
    kendte = [k for k in (kendte or []) if k]
    linjer = [l.strip() for l in tekst.splitlines()]
    num = re.compile(rf"(?<![\d-])(\d{{{cifre}}})(?![\d])")

    # 1) Ved ord som "Deres ref.", "Rekv.", "Sag" – på samme linje eller linjen under.
    for i, l in enumerate(linjer):
        m = re.search(SAG_ORD + r"\.?\s*[:.#]?\s*(.*)$", l, re.I)
        if not m:
            continue
        for kandidat in (m.group(2), linjer[i + 1] if i + 1 < len(linjer) else ""):
            n = num.search(kandidat)
            if n:
                return n.group(1), "ord"

    alle = [m.group(1) for m in num.finditer(tekst)]
    # Ikke postnumre/telefon: 5 cifre efterfulgt af bynavn er sjældent; men CVR/tlf er 8 cifre og fanges ikke.
    unikke = list(dict.fromkeys(alle))
    # 2) Et tal, der er en åben sag i JCF Timer.
    for u in unikke:
        if u in kendte:
            return u, "timer"
    # 3) Det eneste 5-cifrede tal på sedlen.
    if len(unikke) == 1:
        return unikke[0], "eneste"
    return "", ""


# ---------------------------------------------------------------- dato

def _aar(a: int) -> int:
    return a + 2000 if a < 100 else a


def _lav_dato(d: int, m: int, a: int) -> date | None:
    try:
        x = date(_aar(a), m, d)
    except ValueError:
        return None
    if not 2015 <= x.year <= 2045:
        return None
    return x


_DATO_MOENSTRE = [
    # 2026-04-06
    (re.compile(r"(?<!\d)(20\d\d)-(\d{1,2})-(\d{1,2})(?!\d)"), lambda g: _lav_dato(int(g[2]), int(g[1]), int(g[0]))),
    # 06-04-2026, 6.4.26, 06,04,26, 6/4-26, 6/4/26
    (re.compile(r"(?<![\d,.])(\d{1,2})\s?[-./,]\s?(\d{1,2})\s?[-./,]\s?(\d{4}|\d{2})(?![\d,]\d)"),
     lambda g: _lav_dato(int(g[0]), int(g[1]), int(g[2]))),
    # 6/4 2026
    (re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})\s+(20\d\d)(?!\d)"), lambda g: _lav_dato(int(g[0]), int(g[1]), int(g[2]))),
    # 6. april 2026, 6 apr. 26, 06-apr-26
    (re.compile(r"(?<!\d)(\d{1,2})\.?[\s-]*([a-zæøå]{3,9})\.?[\s-]*(\d{4}|\d{2})(?!\d)", re.I),
     lambda g: _lav_dato(int(g[0]), _MD_KORT.get(g[1][:3].lower(), 0), int(g[2])) if g[1][:3].lower() in _MD_KORT else None),
]

_DATO_POINT = [
    (r"lever|afsendt|afhent|udlever", 5),
    (r"følgeseddel|foelgeseddel|følgesedel|pakkeseddel", 4),
    (r"dato", 3),
    (r"ordre|bestil", 1),
    (r"forfald|betal|rykker", -4),
]


def find_dato(tekst: str) -> tuple[date | None, bool]:
    """Bedste dato på sedlen – leveringsdato foretrækkes. (dato, fundet_på_sedlen)."""
    tekst = ret_ocr(tekst)
    bedst: tuple[int, int, date] | None = None
    for nr, linje in enumerate(tekst.splitlines()):
        for rx, lav in _DATO_MOENSTRE:
            for m in rx.finditer(linje):
                foran = linje[: m.start()]
                # Priser som 64,00 og kontonumre forveksles ikke: kræver skilletegn mellem alle dele (sikret i mønsteret).
                d = lav(m.groups())
                if not d:
                    continue
                point = 0
                for ord_, p in _DATO_POINT:
                    if re.search(ord_, foran, re.I):
                        point = max(point, p) if p > 0 else min(point, p)
                if point == 0 and nr > 0:
                    # Ord kan stå på linjen over ("Leveringsdato" / "06-04-26")
                    forrige = tekst.splitlines()[nr - 1]
                    for ord_, p in _DATO_POINT:
                        if re.search(ord_, forrige, re.I) and not re.search(r"\d", forrige):
                            point = p - 1 if p > 0 else p
                            break
                kandidat = (point, -nr, d)
                if bedst is None or kandidat[:2] > bedst[:2]:
                    bedst = kandidat
    # 060426 lige efter "Dato"
    if bedst is None:
        m = re.search(r"dato\s*[:.]?\s*(\d{2})(\d{2})(\d{2})(?!\d)", tekst, re.I)
        if m:
            d = _lav_dato(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if d:
                return d, True
    return (bedst[2], True) if bedst else (None, False)


def tolk_dato(s: str) -> date | None:
    """Dato skrevet af brugeren i genvejen (alle de samme formater + 'i dag')."""
    s = (s or "").strip()
    if not s:
        return None
    if s.lower() in ("i dag", "idag", "dags dato"):
        return date.today()
    s = ret_ocr(s)
    for rx, lav in _DATO_MOENSTRE:
        m = rx.search(s)
        if m:
            d = lav(m.groups())
            if d:
                return d
    m = re.fullmatch(r"(\d{2})(\d{2})(\d{2}|\d{4})", s)
    if m:
        return _lav_dato(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    # iPhone-format som "4. dec. 2026 kl. 07.15"
    m = re.search(r"(\d{1,2})\.?\s*([a-zæøå]{3,9})\.?\s*(\d{4})", s, re.I)
    if m and m.group(2)[:3].lower() in _MD_KORT:
        return _lav_dato(int(m.group(1)), _MD_KORT[m.group(2)[:3].lower()], int(m.group(3)))
    return None


# ---------------------------------------------------------------- leverandør

_SELSKAB = re.compile(r"^(.{2,40}?)[\s,]+(a/s|aps|i/s|ivs|k/s|p/s|a\.m\.b\.a\.|amba)\b", re.I)


def _fin(navn: str) -> str:
    navn = re.sub(r"\s+", " ", navn).strip(" .,-:;")
    if navn.isupper() and len(navn) > 4:
        navn = navn.title()
    return navn[:40]


def find_leverandoer(tekst: str, kendte: list[dict], ignorer: list[str]) -> tuple[str, str]:
    """(navn, hvordan) – hvordan er 'kendt', 'web', 'selskab', 'linje' eller ''."""
    lav = tekst.lower()
    ign = [i.lower() for i in ignorer if i]

    def ignoreret(s: str) -> bool:
        s = s.lower()
        return any(i in s for i in ign)

    # 1) Kendt leverandør: CVR-nummer, navn eller nøgleord.
    cvr_paa_sedlen = set(re.findall(r"(?<!\d)(\d{8})(?!\d)", re.sub(r"(?<=\d) (?=\d)", "", tekst)))
    for lev in kendte:
        if any(c in cvr_paa_sedlen for c in lev.get("cvr", [])):
            return lev["navn"], "kendt"
    bedst = None
    for lev in kendte:
        for o in [lev["navn"].lower()] + [x.lower() for x in lev.get("ord", [])]:
            if len(o) < 3:
                continue
            m = re.search(r"(?<![a-zæøå])" + re.escape(o) + r"(?![a-zæøå])", lav)
            if m and (bedst is None or m.start() < bedst[0]):
                bedst = (m.start(), lev["navn"])
    if bedst:
        return bedst[1], "kendt"

    # 2) Hjemmeside / e-mail: www.davidsen.dk → Davidsen
    for m in re.finditer(r"(?:www\.|@)([a-z0-9æøå-]{3,30})\.(?:dk|com|se|de|no|eu)\b", lav):
        dom = m.group(1)
        if not ignoreret(dom) and dom not in ("gmail", "hotmail", "outlook", "live", "mail", "icloud"):
            return _fin(dom.replace("-", " ").title()), "web"

    linjer = [l.strip() for l in tekst.splitlines() if l.strip()]
    # 3) Første linje med A/S, ApS …
    for l in linjer[:25]:
        m = _SELSKAB.search(l)
        if m and not ignoreret(l):
            return _fin(m.group(1)), "selskab"
    # 4) Første linje med et rigtigt ord
    stop = re.compile(r"følgeseddel|foelgeseddel|pakkeseddel|faktura|ordre|side\s*\d|dato|kunde|levering|tlf|telefon|cvr|att\.?|kopi", re.I)
    for l in linjer[:10]:
        if ignoreret(l) or stop.search(l):
            continue
        if re.search(r"[A-Za-zÆØÅæøå]{4,}", l) and not re.search(r"\d{3,}", l):
            return _fin(l), "linje"
    return "", ""


def laer_leverandoer(navn: str, tekst: str, kendte: list[dict]) -> list[dict]:
    """Husk leverandøren (navn + CVR + hjemmeside fra sedlen) til næste gang."""
    navn = _fin(navn)
    if not navn or navn == "?":
        return kendte
    lev = next((k for k in kendte if k["navn"].lower() == navn.lower()), None)
    if lev is None:
        lev = {"navn": navn, "ord": [], "cvr": []}
        kendte = kendte + [lev]
    lav = tekst.lower()
    # CVR lige efter "CVR"/"SE"
    for m in re.finditer(r"(?:cvr|se)[\s.\-:nr]*?(\d{2}\s?\d{2}\s?\d{2}\s?\d{2})(?!\d)", lav):
        c = m.group(1).replace(" ", "")
        if c not in lev["cvr"]:
            lev["cvr"].append(c)
            break
    for m in re.finditer(r"www\.([a-z0-9æøå-]{3,30}\.(?:dk|com|se|de|no|eu))\b", lav):
        if navn.lower().split()[0] in m.group(1) and m.group(1) not in lev["ord"]:
            lev["ord"].append(m.group(1))
    lev["cvr"] = lev["cvr"][:5]
    lev["ord"] = lev["ord"][:8]
    return kendte


# ---------------------------------------------------------------- sti

def sikkert_navn(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", s or "")
    return re.sub(r"\s+", " ", s).strip(" .")[:60]


def ren_sag(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"^(sag|sagsnr|sagsnummer)\.?\s*", "", s, flags=re.I)
    return sikkert_navn(s)


def stier(leverandoer: str, d: date, sag: str) -> dict:
    """Samme mappe-kombination som Tommestokken:
    År/måned/Sag 12345.pdf   eller   År/måned/Uden sagsnummer/Leverandør dd-mm-åååå.pdf"""
    maaned = f"{d.year}/{MAANEDER[d.month - 1]}"
    sag = ren_sag(sag)
    if sag:
        mappe = maaned                      # ingen ekstra Sag-mappe – filen hedder sagsnummeret
        fil = f"Sag {sag}.pdf"
    else:
        mappe = f"{maaned}/Uden sagsnummer"
        fil = f"{sikkert_navn(leverandoer) or 'Ukendt leverandør'} {d.strftime('%d-%m-%Y')}.pdf"
    return {"mappe": mappe, "fil": fil, "sti": f"{mappe}/{fil}"}


def bogmaerke(leverandoer: str, d: date) -> str:
    return f"{_fin(leverandoer) or 'Ukendt leverandør'} {d.strftime('%d-%m-%Y')}"
