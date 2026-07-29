import logging
import os
from enum import Enum

logger = logging.getLogger("RYO_MODEL_ROUTER")


class TaskType(Enum):
    CHAT = "chat"
    CODE = "code"
    VISION = "vision"
    EMBEDDINGS = "embeddings"


DEFAULT_MODELS = {
    TaskType.CHAT: "Qwen/Qwen3-4B-Instruct",
    TaskType.CODE: "Qwen/Qwen2.5-Coder-3B-Instruct",
    TaskType.VISION: "Qwen/Qwen2.5-VL-3B-Instruct",
    TaskType.EMBEDDINGS: "intfloat/multilingual-e5-small",
}

ENV_MAP = {
    TaskType.CHAT: "LOCAL_CHAT_MODEL",
    TaskType.CODE: "LOCAL_CODE_MODEL",
    TaskType.VISION: "LOCAL_VISION_MODEL",
    TaskType.EMBEDDINGS: "LOCAL_EMBEDDING_MODEL",
}


class ModelRouter:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._models = {}
            cls._instance._load_from_env()
        return cls._instance

    def _load_from_env(self):
        for task, env_key in ENV_MAP.items():
            env_val = os.getenv(env_key, "").strip()
            if env_val:
                self._models[task] = env_val
            else:
                self._models[task] = DEFAULT_MODELS[task]

        logger.info("[Router] Chat model: %s", self._models[TaskType.CHAT])
        logger.info("[Router] Code model: %s", self._models[TaskType.CODE])
        logger.info("[Router] Vision model: %s", self._models[TaskType.VISION])
        logger.info("[Router] Embeddings model: %s", self._models[TaskType.EMBEDDINGS])

    def get_model_for_task(self, task: TaskType) -> str:
        return self._models.get(task, DEFAULT_MODELS[task])

    def set_model_for_task(self, task: TaskType, model_id: str):
        self._models[task] = model_id
        logger.info("[Router] Updated %s model: %s", task.value, model_id)

    def get_all_models(self) -> dict:
        return dict(self._models)