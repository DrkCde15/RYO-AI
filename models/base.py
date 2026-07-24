from abc import ABC, abstractmethod


class BaseProvider(ABC):

    @abstractmethod
    def get_response(self, prompt, image=None, system_prompt=None, temperature=0.4):
        ...

    @abstractmethod
    def health_check(self):
        ...