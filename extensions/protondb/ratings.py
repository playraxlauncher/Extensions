"""What ProtonDB says about a game, and how it is put."""

from __future__ import annotations

import requests

from playrax.api import tr

ADDRESS = "https://www.protondb.com/api/v1/reports/summaries/{number}.json"
#: From the best to the worst, with the colour of each.
TIERS = {"platinum": "#b4c7dc", "gold": "#cfb53b", "silver": "#a6a6a6", "bronze": "#cd7f32", "borked": "#e5534b"}
ORDER = {tier: -i for i, tier in enumerate(TIERS)}


class Unreachable(Exception):
    """ProtonDB did not answer."""


class Unknown(Exception):
    """Nobody has written about it."""


def fetch(number: str) -> dict:
    """On a worker."""
    if not number.isdigit():
        raise Unknown(number)
    try:
        answer = requests.get(ADDRESS.format(number=number), headers={"User-Agent": "Playrax"}, timeout=15)
        if answer.status_code == 404:
            raise Unknown(number)
        answer.raise_for_status()
        said = answer.json()
    except (requests.RequestException, ValueError) as exc:
        raise Unreachable(type(exc).__name__) from None
    if not isinstance(said, dict) or said.get("tier") not in TIERS:
        raise Unknown(number)                            # "pending", where there are too few to say
    text = lambda key: str(said.get(key) or "")          # noqa: E731
    return {"tier": said["tier"], "best": text("bestReportedTier"), "trend": text("trendingTier"), "sure": text("confidence"), "score": float(said.get("score") or 0), "total": int(said.get("total") or 0)}


def words(tier: str) -> str:
    return tr(f"protondb_{tier}") if tier in TIERS else ""


def told(said: dict) -> list[tuple[str, str, str]]:
    """``(what, how it is, icon)`` for all there is to say."""
    out = [(tr("protondb_rating"), words(said.get("tier", "")), "shield"), (tr("protondb_trend"), words(said.get("trend", "")), "sort"), (tr("protondb_best"), words(said.get("best", "")), "star"),
           (tr("protondb_reports"), f"{said.get('total', 0):,}".replace(",", " "), "users"), (tr("protondb_score"), f"{round(float(said.get('score') or 0) * 100)} %", "chart"),
           (tr("protondb_sure"), tr(f"protondb_sure_{said['sure']}") if said.get("sure") in ("strong", "good", "moderate", "low", "inadequate") else "", "info")]
    return [one for one in out if one[1]]


__all__ = ["ORDER", "TIERS", "Unknown", "Unreachable", "fetch", "told", "words"]
