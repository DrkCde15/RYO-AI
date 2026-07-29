import logging
import os

import torch
from transformers import GenerationConfig

from models.base import BaseProvider
from models.manager import ModelManager
from models.router import ModelRouter, TaskType

logger = logging.getLogger("RYO_HF_PROVIDER")


class HuggingFaceProvider(BaseProvider):

    def __init__(self, model_name: str = None, task: str = "chat"):
        self.provider = "huggingface"
        self.model_name = model_name or ModelRouter().get_model_for_task(TaskType.CHAT)
        self.task = task
        self._manager = ModelManager()

    def get_response(self, prompt, image=None, system_prompt=None, temperature=0.4):
        if image is not None:
            return self._generate_vision(prompt, image, system_prompt, temperature)
        return self._generate_text(prompt, system_prompt, temperature)

    def _generate_text(self, prompt, system_prompt=None, temperature=0.4):
        model = self._manager.load_model(self.model_name)
        tokenizer = self._manager.load_tokenizer(self.model_name)

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        max_new_tokens = int(os.getenv("LOCAL_MAX_NEW_TOKENS", "1024"))
        temp = float(os.getenv("LOCAL_TEMPERATURE", str(temperature)))

        formatted = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )

        inputs = tokenizer(formatted, return_tensors="pt")
        device = next(model.parameters()).device
        inputs = {k: v.to(device) for k, v in inputs.items()}

        gen_config = GenerationConfig(
            max_new_tokens=max_new_tokens,
            temperature=temp,
            do_sample=temp > 0,
            pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
        )

        with torch.no_grad():
            outputs = model.generate(**inputs, generation_config=gen_config)

        response = tokenizer.decode(
            outputs[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True
        )
        return response.strip()

    def _generate_vision(self, prompt, image, system_prompt=None, temperature=0.4):
        vision_model = ModelRouter().get_model_for_task(TaskType.VISION)
        try:
            pipe = self._manager.get_pipeline("image-text-to-text", model=vision_model)
            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "image": image},
                        {"type": "text", "text": prompt},
                    ],
                }
            ]
            result = pipe(
                messages,
                max_new_tokens=int(os.getenv("LOCAL_MAX_NEW_TOKENS", "1024")),
            )
            return result[0]["generated_text"][-1]["content"]
        except Exception as e:
            logger.warning("[HF] Vision pipeline failed: %s", e)
            return f"Nao foi possivel processar a imagem com modelo local: {e}"

    def health_check(self):
        try:
            self._manager.load_model(self.model_name)
            return True
        except Exception:
            return False