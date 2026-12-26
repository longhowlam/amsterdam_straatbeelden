# Amsterdam Panorama Beelden — API Onderzoek

Overzicht van de onderzochte openbare API's van Gemeente Amsterdam voor het opzoeken en downloaden van panoramabeelden (zowel vlakke perspectief-uitsnedes als volledige 360°-foto's).

Alle onderstaande endpoints zijn **openbaar toegankelijk zonder API-key** en live geverifieerd.

---

## Samenvatting

| Endpoint | Type | Doel |
| :--- | :--- | :--- |
| `https://map.data.amsterdam.nl/maps/panorama` | WMS / WFS (MapServer) | Kaartlaag en opnamelocaties opvragen; via WFS ook directe links naar 360°-foto's |
| `https://api.data.amsterdam.nl/panorama/thumbnail/` | REST API | Vlakke perspectief-uitsnede (JPEG) genereren en downloaden op coördinaten of `pano_id` |
| `https://api.data.amsterdam.nl/panorama/panoramas/` | REST API (HAL+JSON) | Uitgebreid zoeken/filteren door ~8,1 miljoen opnames + directe links naar volledige 360°-beelden |

> **Root endpoint:** `https://api.data.amsterdam.nl/panorama/` verwijst naar zowel `thumbnail` als `panoramas`.

---

## 1. WMS / WFS: `https://map.data.amsterdam.nl/maps/panorama`

Dit is een OGC MapServer-service voor de opnamelocaties en trajecten (laagnaam: `panorama_new`, onder groep `panorama opnamelocaties`).

### Aandachtspunten
* **Versienummer:** `version=1.1.12022` is ongeldig; MapServer valt daardoor automatisch terug op WMS `1.3.0`. Gebruik `version=1.1.1` of `version=1.3.0`.
* **Schaalbeperking (WMS):** De laag `panorama_new` tekent alleen tussen schaal `1:100` en `1:10.001` (`MinScaleDenominator=100`, `MaxScaleDenominator=10001`). Bij verder uitgezoomde `GetMap`-requests wordt een lege afbeelding teruggegeven.
* **Verplichte parameter bij WMS 1.3.0:** `styles=` (mag leeg zijn, maar moet aanwezig zijn).

### Ondersteunde parameters
* **Standaard WMS:**
  * `service=WMS`
  * `request`: `GetCapabilities`, `GetMap`, `GetFeatureInfo`, `GetLegendGraphic`
  * `version`: `1.3.0` of `1.1.1`
  * `layers`: `panorama_new` (of `panorama opnamelocaties`)
  * `styles`: leeg (`styles=`) of `default`
  * `crs` (WMS 1.3.0) / `srs` (WMS 1.1.1): `EPSG:28992`, `EPSG:4326`, `EPSG:3857`, `EPSG:4258`
  * `bbox`, `width` (max `4000`), `height` (max `4000`)
  * `format`: o.a. `image/png`, `image/jpeg`, `application/json`
* **Extra server-side filters (geverifieerd):**
  * `mission_year` — bijv. `mission_year=2022` (filtert op opnamejaar; zonder filter krijg je de meest recente opnames)
  * `mission_type` — bijv. `mission_type=woz` of `bi`

### WFS gebruiken op dezelfde URL (inclusief directe foto-URL's)
Met `service=WFS` retourneert dit endpoint GeoJSON met opnamelocaties, metadata (`year`, `timestamp`, `heading`, `pitch`, `roll`), de REST-`uri` én direct de download-`url` naar de volledige 360°-foto (`panorama_8000.jpg`):

```text
https://map.data.amsterdam.nl/maps/panorama?service=WFS&version=2.0.0&request=GetFeature&typeNames=panorama_new&count=5&outputFormat=geojson&mission_year=2022
```

---

## 2. Thumbnail API: `https://api.data.amsterdam.nl/panorama/thumbnail/`

Genereert een vlakke perspectief-uitsnede (`image/jpeg`) uit een 360°-panoramabeeld.

### Twee manieren om aan te roepen
1. **Op coördinaten:** `GET /panorama/thumbnail/?lat=52.3731&lon=4.8926` (WGS84) of `?x=...&y=...` (RD / EPSG:28992)
   * Retourneert standaard JSON met `pano_id`, de berekende `heading` en de afbeeldings-`url`.
   * Voeg `image_redirect=true` toe (of stuur header `Accept: image/*`) voor een HTTP `302`-redirect rechtstreeks naar de JPEG (geschikt voor `<img src=...>` of `curl -L`).
