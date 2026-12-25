"""Module voor het opzoeken en downloaden van Amsterdamse panoramabeelden.

Deze module gebruikt uitsluitend de Python-standaardbibliotheek (geen externe
packages vereist) en combineert:

1. **PDOK Locatieserver v3.1** — om Nederlandse/Amsterdamse adressen (of
   postcodes/straten) zonder API-key om te zetten naar WGS84- en RD-coördinaten.
2. **Gemeente Amsterdam Panorama API** (`api.data.amsterdam.nl/panorama/`) —
   om panoramabeelden op te zoeken en te downloaden als:
   - vlakke perspectief-uitsnede (`thumbnail`), met controle over `width`,
     `fov`, `heading`, `horizon` en `aspect`;
   - volledige 360°-foto (`equirectangular_full` / `medium` / `small`);
   - kubus-preview (`cubic_preview`).

Voorbeeldgebruik als module::

    from amsterdam_panorama import download_panoramas

    resultaten = download_panoramas(
        locations=[
            "Dam 1, Amsterdam",
            (52.3752, 4.8840),
            {"address": "Museumstraat 1", "label": "rijksmuseum"},
        ],
        output_dir="downloads",
        image_type="thumbnail",
        mission_year=2022,
        width=1200,
        heading="auto",
    )
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence, Union

__all__ = [
    "GeocodedLocation",
    "PanoramaRecord",
    "DownloadResult",
    "rd_to_wgs84",
    "haversine_distance_m",
    "calculate_bearing",
    "geocode_address",
    "find_panoramas",
    "build_thumbnail_url",
    "download_image",
    "download_panoramas",
]

logger = logging.getLogger(__name__)

PANORAMA_API_BASE = "https://api.data.amsterdam.nl/panorama"
PDOK_GEOCODE_URL = "https://api.pdok.nl/bzk/locatieserver/search/v3_1/free"
USER_AGENT = "amsterdam-panorama-downloader/1.0"

ImageType = Literal[
    "thumbnail",
    "equirectangular_full",
    "equirectangular_medium",
    "equirectangular_small",
    "cubic_preview",
]

CoordCRS = Literal["wgs84", "rd"]
SelectionMode = Literal["newest", "nearest"]
HeadingOption = Union[float, int, Literal["auto"], Sequence[Union[float, int]]]
LocationInput = Union[str, tuple[float, float], Mapping[str, Any]]

_IMAGE_LINK_KEYS: dict[str, str] = {
    "equirectangular_full": "equirectangular_full",
    "equirectangular_medium": "equirectangular_medium",
    "equirectangular_small": "equirectangular_small",
    "cubic_preview": "cubic_img_preview",
}

_POINT_RE = re.compile(r"POINT\(\s*([+-]?\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s*\)")


@dataclass(frozen=True)
class GeocodedLocation:
    """Resultaat van het geocoderen van een adres via PDOK Locatieserver."""

    query: str
    display_name: str
    lat: float
    lon: float
    x: float | None = None
    y: float | None = None
    doc_type: str = ""


@dataclass(frozen=True)
class PanoramaRecord:
    """Metadata van een gevonden Amsterdamse panorama-opname."""

    pano_id: str
    timestamp: str
    mission_year: str
    mission_type: str
    lat: float
    lon: float
    camera_heading: float
    tags: list[str] = field(default_factory=list)
    links: dict[str, str] = field(default_factory=dict)
    distance_m: float | None = None
    bearing_to_target: float | None = None


@dataclass
class DownloadResult:
    """Uitkomst van één download-actie (of foutmelding voor een locatie)."""

    input_label: str
    target_lat: float | None
    target_lon: float | None
    pano_id: str | None
    timestamp: str | None
    mission_year: str | None
    image_type: str
    heading: float | None
    file_path: Path | None
    source_url: str | None
    status: Literal["downloaded", "skipped_exists", "not_found", "error"]
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Converteer het resultaat naar een JSON-serialiseerbare dictionary."""
        data = asdict(self)
        data["file_path"] = str(self.file_path) if self.file_path is not None else None
        return data


