from __future__ import annotations

import re


class PasswordPolicy:
    MIN_LENGTH = 8
    REQUIRE_UPPER = True
    REQUIRE_LOWER = True
    REQUIRE_DIGIT = True
    REQUIRE_SPECIAL = True

    @classmethod
    def validate(cls, password: str) -> tuple[bool, str]:
        if len(password) < cls.MIN_LENGTH:
            return False, f"Senha deve ter no minimo {cls.MIN_LENGTH} caracteres."
        if cls.REQUIRE_UPPER and not re.search(r"[A-Z]", password):
            return False, "Senha deve conter pelo menos uma letra maiuscula."
        if cls.REQUIRE_LOWER and not re.search(r"[a-z]", password):
            return False, "Senha deve conter pelo menos uma letra minuscula."
        if cls.REQUIRE_DIGIT and not re.search(r"\d", password):
            return False, "Senha deve conter pelo menos um numero."
        if cls.REQUIRE_SPECIAL and not re.search(r"[!@#$%^&*(),.?\":{}|<>_\-+]", password):
            return False, "Senha deve conter pelo menos um caractere especial."
        return True, ""

    @classmethod
    def strength(cls, password: str) -> str:
        score = 0
        if len(password) >= cls.MIN_LENGTH:
            score += 1
        if len(password) >= 12:
            score += 1
        if re.search(r"[A-Z]", password):
            score += 1
        if re.search(r"[a-z]", password):
            score += 1
        if re.search(r"\d", password):
            score += 1
        if re.search(r"[!@#$%^&*(),.?\":{}|<>_\-+]", password):
            score += 1
        if score <= 2:
            return "fraca"
        if score <= 4:
            return "media"
        return "forte"
