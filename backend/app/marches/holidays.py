"""Calendrier des jours ouvrables (week-end + jours fériés fixes et variables), à partir de rules/jours_feries.yaml."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any


@dataclass(frozen=True)
class Holiday:
    date: date
    libelle: str
    statut: str
    type: str  # fixe | variable

    def as_dict(self) -> dict[str, str]:
        return {"date": self.date.isoformat(), "libelle": self.libelle, "statut": self.statut, "type": self.type}


class HolidayCalendar:
    """Calendrier déterministe. Aucune date n'est devinée : une année sans fêtes variables configurées est signalée."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.weekend: set[int] = set(data.get("jours_non_ouvrables_hebdo", [5, 6]))
        self.statut_hebdo: str = data.get("statut_hebdo", "")
        self._fixes: list[dict[str, Any]] = list(data.get("fixes", []))
        self._variables: dict[int, list[Holiday]] = {}
        for year, items in (data.get("variables") or {}).items():
            self._variables[int(year)] = [
                Holiday(date=_as_date(i["date"]), libelle=i["libelle"], statut=i["statut"], type="variable")
                for i in items
            ]

    @property
    def years_with_variable_holidays(self) -> set[int]:
        return set(self._variables)

    def holidays_of_year(self, year: int) -> list[Holiday]:
        out = [Holiday(date=date(year, f["mois"], f["jour"]), libelle=f["libelle"], statut=f["statut"], type="fixe")
               for f in self._fixes]
        out.extend(self._variables.get(year, []))
        return sorted(out, key=lambda h: h.date)

    def holiday(self, d: date) -> Holiday | None:
        for h in self.holidays_of_year(d.year):
            if h.date == d:
                return h
        return None

    def is_weekend(self, d: date) -> bool:
        return d.weekday() in self.weekend

    def is_working_day(self, d: date) -> bool:
        return not self.is_weekend(d) and self.holiday(d) is None

    def holidays_between(self, start: date, end: date) -> list[Holiday]:
        if end < start:
            start, end = end, start
        out: list[Holiday] = []
        for year in range(start.year, end.year + 1):
            out.extend(h for h in self.holidays_of_year(year) if start <= h.date <= end)
        return out

    def missing_variable_years(self, start: date, end: date) -> list[int]:
        if end < start:
            start, end = end, start
        return [y for y in range(start.year, end.year + 1) if y not in self._variables]

    def next_working_day(self, d: date) -> date:
        while not self.is_working_day(d):
            d += timedelta(days=1)
        return d

    def previous_working_day(self, d: date) -> date:
        while not self.is_working_day(d):
            d -= timedelta(days=1)
        return d

    def working_days_in(self, start: date, end_exclusive: date) -> int:
        n, d = 0, start
        while d < end_exclusive:
            if self.is_working_day(d):
                n += 1
            d += timedelta(days=1)
        return n


def _as_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))