def rd_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """Zet Rijksdriehoekscoördinaten (EPSG:28992) om naar WGS84 (lat, lon).

    Gebruikt de standaard polynoombenadering (Schreutelkamp & Strang van Hees),
    nauwkeurig tot op < 1 meter in Nederland.

    Parameters
    ----------
    x : float
        RD X-coördinaat in meters (oostwaarts, Amsterdam ca. 110.000–135.000).
    y : float
        RD Y-coördinaat in meters (noordwaarts, Amsterdam ca. 475.000–495.000).

    Returns
    -------
    tuple[float, float]
        `(lat, lon)` in decimale graden (WGS84 / EPSG:4326).
    """
    x0, y0 = 155000.0, 463000.0
    phi0, lam0 = 52.15517440, 5.38720621

    dx = (x - x0) * 1e-5
    dy = (y - y0) * 1e-5

    kp = (
        (0, 1, 3235.65389),
        (2, 0, -32.58297),
        (0, 2, -0.24750),
        (2, 1, -0.84978),
        (0, 3, -0.06550),
        (2, 2, -0.01709),
        (1, 0, -0.00738),
        (4, 0, 0.00530),
        (2, 3, -0.00039),
        (4, 1, 0.00033),
        (1, 1, -0.00012),
    )
    kq = (
        (1, 0, 5260.52916),
        (1, 1, 105.94684),
        (1, 2, 2.45656),
        (3, 0, -0.81885),
        (1, 3, 0.05594),
        (3, 1, -0.05607),
        (0, 1, 0.01199),
        (3, 2, -0.00256),
        (1, 4, 0.00128),
        (0, 2, 0.00022),
        (2, 0, -0.00022),
        (5, 0, 0.00026),
    )

    sum_lat = sum(c * (dx**p) * (dy**q) for p, q, c in kp)
    sum_lon = sum(c * (dx**p) * (dy**q) for p, q, c in kq)

    lat = phi0 + sum_lat / 3600.0
    lon = lam0 + sum_lon / 3600.0
    return lat, lon


def haversine_distance_m(
    lat1: float, lon1: float, lat2: float, lon2: float
) -> float:
    """Bereken de afstand in meters tussen twee WGS84-coördinaten."""
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    )
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def calculate_bearing(
    from_lat: float, from_lon: float, to_lat: float, to_lon: float
) -> float:
    """Bereken de kompasrichting (0–360°) vanaf punt A naar punt B.

    0° = Noord, 90° = Oost, 180° = Zuid, 270° = West.
    """
    phi1 = math.radians(from_lat)
    phi2 = math.radians(to_lat)
    dlam = math.radians(to_lon - from_lon)

    x = math.sin(dlam) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - (
        math.sin(phi1) * math.cos(phi2) * math.cos(dlam)
    )
    bearing = (math.degrees(math.atan2(x, y)) + 360.0) % 360.0
    return round(bearing, 1)


def _http_get_json(url: str, timeout: float = 20.0) -> dict[str, Any]:
    """Voer een HTTP GET-request uit en parseer de JSON-respons."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/hal+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_wkt_point(wkt: str | None) -> tuple[float, float] | None:
    """Parseer `POINT(x y)` uit PDOK-output naar `(x, y)`."""
    if not wkt:
        return None
    match = _POINT_RE.search(wkt)
    if not match:
        return None
    return float(match.group(1)), float(match.group(2))


def _slugify(value: str, max_length: int = 60) -> str:
    """Maak een veilige bestandsnaam-prefix van een adres of label."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return (cleaned or "locatie")[:max_length]


def geocode_address(
    address: str,
    *,
    municipality: str | None = "Amsterdam",
    timeout: float = 15.0,
) -> GeocodedLocation:
    """Zet een adres, straat of postcode om naar WGS84- en RD-coördinaten.

    Gebruikt de openbare PDOK Locatieserver v3.1 (BAG).

    Parameters
    ----------
    address : str
        Adres of zoekterm, bijv. ``"Dam 1, Amsterdam"`` of ``"Prinsengracht 263"``.
    municipality : str | None, default="Amsterdam"
        Filter op gemeentenaam zodat korte adressen zonder plaatsnaam direct in
        Amsterdam worden gezocht. Zet op ``None`` om in heel Nederland te zoeken.
    timeout : float, default=15.0
        HTTP-timeout in seconden.

    Returns
    -------
    GeocodedLocation
        Gevonden locatie met o.a. ``lat``, ``lon``, ``x``, ``y`` en ``display_name``.

    Raises
    ------
    ValueError
        Als er geen locatie voor het adres wordt gevonden.
    """
    params: list[tuple[str, str]] = [("q", address), ("rows", "1")]
    if municipality:
        params.append(("fq", f'gemeentenaam:"{municipality}"'))

    url = f"{PDOK_GEOCODE_URL}?{urllib.parse.urlencode(params)}"
    data = _http_get_json(url, timeout=timeout)
    docs = data.get("response", {}).get("docs", [])
    if not docs:
        raise ValueError(
            f"Geen locatie gevonden via PDOK voor adres: {address!r} "
            f"(gemeente={municipality!r})"
        )

    doc = docs[0]
    ll = _parse_wkt_point(doc.get("centroide_ll"))
    rd = _parse_wkt_point(doc.get("centroide_rd"))
    if ll is None:
        raise ValueError(f"PDOK gaf geen WGS84-coördinaten terug voor: {address!r}")

    lon, lat = ll
    x, y = rd if rd is not None else (None, None)
    return GeocodedLocation(
        query=address,
        display_name=doc.get("weergavenaam", address),
        lat=lat,
        lon=lon,
        x=x,
        y=y,
        doc_type=doc.get("type", ""),
    )


