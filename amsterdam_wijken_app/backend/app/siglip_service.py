"""Google SigLIP 2 tekst-encoder & embedding zoekservice.

Gebruikt exact hetzelfde model (`google/siglip2-base-patch16-naflex`), tokenizer-instellingen
en logit_scale / logit_bias als waarmee `wijk_analyse_7500/image_embeddings.npz` is gebouwd.
"""

from __future__ import annotations

import gc
import math
import os
import threading
import time
from collections import OrderedDict
from typing import Any

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import numpy as np

from .data_store import DataStore


class SigLIPSearchService:
    """Thread-safe SigLIP 2 tekst-embedding + LRU-gecachete vectorzoekmachine."""

    def __init__(
        self,
        data_store: DataStore,
        *,
        model_id: str = "google/siglip2-base-patch16-naflex",
        local_files_only: bool = False,
        drop_vision_model: bool = True,
        cache_size: int = 256,
        prompt_template: str = "een straatfoto van {}",
    ) -> None:
        self.data_store = data_store
        self.model_id = model_id
        self.local_files_only = local_files_only
        self.drop_vision_model = drop_vision_model
        self.cache_size = cache_size
        self.prompt_template = prompt_template

        self._processor: Any = None
        self._model: Any = None
        self._logit_scale_exp: float = 1.0
        self._logit_bias: float = 0.0
        self._loaded = False

        self._infer_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._cache: OrderedDict[tuple[str, bool], dict[str, Any]] = OrderedDict()

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def load(self) -> None:
        """Laad de SigLIP 2 processor & model eenmalig in RAM (CPU)."""
        if self._loaded:
            return

        import torch
        from transformers import AutoModel, AutoProcessor

        # Beperk PyTorch CPU-threads op kleine VPS'en niet onnodig, maar voorkom over-subscription
        processor = AutoProcessor.from_pretrained(
            self.model_id, local_files_only=self.local_files_only
        )
        model = AutoModel.from_pretrained(
            self.model_id, local_files_only=self.local_files_only
        ).eval()

        with torch.no_grad():
            logit_scale_exp = float(model.logit_scale.exp().item())
            logit_bias = float(model.logit_bias.item())

        # Bespaar ~350 MB RAM op kleine VPS: alleen text_model is nodig voor prompt-search
        if self.drop_vision_model and hasattr(model, "vision_model"):
            try:
                del model.vision_model
                gc.collect()
            except Exception:
                pass

        self._processor = processor
        self._model = model
        self._logit_scale_exp = logit_scale_exp
        self._logit_bias = logit_bias
        self._loaded = True

    def _encode_text(self, effective_text: str) -> np.ndarray:
        import torch
        import torch.nn.functional as F

        with self._infer_lock:
            inputs = self._processor(
                text=[effective_text],
                padding="max_length",
                max_length=64,
                return_tensors="pt",
            )
            with torch.no_grad():
                out = self._model.get_text_features(**inputs)
                pooled = out.pooler_output if hasattr(out, "pooler_output") else out
                emb = F.normalize(pooled, dim=-1).squeeze(0).cpu().numpy().astype(np.float32)
        return emb

    def search(self, prompt: str, *, use_template: bool = True) -> dict[str, Any]:
        """Score een vrije prompt tegen alle 7.477 opgeslagen SigLIP 2-embeddings."""
        if not self._loaded:
            raise RuntimeError("SigLIP 2-model is nog niet geladen.")

        clean_prompt = " ".join(prompt.strip().split())
        if not clean_prompt:
            raise ValueError("Prompt mag niet leeg zijn.")

        cache_key = (clean_prompt.lower(), bool(use_template))
        t0 = time.perf_counter()

        with self._cache_lock:
            cached_val = self._cache.get(cache_key)
            if cached_val is not None:
                self._cache.move_to_end(cache_key)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return {
                    **cached_val,
                    "prompt": clean_prompt,
                    "query_time_ms": round(elapsed_ms, 2),
                    "cached": True,
                }

        effective_text = (
            self.prompt_template.format(clean_prompt).lower()
            if use_template
            else clean_prompt.lower()
        )
        txt_emb = self._encode_text(effective_text)

        # Exacte SigLIP 2 logit- en sigmoid-formule op alle opgeslagen image-embeddings
        logits = (self.data_store.embeddings @ txt_emb) * self._logit_scale_exp + self._logit_bias
        probs = 1.0 / (1.0 + np.exp(-np.clip(logits, -60.0, 60.0)))

        wijk_scores, vmin, vmax = self.data_store.aggregate_prompt_scores(probs)
        point_scores = np.rint(probs * 1000.0).astype(int).tolist()

        point_min = float(np.min(probs)) if len(probs) else 0.0
        point_max = float(np.max(probs)) if len(probs) else 1.0
        mean_score = float(np.mean(probs)) if len(probs) else 0.0
        if not math.isfinite(mean_score):
            mean_score = 0.0

        result = {
            "prompt": clean_prompt,
            "effective_text": effective_text,
            "use_template": bool(use_template),
            "vmin": vmin,
            "vmax": vmax,
            "point_min": round(point_min, 4),
            "point_max": round(point_max, 4),
            "mean_score": round(mean_score, 4),
            "wijk_scores": wijk_scores,
            "point_scores": point_scores,
        }

        with self._cache_lock:
            self._cache[cache_key] = result
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            **result,
            "query_time_ms": round(elapsed_ms, 2),
            "cached": False,
        }
