"""Manifesto declarativo de plugins do RYO.

O manifesto é a fronteira de confiança do Plugin SDK:

- valida identificador, versão semver, capacidades e permissões RBAC;
- restringe capacidades a uma lista fechada;
- proíbe campos extras e tamanhos excessivos;
- calcula digest determinístico do pacote para o Marketplace detectar
  alterações/tampering antes de instalar ou ativar código.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from core.plugin.errors import (
    PluginCompatibilityError,
    PluginManifestError,
    PluginSecurityError,
)

PLATFORM_VERSION = "4.0.0"
MAX_MANIFEST_BYTES = 64 * 1024
MAX_PACKAGE_BYTES = 5 * 1024 * 1024
MAX_PACKAGE_FILES = 100

SUPPORTED_CAPABILITIES: frozenset[str] = frozenset(
    {"tools:register", "events:subscribe"}
)

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
PERMISSION_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}:[a-z][a-z0-9_-]{0,31}$")
ENTRYPOINT_RE = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_]*):([A-Za-z_][A-Za-z0-9_]*)$"
)
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,24}$")
HOMEPAGE_RE = re.compile(r"^https?://[^\s]{1,280}$")


def parse_semver(version: str) -> tuple[int, int, int, str]:
    match = SEMVER_RE.match(str(version or "").strip())
    if not match:
        raise PluginManifestError(f"Versão semver inválida: {version!r}")
    major, minor, patch, prerelease = match.groups()
    return int(major), int(minor), int(patch), prerelease or ""


def compare_semver(left: str, right: str) -> int:
    """Compara duas versões semver. Retorna -1, 0 ou 1.

    Pré-releases têm precedência menor que a versão estável equivalente.
    """
    lmaj, lmin, lpat, lpre = parse_semver(left)
    rmaj, rmin, rpat, rpre = parse_semver(right)
    core_left = (lmaj, lmin, lpat)
    core_right = (rmaj, rmin, rpat)
    if core_left != core_right:
        return -1 if core_left < core_right else 1
    if lpre == rpre:
        return 0
    if not lpre:
        return 1
    if not rpre:
        return -1
    return -1 if lpre < rpre else 1


class PluginManifest(BaseModel):
    """Manifesto validado (plugin.json) com campos estritos."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: Literal[1] = 1
    id: str = Field(min_length=3, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    version: str = Field(min_length=5, max_length=64)
    description: str = Field(default="", max_length=500)
    author: str = Field(default="", max_length=120)
    license: str = Field(default="MIT", max_length=60)
    homepage: str = Field(default="", max_length=300)
    tags: list[str] = Field(default_factory=list, max_length=10)
    capabilities: list[str] = Field(default_factory=list, max_length=4)
    permissions: list[str] = Field(default_factory=lambda: ["tools:use"], max_length=16)
    entrypoint: str = Field(min_length=3, max_length=160)
    min_platform_version: str = Field(default=PLATFORM_VERSION, max_length=64)
    max_platform_version: str | None = Field(default=None, max_length=64)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not ID_RE.match(value):
            raise ValueError(
                "id deve ter 3-64 caracteres [a-z0-9._-], começando por letra/número"
            )
        if ".." in value:
            raise ValueError("id não pode conter '..'")
        return value

    @field_validator("version", "min_platform_version")
    @classmethod
    def _validate_semver(cls, value: str) -> str:
        parse_semver(value)
        return value

    @field_validator("max_platform_version")
    @classmethod
    def _validate_max_version(cls, value: str | None) -> str | None:
        if value is not None:
            parse_semver(value)
        return value

    @field_validator("homepage")
    @classmethod
    def _validate_homepage(cls, value: str) -> str:
        if value and not HOMEPAGE_RE.match(value):
            raise ValueError("homepage deve ser uma URL http(s) válida")
        return value

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("tags duplicadas")
        for tag in value:
            if not TAG_RE.match(tag):
                raise ValueError(f"tag inválida: {tag!r}")
        return value

    @field_validator("capabilities")
    @classmethod
    def _validate_capabilities(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("capacidades duplicadas")
        unknown = sorted(set(value) - SUPPORTED_CAPABILITIES)
        if unknown:
            raise ValueError(
                "capacidades não suportadas: " + ", ".join(unknown)
            )
        return value

    @field_validator("permissions")
    @classmethod
    def _validate_permissions(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("permissões duplicadas")
        for permission in value:
            if not PERMISSION_RE.match(permission):
                raise ValueError(f"permissão RBAC inválida: {permission!r}")
        return value

    @field_validator("entrypoint")
    @classmethod
    def _validate_entrypoint(cls, value: str) -> str:
        if not ENTRYPOINT_RE.match(value):
            raise ValueError("entrypoint deve usar o formato modulo:Classe")
        return value

    @model_validator(mode="after")
    def _validate_consistency(self) -> "PluginManifest":
        if "tools:register" in self.capabilities and not self.permissions:
            raise ValueError(
                "plugins com tools:register precisam declarar permissions RBAC"
            )
        if (
            self.max_platform_version
            and compare_semver(self.min_platform_version, self.max_platform_version) > 0
        ):
            raise ValueError(
                "min_platform_version maior que max_platform_version"
            )
        return self

    def to_manifest_dict(self) -> dict[str, Any]:
        return self.model_dump()


def validate_manifest(data: Any) -> PluginManifest:
    if not isinstance(data, dict):
        raise PluginManifestError("Manifesto deve ser um objeto JSON")
    try:
        return PluginManifest.model_validate(data)
    except Exception as exc:
        raise PluginManifestError(str(exc)) from exc


def load_manifest_file(path: Path) -> PluginManifest:
    path = Path(path)
    try:
        if path.is_symlink() or not path.is_file():
            raise PluginManifestError(f"Manifesto inválido: {path.name}")
        size = path.stat().st_size
        if size > MAX_MANIFEST_BYTES:
            raise PluginManifestError("Manifesto excede 64 KiB")
        raw = json.loads(path.read_text(encoding="utf-8"))
    except PluginManifestError:
        raise
    except Exception as exc:
        raise PluginManifestError(f"Falha ao ler manifesto: {exc}") from exc
    return validate_manifest(raw)


def ensure_compatible(
    manifest: PluginManifest, platform_version: str = PLATFORM_VERSION
) -> None:
    if compare_semver(platform_version, manifest.min_platform_version) < 0:
        raise PluginCompatibilityError(
            f"Plugin {manifest.id} {manifest.version} exige plataforma >= "
            f"{manifest.min_platform_version} (atual {platform_version})"
        )
    if (
        manifest.max_platform_version
        and compare_semver(platform_version, manifest.max_platform_version) > 0
    ):
        raise PluginCompatibilityError(
            f"Plugin {manifest.id} {manifest.version} suporta plataforma <= "
            f"{manifest.max_platform_version} (atual {platform_version})"
        )


def is_compatible(
    manifest: PluginManifest, platform_version: str = PLATFORM_VERSION
) -> bool:
    try:
        ensure_compatible(manifest, platform_version)
    except PluginCompatibilityError:
        return False
    return True


def _iter_package_files(package_dir: Path) -> list[Path]:
    root = Path(package_dir)
    if root.is_symlink() or not root.is_dir():
        raise PluginSecurityError(f"Pacote de plugin inválido: {root}")
    files: list[Path] = []
    total_bytes = 0
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in {"__pycache__", ".git"} for part in relative.parts):
            continue
        if path.is_symlink():
            raise PluginSecurityError(
                f"Symlink não permitido no pacote: {relative.as_posix()}"
            )
        if path.is_dir():
            continue
        if path.suffix == ".pyc":
            continue
        if not path.is_file():
            raise PluginSecurityError(
                f"Arquivo especial não permitido: {relative.as_posix()}"
            )
        files.append(path)
        total_bytes += path.stat().st_size
        if len(files) > MAX_PACKAGE_FILES:
            raise PluginSecurityError("Pacote excede o limite de arquivos")
        if total_bytes > MAX_PACKAGE_BYTES:
            raise PluginSecurityError("Pacote excede o limite de 5 MiB")
    if not files:
        raise PluginSecurityError("Pacote de plugin vazio")
    return files


def compute_package_digest(package_dir: Path) -> str:
    """SHA-256 determinístico do conteúdo do pacote (ignora caches)."""
    root = Path(package_dir)
    digest = hashlib.sha256()
    for path in _iter_package_files(root):
        relative = path.relative_to(root).as_posix()
        content = path.read_bytes()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(len(content)).encode("ascii"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    return "sha256:" + digest.hexdigest()


def list_package_files(package_dir: Path) -> list[Path]:
    """Lista validada de arquivos que devem ser copiados no pacote."""
    return _iter_package_files(Path(package_dir))