2. **Direct op `pano_id`:** `GET /panorama/thumbnail/{pano_id}/`
   * Retourneert direct `image/jpeg`.

### Ondersteunde parameters

| Parameter | Omschrijving | Standaard / Limiet |
| :--- | :--- | :--- |
| `lat`, `lon` | Zoek dichtstbijzijnde panorama (WGS84) | — |
| `x`, `y` | Zoek dichtstbijzijnde panorama (RD New / EPSG:28992) | — |
| `radius` | Zoekstraal in meters (bij coördinaten) | `20` (max `250`) |
| `timestamp_after` | Alleen opnames na deze datum (`yyyy-mm-dd`, bij coördinaten) | — |
| `timestamp_before` | Alleen opnames vóór deze datum (`yyyy-mm-dd`, bij coördinaten) | — |
| `image_redirect` | Redirect direct naar de JPEG (`true`) | uit (JSON) |
| `width` | Breedte van de uitsnede in pixels | `750` (max `1600`) |
| `fov` | Horizontaal gezichtsveld in graden | `80` (max `120`; max 20 px breedte per graad) |
| `heading` | Kijkrichting in graden (`0–360`, 0 = noord) | `0` |
| `horizon` | Fractie van het beeld onder de horizon | `0.3` |
| `aspect` | Beeldverhouding `breedte / hoogte` | `1.5` (min `1`) |

### Bekende bijzonderheden (quirks)
1. **Automatische `heading` bij coördinaten:** Wanneer je zoekt met `lat`/`lon` of `x`/`y`, berekent de API automatisch de kijkrichting vanaf de opnamepositie naar jouw coördinaat en **overschrijft** een zelf meegegeven `heading`. Wil je zelf de kijkrichting bepalen, gebruik dan het detail-endpoint `/panorama/thumbnail/{pano_id}/?heading=180`.
2. **Geen `mission_year` / `tags` filter:** `mission_year` en `tags` worden door `/panorama/thumbnail/` genegeerd. Gebruik voor jaarfiltering op `/thumbnail/` de parameters `timestamp_after` en `timestamp_before`, of zoek eerst een `pano_id` op via `/panorama/panoramas/`.

### Voorbeelden

Direct een thumbnail-JPEG downloaden op coördinaten (PowerShell / curl):
```powershell
curl.exe -L "https://api.data.amsterdam.nl/panorama/thumbnail/?lat=52.3731&lon=4.8926&radius=50&width=1200&fov=90&image_redirect=true" -o dam.jpg
```

Direct een uitsnede met eigen kijkrichting downloaden op `pano_id`:
```powershell
curl.exe "https://api.data.amsterdam.nl/panorama/thumbnail/TMX7316010203-002037_pano_0000_000704/?width=1200&fov=90&heading=180&horizon=0.3&aspect=1.5" -o dam_zuid.jpg
```

---

## 3. Panorama Metadata & Volledige 360°-beelden: `https://api.data.amsterdam.nl/panorama/panoramas/`

Dit endpoint bevat de volledige catalogus (ruim 8,1 miljoen opnames, inclusief opnames t/m 2025/2026) met uitgebreide ruimtelijke en temporele filters.

### Ondersteunde queryparameters

| Parameter | Omschrijving | Voorbeeld |
| :--- | :--- | :--- |
| `srid` | Coördinatensysteem: `4326` (WGS84) of `28992` (RD) | `srid=4326` |
| `near` | Punt als `<lon>,<lat>` (4326) of `<x>,<y>` (28992) | `near=4.8926,52.3731` |
| `radius` | Zoekstraal in meters rond `near` | `radius=50` |
| `bbox` | Bounding box als `<noordwest>,<zuidoost>` | `bbox=4.89,52.375,4.90,52.370` |
| `timestamp_after` | Opnames na ISO-datum (`yyyy-mm-dd`) | `timestamp_after=2022-01-01` |
| `timestamp_before` | Opnames vóór ISO-datum (`yyyy-mm-dd`) | `timestamp_before=2023-01-01` |
| `tags` | Kommagescheiden tags | `tags=mission-2022,mission-woz` |
| `newest_in_range` | Alleen de nieuwste opname binnen het afstandsinterval (`true`/`false`) | `newest_in_range=true` |
| `limit_results` | Limiet op totaal aantal resultaten (voor performance) | `limit_results=100` |
| `page_size`, `page` | Paginering | `page_size=20&page=1` |

