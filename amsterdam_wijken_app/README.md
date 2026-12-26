# Amsterdamse Wijken in Beeld — React + FastAPI + SigLIP 2 Webapp

Zelfstandige, portable webapplicatie om alle **110 Amsterdamse wijken** en **7.477 gesampelde straatbeelden** interactief te verkennen — zowel op de 8 voorberekende kenmerken als met **vrije natural-language prompts** via **Google SigLIP 2** (`google/siglip2-base-patch16-naflex`).

## Architectuur
- **Frontend (`frontend/`):** React 18 + TypeScript + Vite + Leaflet (één gedeelde Canvas-renderer voor 60 FPS met 7.477 punten, live online Amsterdam Panorama-thumbnails op hover/klik, 4 PDOK-basiskaarten zonder API-key, Top-24 galerij en README-tab).
- **Backend (`backend/`):** Python FastAPI + Uvicorn. Laadt de voorberekende `7.477 × 768` embeddings (`image_embeddings.npz`) in RAM, embedt gebruikersprompts met exact hetzelfde SigLIP 2-model (`get_text_features` + `logit_scale` + `logit_bias` + `sigmoid`), en aggregeert binnen ~100–200 ms zowel alle 7.477 puntscores als de 110 wijkgemiddelden.
- **Data (`data/`):** slechts **~14 MB** (`image_embeddings.npz`, `siglip_scores.csv`, `wijk_samenvatting.csv`, `wijken.geojson`). Lokale JPG-thumbnails zijn niet nodig op de server.

---

## Heb je Docker echt nodig?

**Nee — Docker is volledig optioneel.**

In productie serveert **één enkel Python-proces** (`uvicorn` met FastAPI) zowel de `/api/*`-endpoints als de gebouwde React-frontend (`frontend/dist/`). Je hebt in productie geen Node.js-server en geen Docker nodig.

| Aanpak | Voordelen | Wanneer kiezen? |
| :--- | :--- | :--- |
| **Zonder Docker (`venv` + `systemd`)** | Laagste RAM- en schijfverbruik (~200–300 MB minder overhead op een kleine 2 GB VPS), geen Docker-kennis nodig, snelle updates via `git pull && systemctl restart`. | Beste keuze voor een standaard Ubuntu/Debian VPS als je de setup zo licht en direct mogelijk wilt houden. |
| **Met Docker (`docker compose`)** | 100% reproduceerbaar op elke Linux-distro zonder Python/Node-versieconflicten, en met `--profile https` binnen 1 minuut automatische HTTPS via Caddy. | Beste keuze als je Docker al gebruikt of de app moeiteloos tussen VPS'en/cloudproviders wilt verhuizen. |

**Minimale VPS-specificaties:** min. **2 GB RAM** (+ 2 GB swap), aanbevolen **4 GB RAM**, 2 vCPU (bijv. Hetzner CX22) en ~3 GB vrije schijfruimte.

---

## 1. Lokaal draaien (Windows / macOS / Linux)

### Stap A — Data klaarzetten (~14 MB, eenmalig)
```bash
python scripts/prepare_data.py
```

### Optie 1 — Alles in één proces (productie-modus)
Bouw de React-bundel één keer; FastAPI serveert daarna automatisch zowel `/api/*` als `/`:
```bash
cd frontend
npm install
npm run build

cd ../backend
# Activeer je omgeving (bijv. `conda activate datascience`)
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open **`http://127.0.0.1:8000`** in je browser.