def find_panoramas(
    lat: float | None = None,
    lon: float | None = None,
    *,
    x: float | None = None,
    y: float | None = None,
    radius: int = 50,
    mission_year: int | str | None = None,
    tags: Sequence[str] | None = None,
    timestamp_after: str | None = None,
    timestamp_before: str | None = None,
    newest_in_range: bool = False,
    selection: SelectionMode = "newest",
    max_results: int = 5,
    candidate_pool: int = 100,
    timeout: float = 20.0,
) -> list[PanoramaRecord]:
    """Zoek panoramabeelden rond een coördinaat via `/panorama/panoramas/`.

    Geef óf ``(lat, lon)`` in WGS84 op, óf ``(x, y)`` in RD (EPSG:28992).

    Parameters
    ----------
    lat, lon : float | None
        WGS84-coördinaten (EPSG:4326), bijv. ``lat=52.3731, lon=4.8926``.
    x, y : float | None
        Rijksdriehoekscoördinaten (EPSG:28992), bijv. ``x=121394, y=487383``.
    radius : int, default=50
        Zoekstraal in meters rond het punt.
    mission_year : int | str | None, default=None
        Filter op opnamejaar (bijv. ``2022``). Voegt automatisch de tag
        ``mission-<jaar>`` toe.
    tags : Sequence[str] | None, default=None
        Extra tags om op te filteren, bijv. ``["mission-woz", "surface-land"]``.
    timestamp_after : str | None, default=None
        Alleen opnames na ISO-datum ``"yyyy-mm-dd"``.
    timestamp_before : str | None, default=None
        Alleen opnames vóór ISO-datum ``"yyyy-mm-dd"``.
    newest_in_range : bool, default=False
        Stuur ``newest_in_range=true`` mee naar de API.
    selection : {"newest", "nearest"}, default="newest"
        Hoe de gevonden opnames worden gesorteerd:
        - ``"newest"``: meest recente timestamp eerst (bij gelijke datum: dichtstbijzijnde).
        - ``"nearest"``: kleinste afstand tot het doelpunt eerst (bij gelijke afstand: nieuwste).
    max_results : int, default=5
        Maximaal aantal terug te geven ``PanoramaRecord``-objecten.
    candidate_pool : int, default=100
        Aantal kandidaten dat maximaal bij de API wordt opgehaald voor sortering.
    timeout : float, default=20.0
        HTTP-timeout in seconden.

    Returns
    -------
    list[PanoramaRecord]
        Gesorteerde lijst van gevonden panoramabeelden met directe downloadlinks.
    """
    if lat is not None and lon is not None:
        srid = 4326
        near_param = f"{lon},{lat}"
        target_lat, target_lon = float(lat), float(lon)
    elif x is not None and y is not None:
        srid = 28992
        near_param = f"{x},{y}"
        target_lat, target_lon = rd_to_wgs84(float(x), float(y))
    else:
        raise ValueError("Geef óf (lat, lon) in WGS84 óf (x, y) in RD op.")

    if radius <= 0:
        raise ValueError("radius moet groter zijn dan 0.")
    if max_results <= 0:
        raise ValueError("max_results moet groter zijn dan 0.")

    page_size = max(max_results, min(candidate_pool, 1000))
    query: dict[str, Any] = {
        "near": near_param,
        "srid": srid,
        "radius": radius,
        "page_size": page_size,
        "limit_results": page_size,
    }

    combined_tags: list[str] = list(tags) if tags else []
    if mission_year is not None:
        year_tag = f"mission-{mission_year}"
        if year_tag not in combined_tags:
            combined_tags.append(year_tag)
    if combined_tags:
        query["tags"] = ",".join(combined_tags)

    if timestamp_after:
        query["timestamp_after"] = timestamp_after
    if timestamp_before:
        query["timestamp_before"] = timestamp_before
    if newest_in_range:
        query["newest_in_range"] = "true"

    url = f"{PANORAMA_API_BASE}/panoramas/?{urllib.parse.urlencode(query)}"
    data = _http_get_json(url, timeout=timeout)
    raw_items = data.get("_embedded", {}).get("panoramas", [])

    records: list[PanoramaRecord] = []
    for item in raw_items:
        coords = item.get("geometry", {}).get("coordinates", [])
        if len(coords) < 2:
            continue
        pano_lon, pano_lat = float(coords[0]), float(coords[1])
        dist = round(haversine_distance_m(pano_lat, pano_lon, target_lat, target_lon), 2)
        bearing = calculate_bearing(pano_lat, pano_lon, target_lat, target_lon)

        links_raw = item.get("_links", {})
        links = {
            key: val["href"]
            for key, val in links_raw.items()
            if isinstance(val, dict) and "href" in val
        }

        records.append(
            PanoramaRecord(
                pano_id=item["pano_id"],
                timestamp=item.get("timestamp", ""),
                mission_year=str(item.get("mission_year", "")),
                mission_type=str(item.get("mission_type", "")),
                lat=pano_lat,
                lon=pano_lon,
                camera_heading=float(item.get("heading", 0.0) or 0.0),
                tags=list(item.get("tags", [])),
                links=links,
                distance_m=dist,
                bearing_to_target=bearing,
            )
        )

    if selection == "nearest":
        records.sort(key=lambda r: (r.distance_m or float("inf"), r.timestamp))
    elif selection == "newest":
        # Sorteer eerst op afstand oplopend, dan stabiel op timestamp aflopend
        records.sort(key=lambda r: r.distance_m or float("inf"))
        records.sort(key=lambda r: r.timestamp, reverse=True)
    else:
        raise ValueError(f"Ongeldige selection={selection!r}. Kies 'newest' of 'nearest'.")

    return records[:max_results]