Veelvoorkomende tags zijn o.a. `mission-2016` t/m `mission-2025`, `mission-bi`, `mission-woz`, `mission-dp`, `surface-land`, `mission-distance-5`.

### Beschikbare afbeeldingsformaten per panorama

Elk item onder `_embedded.panoramas` bevat directe links (gehost op `t1.data.amsterdam.nl`, openbaar als `image/jpeg`):

* **`equirectangular_full`** — volledige 360°-foto, 8000 px breed (`panorama_8000.jpg`, ca. 2–3 MB)
* **`equirectangular_medium`** — 4000 px breed (`panorama_4000.jpg`)
* **`equirectangular_small`** — 2000 px breed (`panorama_2000.jpg`)
* **`cubic_img_preview`** & **`cubic_img_pattern`** (`{z}/{f}/{y}/{x}.jpg`) — kubus-tiles voor 360°-viewers (zoals Marzipano)
* **`thumbnail`** — link naar `/panorama/thumbnail/{pano_id}/`
* **`adjacencies`** — nabijgelegen/aangrenzende panorama's

### Voorbeeld

Opnames uit 2022 binnen 50 meter van de Dam opzoeken:
```text
https://api.data.amsterdam.nl/panorama/panoramas/?near=4.8926,52.3731&srid=4326&radius=50&tags=mission-2022&page_size=5
```

---

## 4. Python-modules, Notebooks & Visualisaties

In deze repository staan de volgende scripts, notebooks en visualisaties om direct met deze API's aan de slag te gaan (zonder externe packages voor de basis-downloader; de notebooks gebruiken o.a. `PIL`, `matplotlib`, `torch`, `transformers`, `folium`, `umap-learn` en `plotly`):

* **`amsterdam_panorama.py`** — herbruikbare Python-module (én CLI-script) met o.a.:
  * `geocode_address(address)` — zet adressen/straten/postcodes om via PDOK Locatieserver v3.1 (WGS84 & RD).
  * `find_panoramas(...)` — zoekt opnames op WGS84 of RD met filters voor `radius`, `mission_year`, `tags`, `timestamp_after`/`timestamp_before` en `selection` (`"newest"` / `"nearest"`).
  * `download_panoramas(locations, output_dir, ...)` — downloadt automatisch thumbnails (`width`, `fov`, `heading="auto"` of lijst van kijkrichtingen, `horizon`, `aspect`) of volledige 360°-beelden (`equirectangular_full`/`medium`/`small`, `cubic_preview`) voor één of meerdere adressen, coördinaten of dicts, en slaat optioneel `metadata.json` op.
* **`amsterdam_panorama_demo.ipynb`** — interactief Jupyter notebook met uitgewerkte voorbeelden voor adressen, jaarfilters, WGS84/RD-coördinaten, 4-richtingen kompasviews, 360°-downloads én zero-shot beeldanalyse / embeddings met **Google SigLIP 2**.
* **`amsterdam_wijken_analyse.py`** & **`amsterdam_wijken_siglip_analyse.ipynb`** — hervatbare bulk-pipeline voor 7.500 gestratificeerde straatbeelden over alle 110 Amsterdamse wijken, parallelle thumbnail-downloads, batched SigLIP 2-scoring (Nederlands) en interactieve Folium-kaarten per kenmerk.
* **`amsterdam_straatbeelden_zoeken.ipynb`** — razendsnelle natural-language zoekmachine, image-to-image zoekfunctie, GPS-pinkaarten met foto-popups en interactieve 2D wijk-UMAP (Plotly Express) rechtstreeks op de opgeslagen 7.477 SigLIP 2-embeddings.
* **`build_standalone_dashboard.py`** & **`amsterdam_wijken_dashboard.html`** — genereert een 100% zelfstandige interactieve HTML-webapp met linker bedieningspaneel (kaarttype, SigLIP 2-kenmerk, stadsdeel-filter, top 5 wijken) en rechterpaneel met twee tabs (**Kaart & Wijken** incl. 7.477 subtiele punten met online thumbnail-hover + **README & Werkwijze**).
* **`amsterdam_wijken_app/`** — volledige, portable **React + TypeScript + Python FastAPI** webapplicatie met live natural-language prompt-zoeken via **Google SigLIP 2** op alle 7.477 embeddings (klaar voor zowel lokaal gebruik als directe deployment op een Linux VPS, mét of zonder Docker).

