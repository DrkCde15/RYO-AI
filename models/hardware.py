import logging

logger = logging.getLogger("RYO_HARDWARE")


def detect_device() -> str:
    import torch

    if torch.cuda.is_available():
        device = "cuda"
        device_name = torch.cuda.get_device_name(0)
        logger.info("[HF] CUDA detected: %s", device_name)
    elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        device = "mps"
        logger.info("[HF] MPS detected (Apple Silicon)")
    else:
        device = "cpu"
        logger.info("[HF] No GPU detected, using CPU")

    return device


def get_available_memory() -> int:
    import torch

    if torch.cuda.is_available():
        return torch.cuda.get_device_properties(0).total_memory
    return 0