def build_thumbnail_url(
    pano_id: str,
    *,
    width: int = 1200,
    fov: int = 80,
    heading: float = 0.0,
    horizon: float = 0.3,
    aspect: float = 1.5,
) -> str:
    """Bouw de directe URL voor een perspectief-thumbnail van een ``pano_id``.

    Valideert alle limieten van de Amsterdam Panorama Thumbnail API:
    - ``width``: ``1 <= width <= 1600``
    - ``fov``: ``1 <= fov <= 120``
    - ``width <= 20 * fov`` (max 20 px per graad horizontaal gezichtsveld)
    - ``aspect >= 1.0``
    - ``0.0 <= horizon <= 1.0``
    """
    if not (1 <= width <= 1600):
        raise ValueError(f"width moet tussen 1 en 1600 liggen (gekregen: {width}).")
    if not (1 <= fov <= 120):
        raise ValueError(f"fov moet tussen 1 en 120 graden liggen (gekregen: {fov}).")
    if width > 20 * fov:
        raise ValueError(
            f"width ({width}) mag maximaal 20 * fov ({20 * fov}) zijn volgens de API."
        )
    if aspect < 1.0:
        raise ValueError(f"aspect moet minimaal 1.0 zijn (gekregen: {aspect}).")
    if not (0.0 <= horizon <= 1.0):
        raise ValueError(f"horizon moet tussen 0.0 en 1.0 liggen (gekregen: {horizon}).")

    normalized_heading = round(float(heading) % 360.0, 1)
    params = urllib.parse.urlencode(
        {
            "width": int(width),
            "fov": int(fov),
            "heading": normalized_heading,
            "horizon": horizon,
            "aspect": aspect,
        }
    )
    return f"{PANORAMA_API_BASE}/thumbnail/{urllib.parse.quote(pano_id)}/?{params}"


