"""Cálculo de próximas execuções para intervalos, cron e execução única.

Implementação autocontida (sem ``croniter``) com parser cron de 5 campos:
``minuto hora dia-do-mês mês dia-da-semana``. Suporta ``*``, listas,
intervalos (``a-b``), passos (``*/n``, ``a-b/n``, ``a/n``) e converte o
domingo ``7`` para ``0``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from core.scheduler.errors import SchedulerValidationError

_CRON_RANGES = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day_of_month", 1, 31),
    ("month", 1, 12),
    ("day_of_week", 0, 7),
)
_MAX_YEARS_AHEAD = 8


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_iso(value: datetime | None = None) -> str:
    current = value or utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).isoformat(timespec="microseconds")


def parse_iso(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip()
        if not text:
            raise SchedulerValidationError("data/hora ISO obrigatória")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise SchedulerValidationError(f"data/hora ISO inválida: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_cron_field(
    raw: str, name: str, minimum: int, maximum: int
) -> set[int]:
    values: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            raise SchedulerValidationError(f"campo cron vazio: {name}")
        if "/" in part:
            base, step_text = part.split("/", 1)
            try:
                step = int(step_text)
            except ValueError as exc:
                raise SchedulerValidationError(
                    f"passo cron inválido em {name}: {part!r}"
                ) from exc
            if step <= 0:
                raise SchedulerValidationError(
                    f"passo cron deve ser positivo em {name}"
                )
        else:
            base, step = part, 1
        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            start_text, end_text = base.split("-", 1)
            try:
                start, end = int(start_text), int(end_text)
            except ValueError as exc:
                raise SchedulerValidationError(
                    f"intervalo cron inválido em {name}: {part!r}"
                ) from exc
        else:
            if "/" in part:
                # Forma "a/n": de a até o máximo com passo n.
                try:
                    start = int(base)
                except ValueError as exc:
                    raise SchedulerValidationError(
                        f"valor cron inválido em {name}: {part!r}"
                    ) from exc
                end = maximum
            else:
                try:
                    start = end = int(base)
                except ValueError as exc:
                    raise SchedulerValidationError(
                        f"valor cron inválido em {name}: {part!r}"
                    ) from exc
        if start > end or start < minimum or end > maximum:
            raise SchedulerValidationError(
                f"valor fora do intervalo {minimum}-{maximum} em {name}: {part!r}"
            )
        values.update(range(start, end + 1, step))
    return values


def parse_cron(expression: str) -> dict[str, Any]:
    fields = str(expression or "").strip().split()
    if len(fields) != 5:
        raise SchedulerValidationError(
            "expressão cron deve ter 5 campos (minuto hora dia mês dia-semana)"
        )
    parsed: dict[str, Any] = {}
    for raw, (name, minimum, maximum) in zip(fields, _CRON_RANGES):
        values = _parse_cron_field(raw, name, minimum, maximum)
        if name == "day_of_week" and 7 in values:
            values.discard(7)
            values.add(0)
        parsed[name] = values
    parsed["day_of_month_restricted"] = fields[2].strip() != "*"
    parsed["day_of_week_restricted"] = fields[4].strip() != "*"
    return parsed


def _day_matches(
    parsed: dict[str, Any],
    day: int,
    weekday_sunday_zero: int,
    day_of_month: int,
    day_of_week: int,
) -> bool:
    if not parsed["day_of_month_restricted"] and not parsed["day_of_week_restricted"]:
        return True
    match_dom = day in parsed["day_of_month"]
    match_dow = weekday_sunday_zero in parsed["day_of_week"]
    if parsed["day_of_month_restricted"] and parsed["day_of_week_restricted"]:
        return match_dom or match_dow
    if parsed["day_of_month_restricted"]:
        return match_dom
    return match_dow


def next_cron_occurrence(expression: str, after: datetime | None = None) -> datetime:
    parsed = parse_cron(expression)
    current = parse_iso(after or utc_now())
    base = current.replace(second=0, microsecond=0) + timedelta(minutes=1)
    hours = sorted(parsed["hour"])
    minutes = sorted(parsed["minute"])
    day = base.date()
    last_day = day + timedelta(days=365 * _MAX_YEARS_AHEAD)
    while day <= last_day:
        if day.month in parsed["month"]:
            weekday = (day.weekday() + 1) % 7  # Python seg=0 -> cron dom=0
            if _day_matches(parsed, day.day, weekday, day.month, weekday):
                for hour in hours:
                    for minute in minutes:
                        candidate = datetime(
                            day.year,
                            day.month,
                            day.day,
                            hour,
                            minute,
                            tzinfo=timezone.utc,
                        )
                        if candidate >= base:
                            return candidate
        day += timedelta(days=1)
    raise SchedulerValidationError(
        "expressão cron não produz execução nos próximos anos"
    )


def compute_next_run(
    schedule_kind: str,
    *,
    after: datetime | None = None,
    interval_seconds: int = 0,
    cron_expression: str = "",
    run_at: str = "",
) -> datetime:
    base = parse_iso(after or utc_now())
    kind = str(schedule_kind or "").strip().lower()
    if kind == "interval":
        try:
            seconds = int(interval_seconds)
        except (TypeError, ValueError) as exc:
            raise SchedulerValidationError("interval_seconds deve ser inteiro") from exc
        if seconds < 1:
            raise SchedulerValidationError("interval_seconds deve ser >= 1")
        return base + timedelta(seconds=seconds)
    if kind == "cron":
        return next_cron_occurrence(cron_expression, base)
    if kind == "once":
        return parse_iso(run_at)
    raise SchedulerValidationError(
        "schedule_kind deve ser 'interval', 'cron' ou 'once'"
    )


def validate_schedule(
    *,
    schedule_kind: str,
    cron_expression: str = "",
    interval_seconds: int = 0,
    run_at: str = "",
    after: datetime | None = None,
) -> dict[str, Any]:
    """Valida e normaliza um agendamento; retorna próxima execução e campos."""
    kind = str(schedule_kind or "").strip().lower()
    if kind not in {"interval", "cron", "once"}:
        raise SchedulerValidationError(
            "schedule_kind deve ser 'interval', 'cron' ou 'once'"
        )
    base = parse_iso(after or utc_now())
    normalized: dict[str, Any] = {
        "schedule_kind": kind,
        "cron_expression": "",
        "interval_seconds": 0,
        "run_at": "",
    }
    if kind == "interval":
        try:
            seconds = int(interval_seconds)
        except (TypeError, ValueError) as exc:
            raise SchedulerValidationError("interval_seconds deve ser inteiro") from exc
        if seconds < 1 or seconds > 366 * 24 * 3600:
            raise SchedulerValidationError(
                "interval_seconds deve estar entre 1 e 31622400"
            )
        normalized["interval_seconds"] = seconds
        next_run = compute_next_run(kind, after=base, interval_seconds=seconds)
    elif kind == "cron":
        expression = " ".join(str(cron_expression or "").split())
        parse_cron(expression)
        normalized["cron_expression"] = expression
        next_run = next_cron_occurrence(expression, base)
    else:
        target = parse_iso(run_at)
        if target <= base:
            raise SchedulerValidationError("run_at deve estar no futuro")
        normalized["run_at"] = format_iso(target)
        next_run = target
    normalized["next_run_at"] = format_iso(next_run)
    return normalized
