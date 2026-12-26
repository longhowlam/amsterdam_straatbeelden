"""Kopieer de 4 benodigde databestanden (~14 MB) uit wijk_analyse_7500/ naar amsterdam_wijken_app/data/.

De ~7.477 lokale JPG-thumbnails worden bewust NIET gekopieerd: de frontend laadt
thumbnails on-demand rechtstreeks vanaf de openbare Amsterdam Panorama API.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

REQUIRED_FILES = [
    "image_embeddings.npz",
    "siglip_scores.csv",
    "wijk_samenvatting.csv",
    "wijken.geojson",
]


def prepare_data(source_dir: Path, target_dir: Path, overwrite: bool = False) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    for filename in REQUIRED_FILES:
        src = source_dir / filename
        if not src.exists():
            raise FileNotFoundError(
                f"Vereist databestand ontbreekt: {src}. "
                "Draai eerst amsterdam_wijken_siglip_analyse.ipynb of geef --source op."
            )
        dst = target_dir / filename
        if dst.exists() and not overwrite and dst.stat().st_size == src.stat().st_size:
            print(f"[overgeslagen] {filename} bestaat al ({dst.stat().st_size / 1048576:.2f} MB)")
        else:
            shutil.copy2(src, dst)
            print(f"[gekopieerd]   {filename} ({dst.stat().st_size / 1048576:.2f} MB)")
        total_bytes += dst.stat().st_size

    print(f"\nKlaar! Totale dataset in {target_dir.resolve()}: {total_bytes / 1048576:.2f} MB")


if __name__ == "__main__":
    app_root = Path(__file__).resolve().parent.parent
    default_src = app_root.parent / "wijk_analyse_7500"
    default_dst = app_root / "data"

    parser = argparse.ArgumentParser(description="Zet de ~14 MB app-data klaar in amsterdam_wijken_app/data/.")
    parser.add_argument("--source", type=Path, default=default_src, help="Bronmap met wijk_analyse_7500-resultaten")
    parser.add_argument("--target", type=Path, default=default_dst, help="Doelmap (standaard: amsterdam_wijken_app/data)")
    parser.add_argument("--overwrite", action="store_true", help="Overschrijf bestaande bestanden")
    args = parser.parse_args()

    prepare_data(args.source, args.target, overwrite=args.overwrite)
