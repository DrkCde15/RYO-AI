import gc
import logging
import os

import torch

from models.cache import ModelCache
from models.hardware import detect_device

logger = logging.getLogger("RYO_MODEL_MANAGER")


class ModelManager:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._cache = ModelCache()
        return cls._instance

    @property
    def cache(self) -> ModelCache:
        return self._cache

    def load_model(self, model_id: str):
        from transformers import AutoModelForCausalLM

        cached = self._cache.get_model(model_id)
        if cached is not None:
            logger.info("[HF] Using cached model: %s", model_id)
            return cached

        device = os.getenv("LOCAL_DEVICE", "auto")
        dtype = os.getenv("LOCAL_DTYPE", "auto")

        if device == "auto":
            device = detect_device()

        logger.info("[HF] Downloading/loading model: %s", model_id)

        kwargs = {"trust_remote_code": True}

        if dtype == "auto":
            kwargs["torch_dtype"] = "auto"
        else:
            kwargs["torch_dtype"] = getattr(torch, dtype, None)

        if device == "auto":
            kwargs["device_map"] = "auto"
        else:
            kwargs["device_map"] = device

        model = AutoModelForCausalLM.from_pretrained(model_id, **kwargs)
        self._cache.set_model(model_id, model)

        actual_device = next(model.parameters()).device
        logger.info("[HF] Loaded on %s", str(actual_device).upper())
        return model

    def load_tokenizer(self, model_id: str):
        from transformers import AutoTokenizer

        cached = self._cache.get_tokenizer(model_id)
        if cached is not None:
            return cached

        logger.info("[HF] Loading tokenizer: %s", model_id)
        tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
        self._cache.set_tokenizer(model_id, tokenizer)
        return tokenizer

    def load_processor(self, model_id: str):
        from transformers import AutoProcessor

        cached = self._cache.get_processor(model_id)
        if cached is not None:
            return cached

        logger.info("[HF] Loading processor: %s", model_id)
        processor = AutoProcessor.from_pretrained(model_id, trust_remote_code=True)
        self._cache.set_processor(model_id, processor)
        return processor

    def get_pipeline(self, task: str, model_id: str = None):
        from transformers import pipeline

        key = f"{task}:{model_id or 'default'}"
        cached = self._cache.get_pipeline(key)
        if cached is not None:
            return cached

        device = os.getenv("LOCAL_DEVICE", "auto")
        if device == "auto":
            device = detect_device()

        logger.info("[HF] Creating pipeline: %s", task)
        pipe = pipeline(
            task,
            model=model_id,
            device=device,
            torch_dtype="auto" if device != "cpu" else None,
        )
        self._cache.set_pipeline(key, pipe)
        return pipe

    def unload_model(self, model_id: str):
        self._cache.unload(model_id)

    def unload_all(self):
        self._cache.clear()