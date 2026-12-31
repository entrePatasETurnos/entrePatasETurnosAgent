"""The price list, reduced to what applies to the chosen dog and written out for the model.

An exact filter, not a similarity search: a price is right only for its own size and coat. The
model gets finished text ("R$ 100,00"), so it never converts centavos.
"""

from __future__ import annotations

import json
from typing import Any, TypedDict

from entrepataseturnos_agent.chat.dogs import Dog

# The website's words (entrePatasETurnosWEB/src/lib/price-list.ts).
SIZES = {"small": "Pequeno", "medium": "Médio", "large": "Grande", "giant": "Gigante"}
COATS = {"short": "Pelo curto", "double": "Dupla pelagem", "long": "Pelo longo"}
UNITS = {"month": "por mês", "day": "por dia", "service": "por serviço", "package": "por pacote"}
NO_PRICE = "Sem preço cadastrado para este porte e pelagem"


class ServicePrices(TypedDict):
    service: str
    category: str
    description: str | None
    prices: list[str]


def prices_for(text: str, dog: Dog | None) -> list[ServicePrices]:
    """Every service in a ``services_list`` result, with only the prices that fit ``dog``.

    Without a dog, all of them.

    Raises ``ValueError``, ``KeyError`` or ``TypeError`` if the text is not such a result.
    """
    return [
        ServicePrices(
            service=service["name"],
            category=category["name"],
            description=service["description"],
            # Never drop a service: without a line the model could not tell "no price for this
            # size" from "we do not offer it".
            prices=[_line(price) for price in service["prices"] if _fits(price, dog)] or [NO_PRICE],
        )
        for category in json.loads(text)["categories"]
        for service in category["services"]
    ]


def _fits(price: dict[str, Any], dog: Dog | None) -> bool:
    """A price without a size or coat is for any dog. A dog without one keeps every option."""
    if dog is None:
        return True
    return all(
        wanted is None or has is None or wanted == has
        for wanted, has in ((price["size"], dog["size"]), (price["coat"], dog["coat"]))
    )


def _line(price: dict[str, Any]) -> str:
    """``Grande, Dupla pelagem: R$ 100,00 por serviço``"""
    labels = []
    if price["size"] is not None:
        labels.append(SIZES[price["size"]])
    if price["coat"] is not None:
        labels.append(COATS[price["coat"]])
    amount = _amount(price["value"], UNITS[price["unit"]])
    return f"{', '.join(labels)}: {amount}" if labels else amount


def _amount(value: dict[str, Any], unit: str) -> str:
    match value["kind"]:
        case "fixed":
            return f"{_reais(value['amountCents'])} {unit}"
        case "range":
            return f"{_reais(value['minCents'])} a {_reais(value['maxCents'])} {unit}"
        case "on_request":
            return "A combinar"
        case kind:
            raise ValueError(f"unknown price kind {kind!r}")


def _reais(cents: int) -> str:
    """135000 → ``R$ 1.350,00``. Integers only: money never becomes a float."""
    whole = f"{cents // 100:,}".replace(",", ".")
    return f"R$ {whole},{cents % 100:02d}"