def download_image(
    url: str,
    output_path: str | Path,
    *,
    overwrite: bool = False,
    timeout: float = 30.0,
) -> tuple[Path, Literal["downloaded", "skipped_exists"]]:
    """Download één afbeelding vanaf ``url`` naar ``output_path``."""
    dest = Path(output_path)
    if dest.exists() and not overwrite:
        return dest, "skipped_exists"

    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "image/jpeg, image/*"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        content = resp.read()

    dest.write_bytes(content)
    return dest, "downloaded"


def _normalize_locations(
    locations: LocationInput | Sequence[LocationInput],
) -> list[LocationInput]:
    """Zet één locatie of een reeks locaties om naar een lijst."""
    if isinstance(locations, (str, Mapping)):
        return [locations]
    # Een enkel coördinatenpaar (lat, lon) of (x, y)
    if (
        isinstance(locations, (tuple, list))
        and len(locations) == 2
        and all(isinstance(v, (int, float)) for v in locations)
    ):
        return [(float(locations[0]), float(locations[1]))]
    return list(locations)


def _resolve_location(
    item: LocationInput,
    *,
    coord_crs: CoordCRS,
    municipality: str | None,
    timeout: float,
) -> tuple[str, float, float, float | None, float | None, HeadingOption | None]:
    """Zet een locatie-invoer om naar `(label, lat, lon, x, y, custom_heading)`."""
    custom_heading: HeadingOption | None = None

    if isinstance(item, str):
        geo = geocode_address(item, municipality=municipality, timeout=timeout)
        return item, geo.lat, geo.lon, geo.x, geo.y, None

    if isinstance(item, (tuple, list)) and len(item) == 2:
        a, b = float(item[0]), float(item[1])
        if coord_crs == "rd":
            lat, lon = rd_to_wgs84(a, b)
            return f"rd_{int(round(a))}_{int(round(b))}", lat, lon, a, b, None
        return f"wgs84_{a:.5f}_{b:.5f}", a, b, None, None, None

    if isinstance(item, Mapping):
        custom_heading = item.get("heading")
        label = item.get("label")

        if "address" in item and item["address"]:
            address = str(item["address"])
            geo = geocode_address(
                address,
                municipality=item.get("municipality", municipality),
                timeout=timeout,
            )
            return str(label or address), geo.lat, geo.lon, geo.x, geo.y, custom_heading

        if "lat" in item and "lon" in item:
            lat, lon = float(item["lat"]), float(item["lon"])
            return (
                str(label or f"wgs84_{lat:.5f}_{lon:.5f}"),
                lat,
                lon,
                None,
                None,
                custom_heading,
            )

        if "x" in item and "y" in item:
            x, y = float(item["x"]), float(item["y"])
            lat, lon = rd_to_wgs84(x, y)
            return (
                str(label or f"rd_{int(round(x))}_{int(round(y))}"),
                lat,
                lon,
                x,
                y,
                custom_heading,
            )

    raise ValueError(
        f"Ongeldige locatie-invoer: {item!r}. Gebruik een adres-string, "
        "(lat, lon)-tuple, (x, y)-tuple (met coord_crs='rd') of een dict met "
        "'address', ('lat', 'lon') of ('x', 'y')."
    )


def _expand_headings(
    heading_opt: HeadingOption,
    bearing_to_target: float | None,
) -> list[float]:
    """Vertaal `heading` ('auto', enkel getal, of lijst) naar een lijst hoeken."""
    if heading_opt == "auto":
        return [bearing_to_target if bearing_to_target is not None else 0.0]
    if isinstance(heading_opt, (int, float)):
        return [round(float(heading_opt) % 360.0, 1)]
    if isinstance(heading_opt, Sequence) and not isinstance(heading_opt, str):
        values = [round(float(h) % 360.0, 1) for h in heading_opt]
        if not values:
            raise ValueError("heading-lijst mag niet leeg zijn.")
        return values
    raise ValueError(f"Ongeldige heading-waarde: {heading_opt!r}")


