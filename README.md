# Følgeseddel

Fotografér en følgeseddel på iPhonen, og læg den i **Sagsarkiv – Tommestokken**s følgeseddel-mappe i OneDrive, i præcis samme mappe-kombination som pc-programmet:

```
Følgesedler/
  2026/
    december/
      Sag 13840.pdf              ← den nye seddel sættes bagerst, med bogmærke
      Uden sagsnummer/
        Bygma 04-12-2026.pdf
```

- **Genvejen på iPhonen** tager billedet og læser teksten (iPhonens egen tekstgenkendelse).
- **Home Assistant** logger selv ind på OneDrive, henter sagens PDF, sætter sedlen bagerst og gemmer den igen. Telefonen skal ikke ind i OneDrive.
- **Home Assistant** finder leverandør, dato og sagsnummer med Tommestokkens regler, slår sagen op i JCF Timer, og sætter siden ind i sagens PDF.
- Du godkender eller retter de tre felter, før der gemmes.
- Leverandører læres (navn, hjemmeside og CVR), når du gemmer.

Fanen **Sedler** søger i *hele* arkivet: Home Assistant læser Tommestokkens `foelgesedler-register.json` i OneDrive (opdateres med **Opdatér register** i Tommestokken). Sedler fra telefonen, som registret ikke har endnu, vises også. Tryk på en seddel for at rette leverandør, dato eller sag (som 'Ret seddel' i Tommestokken: ændres sag eller dato, flyttes siden til den rigtige sags-PDF, og registret rettes med) eller åbne PDF'en.

Hver bruger i Home Assistant har sine egne leverandører.

## Installation

1. Home Assistant → **Marketplace** (HACS) → ⋮ → **Brugerdefinerede repositories** → tilføj `https://github.com/amigoogfutte/Foelgeseddel` som type **Integration**.
2. Installer **Følgeseddel** og genstart Home Assistant.
3. Indstillinger → Enheder og tjenester → **Tilføj integration** → *Følgeseddel*.
4. **Forbind OneDrive:** På pc'en: hent [rclone](https://rclone.org/downloads/), kør `rclone authorize "onedrive"` og log ind. Kopiér linjen med `access_token`. I Home Assistant: Følgeseddel → **Konfigurer** → indsæt nøglen og stien til mappen (fx `1mk Ondrive/Følgeseddel`). Nøglen fornyes af sig selv.

Appen ligger i sidemenuen under **Følgeseddel** og på `https://<din-home-assistant>/foelgeseddel-start`. Under fanen **Genvejen** står vejledningen til genvejen med dine egne adresser udfyldt, så du kan kopiere dem.

## API (bruges af genvejen)

Alle kræver `Authorization: Bearer <langtidsadgangstoken>`.

| Adresse | Ind | Ud |
| --- | --- | --- |
| `POST /api/foelgeseddel/laes` | JSON `{"tekst"}` | `leverandoer`, `dato`, `sag` + færdige spørgsmål `spm_leverandoer`, `spm_dato`, `spm_sag` |
| `POST /api/foelgeseddel/sti` | JSON `{"leverandoer","dato","sag"}` | `mappe`, `fil`, `sti` (i forhold til Følgesedler-mappen) |
| `GET /api/foelgeseddel/arkiv?q=&lev=&aar=` | – | Søgning i hele arkivet |
| `POST /api/foelgeseddel/ret` | JSON `sti`, `side`, `leverandoer`, `dato`, `sag` | Sedlens nye `sti` og `side` |
| `POST /api/foelgeseddel/arkiver` | Formular: `billede` (JPEG/PNG/PDF), `leverandoer`, `dato`, `sag` | JSON `besked`, `sti`, `side`, `sider` – gemt direkte i OneDrive |
| `POST /api/foelgeseddel/gem` (gammel) | Formular: `billede` (JPEG/PNG/PDF), `eksisterende` (sagens PDF, hvis den findes), `leverandoer`, `dato`, `sag` | Den samlede PDF |

Husk **Opdatér register** i Tommestokken på pc'en, så de nye sider kan søges frem der.

PDF'erne samles med [pypdf](https://github.com/py-pdf/pypdf) (BSD).
