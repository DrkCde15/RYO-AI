import gc
import logging

logger = logging.getLogger("RYO_MODEL_CACHE")


class ModelCache:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._models = {}
            cls._instance._tokenizers = {}
            cls._instance._processors = {}
            cls._instance._pipelines = {}
        return cls._instance

    def get_model(self, model_id: str):
        return self._models.get(model_id)

    def set_model(self, model_id: str, model):
        self._models[model_id] = model
        logger.debug("[Cache] Cached model: %s", model_id)

    def get_tokenizer(self, model_id: str):
        return self._tokenizers.get(model_id)

    def set_tokenizer(self, model_id: str, tokenizer):
        self._tokenizers[model_id] = tokenizer
        logger.debug("[Cache] Cached tokenizer: %s", model_id)

    def get_processor(self, model_id: str):
        return self._processors.get(model_id)

    def set_processor(self, model_id: str, processor):
        self._processors[model_id] = processor
        logger.debug("[Cache] Cached processor: %s", model_id)

    def get_pipeline(self, key: str):
        return self._pipelines.get(key)

    def set_pipeline(self, key: str, pipeline):
        self._pipelines[key] = pipeline
        logger.debug("[Cache] Cached pipeline: %s", key)

    def unload(self, model_id: str):
        import torch

        for cache_dict in [self._models, self._tokenizers, self._processors]:
            if model_id in cache_dict:
                del cache_dict[model_id]

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        logger.info("[Cache] Unloaded: %s", model_id)

    def clear(self):
        import torch

        self._models.clear()
        self._tokenizers.clear()
        self._processors.clear()
        self._pipelines.clear()

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        logger.info("[Cache] All models cleared from cache")