def download_panoramas(
    locations: LocationInput | Sequence[LocationInput],
    output_dir: str | Path = "downloads",
    *,
    image_type: ImageType = "thumbnail",
    coord_crs: CoordCRS = "wgs84",
    radius: int = 50,
    mission_year: int | str | None = None,
    tags: Sequence[str] | None = None,
    timestamp_after: str | None = None,
    timestamp_before: str | None = None,
    newest_in_range: bool = False,
    max_panos_per_location: int = 1,
    selection: SelectionMode = "newest",
    width: int = 1200,
    fov: int = 80,
    heading: HeadingOption = "auto",
    horizon: float = 0.3,
    aspect: float = 1.5,
    municipality: str | None = "Amsterdam",
    overwrite: bool = False,
    save_metadata: bool = True,
    delay_seconds: float = 0.1,
    timeout: float = 30.0,
) -> list[DownloadResult]:
    """Download automatisch thumbnails of 360°-panoramabeelden voor adressen of coördinaten.

    Parameters
    ----------
    locations : LocationInput | Sequence[LocationInput]
        Eén locatie of een lijst met locaties. Elke locatie mag zijn:
        - een adres-string: ``"Dam 1, Amsterdam"`` of ``"Prinsengracht 263"``
        - een coördinatentuple: ``(lat, lon)`` in WGS84, of ``(x, y)`` in RD
          wanneer ``coord_crs="rd"``
        - een dict met ``{"address": ...}``, ``{"lat": ..., "lon": ...}`` of
          ``{"x": ..., "y": ...}``, optioneel aangevuld met ``"label"`` en een
          locatie-specifieke ``"heading"``.
    output_dir : str | Path, default="downloads"
        Doelmap waarin de gedownloade JPEG-bestanden (en optioneel
        ``metadata.json``) worden opgeslagen.
    image_type : ImageType, default="thumbnail"
        Type beeld om te downloaden:
        - ``"thumbnail"``: vlakke perspectief-uitsnede (via `/panorama/thumbnail/`)
        - ``"equirectangular_full"``: volledige 360°-foto (8000 px breed)
        - ``"equirectangular_medium"``: 360°-foto (4000 px breed)
        - ``"equirectangular_small"``: 360°-foto (2000 px breed)
        - ``"cubic_preview"``: kubus-preview
    coord_crs : {"wgs84", "rd"}, default="wgs84"
        Coördinatensysteem voor tuples ``(a, b)``: ``"wgs84"`` voor ``(lat, lon)``
        of ``"rd"`` voor ``(x, y)`` (EPSG:28992).
    radius : int, default=50
        Zoekstraal in meters rond elk opgegeven punt.
    mission_year : int | str | None, default=None
        Filter op opnamejaar (bijv. ``2022``). Werkt ook voor thumbnails!
    tags : Sequence[str] | None, default=None
        Extra API-tags om op te filteren, bijv. ``["mission-woz"]``.
    timestamp_after : str | None, default=None
        Alleen opnames na ISO-datum ``"yyyy-mm-dd"``.
    timestamp_before : str | None, default=None
        Alleen opnames vóór ISO-datum ``"yyyy-mm-dd"``.
    newest_in_range : bool, default=False
        API-parameter ``newest_in_range`` meesturen.
    max_panos_per_location : int, default=1
        Maximaal aantal panorama-opnames om per locatie te downloaden.
    selection : {"newest", "nearest"}, default="newest"
        Selectiecriterium binnen ``radius``: nieuwste opname of dichtstbijzijnde.
    width : int, default=1200
        Alleen voor ``image_type="thumbnail"``: breedte in pixels (max 1600).
    fov : int, default=80
        Alleen voor ``image_type="thumbnail"``: horizontaal gezichtsveld in
        graden (max 120; ``width <= 20 * fov``).
    heading : float | "auto" | Sequence[float], default="auto"
        Alleen voor ``image_type="thumbnail"``:
        - ``"auto"``: richt de camera automatisch op het opgegeven adres/punt;
        - één getal (0–360): vaste kompasrichting;
        - lijst met getallen (bijv. ``[0, 90, 180, 270]``): downloadt meerdere
          kijkrichtingen van dezelfde opname.
    horizon : float, default=0.3
        Alleen voor ``image_type="thumbnail"``: fractie van het beeld onder de
        horizon (0.0–1.0).
    aspect : float, default=1.5
        Alleen voor ``image_type="thumbnail"``: verhouding breedte/hoogte (min 1.0).
    municipality : str | None, default="Amsterdam"
        Standaard gemeente voor adres-geocodering via PDOK.
    overwrite : bool, default=False
        Bestaande bestanden overschrijven (``True``) of overslaan (``False``).
    save_metadata : bool, default=True
        Sla een overzicht van alle resultaten op in ``<output_dir>/metadata.json``.
    delay_seconds : float, default=0.1
        Korte pauze tussen downloads om de openbare API netjes te belasten.
    timeout : float, default=30.0
        HTTP-timeout in seconden per verzoek.

    Returns
    -------
    list[DownloadResult]
        Lijst met een ``DownloadResult`` per gedownloade afbeelding (of fout/leeg
        resultaat per locatie).
    """
    valid_types = ("thumbnail", *_IMAGE_LINK_KEYS.keys())
    if image_type not in valid_types:
        raise ValueError(
            f"Ongeldig image_type={image_type!r}. Kies uit: {', '.join(valid_types)}."
        )

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    normalized_locations = _normalize_locations(locations)
    results: list[DownloadResult] = []

    for idx, loc_item in enumerate(normalized_locations, start=1):
        label = str(loc_item)
        target_lat: float | None = None
        target_lon: float | None = None

        try:
            label, target_lat, target_lon, x, y, item_heading = _resolve_location(
                loc_item,
                coord_crs=coord_crs,
                municipality=municipality,
                timeout=timeout,
            )

            panos = find_panoramas(
                lat=target_lat if x is None else None,
                lon=target_lon if y is None else None,
                x=x,
                y=y,
                radius=radius,
                mission_year=mission_year,
                tags=tags,
                timestamp_after=timestamp_after,
                timestamp_before=timestamp_before,
                newest_in_range=newest_in_range,
                selection=selection,
                max_results=max_panos_per_location,
                timeout=timeout,
            )
        except Exception as exc:
            logger.warning("Fout bij opzoeken locatie %r: %s", label, exc)
            results.append(
                DownloadResult(
                    input_label=label,
                    target_lat=target_lat,
                    target_lon=target_lon,
                    pano_id=None,
                    timestamp=None,
                    mission_year=None,
                    image_type=image_type,
                    heading=None,
                    file_path=None,
                    source_url=None,
                    status="error",
                    error=str(exc),
                )
            )
            continue

        if not panos:
            results.append(
                DownloadResult(
                    input_label=label,
                    target_lat=target_lat,
                    target_lon=target_lon,
                    pano_id=None,
                    timestamp=None,
                    mission_year=None,
                    image_type=image_type,
                    heading=None,
                    file_path=None,
                    source_url=None,
                    status="not_found",
                    error=(
                        f"Geen panorama gevonden binnen {radius}m "
                        f"(mission_year={mission_year}, tags={tags})."
                    ),
                )
            )
            continue

        slug = _slugify(label)
        effective_heading = item_heading if item_heading is not None else heading

        for pano in panos:
            if image_type == "thumbnail":
                headings_to_fetch = _expand_headings(
                    effective_heading, pano.bearing_to_target
                )
                for hdg in headings_to_fetch:
                    source_url = build_thumbnail_url(
                        pano.pano_id,
                        width=width,
                        fov=fov,
                        heading=hdg,
                        horizon=horizon,
                        aspect=aspect,
                    )
                    filename = (
                        f"{idx:02d}_{slug}_{pano.mission_year}_{pano.pano_id}"
                        f"_thumb_h{int(round(hdg)):03d}.jpg"
                    )
                    dest = out_path / filename
                    try:
                        saved_path, status = download_image(
                            source_url, dest, overwrite=overwrite, timeout=timeout
                        )
                        results.append(
                            DownloadResult(
                                input_label=label,
                                target_lat=target_lat,
                                target_lon=target_lon,
                                pano_id=pano.pano_id,
                                timestamp=pano.timestamp,
                                mission_year=pano.mission_year,
                                image_type=image_type,
                                heading=hdg,
                                file_path=saved_path,
                                source_url=source_url,
                                status=status,
                            )
                        )
                    except Exception as exc:
                        logger.warning("Download mislukt voor %s: %s", source_url, exc)
                        results.append(
                            DownloadResult(
                                input_label=label,
                                target_lat=target_lat,
                                target_lon=target_lon,
                                pano_id=pano.pano_id,
                                timestamp=pano.timestamp,
                                mission_year=pano.mission_year,
                                image_type=image_type,
                                heading=hdg,
                                file_path=None,
                                source_url=source_url,
                                status="error",
                                error=str(exc),
                            )
                        )
                    if delay_seconds > 0:
                        time.sleep(delay_seconds)
            else:
                link_key = _IMAGE_LINK_KEYS[image_type]
                source_url = pano.links.get(link_key)
                if not source_url:
                    results.append(
                        DownloadResult(
                            input_label=label,
                            target_lat=target_lat,
                            target_lon=target_lon,
                            pano_id=pano.pano_id,
                            timestamp=pano.timestamp,
                            mission_year=pano.mission_year,
                            image_type=image_type,
                            heading=None,
                            file_path=None,
                            source_url=None,
                            status="error",
                            error=f"Link '{link_key}' ontbreekt in API-respons.",
                        )
                    )
                    continue

                filename = (
                    f"{idx:02d}_{slug}_{pano.mission_year}_{pano.pano_id}"
                    f"_{image_type}.jpg"
                )
                dest = out_path / filename
                try:
                    saved_path, status = download_image(
                        source_url, dest, overwrite=overwrite, timeout=timeout
                    )
                    results.append(
                        DownloadResult(
                            input_label=label,
                            target_lat=target_lat,
                            target_lon=target_lon,
                            pano_id=pano.pano_id,
                            timestamp=pano.timestamp,
                            mission_year=pano.mission_year,
                            image_type=image_type,
                            heading=pano.camera_heading,
                            file_path=saved_path,
                            source_url=source_url,
                            status=status,
                        )
                    )
                except Exception as exc:
                    logger.warning("Download mislukt voor %s: %s", source_url, exc)
                    results.append(
                        DownloadResult(
                            input_label=label,
                            target_lat=target_lat,
                            target_lon=target_lon,
                            pano_id=pano.pano_id,
                            timestamp=pano.timestamp,
                            mission_year=pano.mission_year,
                            image_type=image_type,
                            heading=pano.camera_heading,
                            file_path=None,
                            source_url=source_url,
                            status="error",
                            error=str(exc),
                        )
                    )
                if delay_seconds > 0:
                    time.sleep(delay_seconds)

    if save_metadata:
        meta_path = out_path / "metadata.json"
        meta_path.write_text(
            json.dumps([r.to_dict() for r in results], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    return results


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download Amsterdamse panoramabeelden of thumbnails op adres of coördinaat."
    )
    parser.add_argument(
        "locations",
        nargs="+",
        help="Een of meer adressen (bijv. 'Dam 1, Amsterdam') of 'lat,lon' coördinaten.",
    )
    parser.add_argument("-o", "--output-dir", default="downloads", help="Doelmap (default: downloads)")
    parser.add_argument(
        "--type",
        dest="image_type",
        default="thumbnail",
        choices=[
            "thumbnail",
            "equirectangular_full",
            "equirectangular_medium",
            "equirectangular_small",
            "cubic_preview",
        ],
        help="Type afbeelding (default: thumbnail)",
    )
    parser.add_argument("--year", dest="mission_year", default=None, help="Filter op opnamejaar (bijv. 2022)")
    parser.add_argument("--radius", type=int, default=50, help="Zoekstraal in meters (default: 50)")
    parser.add_argument("--width", type=int, default=1200, help="Thumbnail breedte in px (max 1600)")
    parser.add_argument("--fov", type=int, default=80, help="Thumbnail FOV in graden (max 120)")
    parser.add_argument(
        "--heading",
        default="auto",
        help="Kijkrichting in graden, 'auto', of kommagescheiden lijst (bijv. '0,90,180,270')",
    )
    parser.add_argument("--overwrite", action="store_true", help="Bestaande bestanden overschrijven")
    return parser


def _parse_cli_location(raw: str) -> LocationInput:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) == 2:
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            pass
    return raw


def _parse_cli_heading(raw: str) -> HeadingOption:
    if raw.strip().lower() == "auto":
        return "auto"
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) == 1:
        return float(parts[0])
    return [float(p) for p in parts]


if __name__ == "__main__":
    args = _build_arg_parser().parse_args()
    parsed_locations = [_parse_cli_location(loc) for loc in args.locations]
    parsed_heading = _parse_cli_heading(args.heading)

    download_results = download_panoramas(
        locations=parsed_locations,
        output_dir=args.output_dir,
        image_type=args.image_type,
        mission_year=args.mission_year,
        radius=args.radius,
        width=args.width,
        fov=args.fov,
        heading=parsed_heading,
        overwrite=args.overwrite,
    )
    for res in download_results:
        print(f"[{res.status}] {res.input_label} -> {res.file_path or res.error}")