### Optie 2 — Development-modus (met hot reload)
Terminal 1 (Python backend):
```bash
cd backend
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
Terminal 2 (React + Vite dev server, proxyt `/api/*` naar poort `8000`):
```bash
cd frontend
npm install
npm run dev
```
Open **`http://localhost:5173`** in je browser.

---

## 2. Draaien op een Linux VPS — ZONDER Docker (Ubuntu / Debian)

### Stap 1 — Kopieer `amsterdam_wijken_app/` naar je VPS
Zorg dat de 4 bestanden (~14 MB) in `data/` meekomen:
```bash
rsync -avz --exclude 'frontend/node_modules' --exclude 'frontend/dist' \
  amsterdam_wijken_app/ user@jouw-vps-ip:/opt/amsterdam_wijken_app/
```
*(Tip: bouw je `frontend/dist` al lokaal met `npm run build` en kopieer je die mee, dan hoef je op de VPS helemaal geen Node.js/npm te installeren.)*

### Stap 2 — Bouw de frontend op de VPS (sla over als je `frontend/dist` al meenam)
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip nodejs npm

cd /opt/amsterdam_wijken_app/frontend
npm ci
npm run build
```

### Stap 3 — Python `venv` + CPU-only PyTorch installeren
```bash
cd /opt/amsterdam_wijken_app
python3 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip
pip install --extra-index-url https://download.pytorch.org/whl/cpu torch==2.6.0+cpu
pip install -r backend/requirements.txt

cp .env.example .env
```

### Stap 4 — Blijvend draaien met `systemd`
Maak `/etc/systemd/system/amsterdam-wijken.service`:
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
*(Zonder reverse proxy/domein vervang je `--host 127.0.0.1` door `--host 0.0.0.0`.)*

Start en controleer de service:
```bash
sudo mkdir -p /opt/amsterdam_wijken_app/.hf_cache
sudo chown -R www-data:www-data /opt/amsterdam_wijken_app
sudo systemctl daemon-reload
sudo systemctl enable --now amsterdam-wijken
sudo journalctl -u amsterdam-wijken -f
```
Check of het model geladen is:
```bash
curl http://127.0.0.1:8000/api/health
```

### Stap 5 — Optioneel: automatische HTTPS met Caddy (eigen domein)
Laat een DNS `A`-record van je domein (bijv. `wijken.jouwdomein.nl`) naar het VPS-IP wijzen, installeer Caddy (`sudo apt install -y caddy`) en zet in `/etc/caddy/Caddyfile`:
```caddyfile
wijken.jouwdomein.nl {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8000
}
```
Herlaad Caddy:
```bash
sudo systemctl reload caddy
```
De app is nu voor iedereen bereikbaar op `https://wijken.jouwdomein.nl` met automatisch Let's Encrypt SSL.

---

## 3. Draaien op een Linux VPS — MET Docker (optioneel)

### Starten op poort 8000 (HTTP)
```bash
cd amsterdam_wijken_app
cp .env.example .env
docker compose up -d --build
```
De eerste keer downloadt de container het SigLIP 2-model eenmalig naar het Docker-volume `hf_cache`. Daarna is de hele app bereikbaar op `http://<vps-ip>:8000`.

### Publiek serveren met automatische HTTPS (Caddy container)
1. Laat een DNS `A`-record van je domein naar het IP-adres van je VPS wijzen.
2. Zet `APP_DOMAIN=wijken.jouwdomein.nl` (en eventueel `APP_PORT=127.0.0.1:8000`) in `.env`.
3. Start met het HTTPS-profiel:
```bash
docker compose --profile https up -d --build
```

---

## 4. Configuratie (`.env`) & Tests

| Variabele | Standaard | Omschrijving |
| :--- | :--- | :--- |
| `DATA_DIR` | `./data` | Map met de 4 databestanden (`image_embeddings.npz`, CSV's, GeoJSON) |
| `MODEL_ID` | `google/siglip2-base-patch16-naflex` | Hugging Face model-ID (moet overeenkomen met de embeddings) |
| `DROP_VISION_MODEL` | `true` | Geeft de vision-encoder na laden vrij (~350 MB RAM-besparing) |
| `LOCAL_FILES_ONLY` | `false` | Zet op `true` voor volledig offline opstarten uit lokale HF-cache |
| `PROMPT_CACHE_SIZE` | `256` | Aantal prompts in de in-memory LRU-cache |
| `RATE_LIMIT_PER_MINUTE` | `30` | Max. aantal `POST /api/search` verzoeken per IP per minuut (`0` = uit) |
| `MAX_PROMPT_LENGTH` | `200` | Maximale lengte van een gebruikersprompt |

### Backend-tests draaien
```bash
cd backend
pytest -v tests/test_api.py
```
