"""Optioneel hulpscript om Google SigLIP 2 vooraf in de Hugging Face cache te downloaden.

Handig voor offline/snelle VPS-deployments of tijdens het bouwen van een Docker-image.
"""

from __future__ import annotations

import os
from transformers import AutoModel, AutoProcessor

MODEL_ID = os.environ.get("MODEL_ID", "google/siglip2-base-patch16-naflex")


def main() -> None:
    print(f"Downloaden van processor en model: {MODEL_ID} ...")
    AutoProcessor.from_pretrained(MODEL_ID)
    AutoModel.from_pretrained(MODEL_ID)
    print("Model staat klaar in de Hugging Face cache.")


if __name__ == "__main__":
    main()