### Snel voorbeeld in Python

```python
from amsterdam_panorama import download_panoramas

resultaten = download_panoramas(
    locations=[
        "Dam 1, Amsterdam",
        (52.3752, 4.8840),
        {"x": 121394, "y": 487383, "label": "dam_rd"},
    ],
    output_dir="downloads",
    image_type="thumbnail",  # of 'equirectangular_full' / 'medium' / 'small'
    mission_year=2022,
    width=1200,
    fov=90,
    heading="auto",  # of bijv. [0, 90, 180, 270]
)
```

### Snel voorbeeld vanaf de command line

```powershell
python amsterdam_panorama.py "Dam 1, Amsterdam" "52.3752,4.8840" --year 2022 --width 1200 --output-dir downloads
```

---

## 5. Standalone Interactieve HTML-webapp (`amsterdam_wijken_dashboard.html`)

Voor directe verkenning zonder Python of Jupyter is er een **100% zelfstandige interactieve HTML-file** gemaakt: **`amsterdam_wijken_dashboard.html`** (~792 KB). Je kunt dit bestand direct in elke moderne browser openen (of hosten via GitHub Pages).

### Functionaliteit
* **Linker bedieningspaneel:**
  * **Kaarttype:** schakel tussen 4 openbare PDOK-basiskaarten zonder API-key (*PDOK Grijs*, *PDOK Pastel*, *PDOK Standaard*, *PDOK Luchtfoto*).
  * **Straatbeeld-kenmerk (SigLIP 2):** kies een van de 8 Nederlandse kenmerken (*historische bakstenen gebouwen*, *moderne glazen kantoortorens*, *een gracht met water en boten*, *bomen en groen*, *geparkeerde fietsen op straat*, *auto's en wegverkeer*, *een bouwplaats of steigers*, *woonhuizen of appartementen*).
  * **Punten & weergave:** schakel tussen **`Top matches`** (met slider voor het aantal best overeenkomende locaties, bijv. top 250), **`Alle (7.477)`** of **`Uit`**, plus transparantie-slider voor de wijkvlakken en een **stadsdeel-filter**.
  * **Legenda & klikbare Top 5 wijken:** directe kleurenschaal (5e–95e percentiel) en klikbare ranglijst om meteen naar een wijk te zoomen.
* **Rechterpaneel met twee tabs:**
  * **Tab 1 — `Kaart & Wijken`:** interactieve Leaflet Canvas-kaart met alle 110 Amsterdamse wijken (hover & klik tonen de volledige 8-kenmerken staafgrafiek) én de 7.477 gesampelde locaties (hover toont on-demand de live online Amsterdam Panorama-thumbnail + score; klik zet de popup vast met alle 8 individuele fotoscores en een link naar de `1200 px` versie).
  * **Tab 2 — `README & Werkwijze`:** ingebouwde Nederlandstalige toelichting op de datavergaring, gestratificeerde sampling, thumbnail-API en zero-shot scoring met Google SigLIP 2.

### Opnieuw genereren (na een nieuwe run of aangepaste labels)

```powershell
conda activate datascience
python build_standalone_dashboard.py --data-dir wijk_analyse_7500 -o amsterdam_wijken_dashboard.html
```

---

## 6. Webapplicatie met live SigLIP 2 Prompt-zoeken (`amsterdam_wijken_app/`)

Naast de statische standalone HTML-file staat in de zelfstandige subdirectory **`amsterdam_wijken_app/`** een volledige **React + TypeScript + Python FastAPI** webapplicatie. Deze biedt exact dezelfde kaart- en wijkanalyse als de standalone HTML, maar voegt een **live prompt-zoekveld** toe waarmee gebruikers vrij in het Nederlands of Engels door alle **7.477 Amsterdamse straatbeelden** kunnen zoeken.

### Wat zit erin?
* **React + TypeScript + Vite + Leaflet frontend (`amsterdam_wijken_app/frontend/`):**
  * Zelfde twee-koloms indeling met 4 PDOK-basiskaarten (*Grijs*, *Pastel*, *Standaard*, *Luchtfoto*), de 8 voorberekende SigLIP 2-kenmerken, `Top matches` / `Alle (7.477)` / `Uit`, wijk-dekking, stadsdeel-filter en klikbare Top 5 wijken.
  * **Vrij zoeken (prompt-box):** typ een willekeurige prompt (bijv. *"een brug over een gracht"*, *"gezellige terrasjes"*, *"tram in de straat"*, *"graffiti"*). Zowel alle **110 wijkvlakken** (gemiddelde prompt-score per wijk) als de **best matchende punten** op de kaart kleuren direct mee, inclusief live online Amsterdam Panorama-thumbnails op hover/klik.
  * **3 tabs rechts:** `Kaart & Wijken`, `Top resultaten` (top-24 thumbnail-galerij die bij klik naar die locatie op de kaart vliegt) en `README & Werkwijze`.
* **Python FastAPI + SigLIP 2 backend (`amsterdam_wijken_app/backend/`):**
  * Gebruikt **exact hetzelfde model** (`google/siglip2-base-patch16-naflex`) en dezelfde `logit_scale`/`logit_bias`/`sigmoid`-berekening als de opgeslagen `7.477 × 768` embeddings (`image_embeddings.npz`).
  * Geeft na opstarten automatisch `vision_model` vrij (`DROP_VISION_MODEL=true`, scheelt ~350 MB RAM op kleine VPS'en), gebruikt een in-memory LRU-cache (`256` prompts) en IP rate-limiting (`30` prompts/min).
  * **Slechts ~14 MB data nodig (`amsterdam_wijken_app/data/`):** alleen `image_embeddings.npz`, `siglip_scores.csv`, `wijk_samenvatting.csv` en `wijken.geojson` — de 7.477 lokale JPG-thumbnails hoeven **niet** mee naar de server.

---

### Heb je Docker echt nodig?

**Nee — Docker is volledig optioneel.**

In productie serveert **één enkel Python-proces** (`uvicorn` met FastAPI) zowel de `/api/*`-endpoints als de gebouwde React-frontend (`frontend/dist/`). Je hebt in productie dus geen aparte Node.js-server nodig en ook geen Docker.

| Methode | Voordelen | Wanneer kiezen? |
| :--- | :--- | :--- |
| **Zonder Docker (`venv` + `systemd`)** | Laagste RAM- en schijfverbruik (ideaal voor een kleine 2 GB VPS), geen Docker-kennis nodig, snelle updates met `git pull && systemctl restart`. | Als je een gewone Ubuntu/Debian VPS hebt en de boel zo simpel en licht mogelijk wilt houden. |
| **Met Docker (`docker compose`)** | 100% reproduceerbaar op elke Linux-distro, geen gedoe met Python/Node-versies op de host, en via `--profile https` binnen 1 minuut automatische HTTPS met Caddy. | Als je Docker al gebruikt op je VPS of de app eenvoudig tussen servers/cloudproviders wilt verhuizen. |

---

### A. Lokaal draaien (Windows / macOS / Linux)

#### 1. Data klaarzetten (~14 MB, eenmalig)
```powershell
python amsterdam_wijken_app\scripts\prepare_data.py
```

#### 2. Optie 1 — Alles in één commando (productie-modus)
Bouw de frontend één keer en laat FastAPI zowel de API als de React-app serveren:
```powershell
cd amsterdam_wijken_app\frontend
npm install
npm run build

cd ..\backend
conda activate datascience
# (eenmalig indien nog niet aanwezig: pip install fastapi "uvicorn[standard]")
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open **`http://127.0.0.1:8000`** in je browser.

#### 3. Optie 2 — Development-modus (met Vite hot reload)
Start de backend in terminal 1:
```powershell
conda activate datascience
cd amsterdam_wijken_app\backend
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
Start de React dev-server in terminal 2 (stuurt `/api/*` automatisch door naar poort `8000`):
```powershell
cd amsterdam_wijken_app\frontend
npm run dev
```
Open **`http://localhost:5173`** in je browser.

---

### B. Draaien op een Linux VPS — ZONDER Docker (Ubuntu / Debian)

**Minimale VPS-specificaties:** min. **2 GB RAM** (+ 2 GB swap), aanbevolen **4 GB RAM**, 2 vCPU (~€4–€7/mnd bijv. Hetzner CX22) en ~3 GB vrije schijfruimte.

#### Stap 1 — Kopieer de map `amsterdam_wijken_app/` naar je VPS
Via Git clone of rechtstreeks met `scp`/`rsync` (inclusief `amsterdam_wijken_app/data/`, ~14 MB):
```bash
rsync -avz --exclude 'frontend/node_modules' --exclude 'frontend/dist' \
  amsterdam_wijken_app/ user@jouw-vps-ip:/opt/amsterdam_wijken_app/
```

#### Stap 2 — Installeer Python & Node.js op de VPS en bouw de frontend
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip nodejs npm

cd /opt/amsterdam_wijken_app/frontend
npm ci
npm run build
# Tip: je kunt frontend/dist ook lokaal bouwen en meekopiëren; dan is Node.js op de VPS niet eens nodig!
```

#### Stap 3 — Maak een Python `venv` en installeer CPU-only PyTorch + backend
```bash
cd /opt/amsterdam_wijken_app
python3 -m venv .venv
source .venv/bin/activate

# CPU-only PyTorch voorkomt een ~2,5 GB CUDA-download
pip install --upgrade pip
pip install --extra-index-url https://download.pytorch.org/whl/cpu torch==2.6.0+cpu
pip install -r backend/requirements.txt

cp .env.example .env
```

#### Stap 4 — Test direct en maak er een `systemd`-service van
Snelle test:
```bash
cd /opt/amsterdam_wijken_app/backend
/opt/amsterdam_wijken_app/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```
*(De eerste keer wordt `google/siglip2-base-patch16-naflex` eenmalig in de Hugging Face cache opgeslagen; daarna start de app in ~3–5 seconden.)*

Om de app blijvend op de achtergrond te laten draaien (en automatisch te herstarten na een reboot), maak `/etc/systemd/system/amsterdam-wijken.service`:
```ini
[Unit]
Description=Amsterdamse Wijken SigLIP 2 Webapp
After=network.target

[Service]
Type=simple
User=www-data
WorkingDirectory=/opt/amsterdam_wijken_app/backend
EnvironmentFile=/opt/amsterdam_wijken_app/.env
Environment=HF_HOME=/opt/amsterdam_wijken_app/.hf_cache
Environment=DATA_DIR=/opt/amsterdam_wijken_app/data
Environment=STATIC_DIR=/opt/amsterdam_wijken_app/frontend/dist
ExecStart=/opt/amsterdam_wijken_app/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --proxy-headers --forwarded-allow-ips=*
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```
Activeer en start de service:
```bash
sudo mkdir -p /opt/amsterdam_wijken_app/.hf_cache
sudo chown -R www-data:www-data /opt/amsterdam_wijken_app
sudo systemctl daemon-reload
sudo systemctl enable --now amsterdam-wijken
sudo systemctl status amsterdam-wijken
```

#### Stap 5 — Publiek bereikbaar maken met automatische HTTPS (Caddy, 2 minuten werk)
Installeer [Caddy](https://caddyserver.com/docs/install) op Ubuntu/Debian (`sudo apt install -y caddy`) en zet in `/etc/caddy/Caddyfile`:
```caddyfile
wijken.jouwdomein.nl {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8000
}
```
Herlaad Caddy (`sudo systemctl reload caddy`) en je app is direct voor iedereen bereikbaar via **`https://wijken.jouwdomein.nl`** met automatisch vernieuwd Let's Encrypt SSL-certificaat. *(Heb je geen eigen domein? Laat Uvicorn dan op `--host 0.0.0.0 --port 8000` luisteren en open poort 8000 in `ufw`.)*

---

### C. Draaien op een Linux VPS — MET Docker (optioneel)

Als je liever containers gebruikt, staan `Dockerfile`, `docker-compose.yml` en `Caddyfile` al klaar in `amsterdam_wijken_app/`:

```bash
cd amsterdam_wijken_app
cp .env.example .env

# Direct op poort 8000 (HTTP):
docker compose up -d --build

# Of met eigen domein + automatische HTTPS (zet eerst APP_DOMAIN=wijken.jouwdomein.nl in .env):
docker compose --profile https up -d --build
```

Zie ook [amsterdam_wijken_app/README.md](amsterdam_wijken_app/README.md) voor alle omgevingsvariabelen en troubleshooting.


