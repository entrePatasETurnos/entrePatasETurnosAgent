"""The ``list_prices`` step: which prices reach the model, and how they are written."""

from __future__ import annotations

import json
from typing import Any, cast

import anyio
import pytest

from entrepataseturnos_agent.chat.dogs import Dog
from entrepataseturnos_agent.chat.port import ChatStats
from entrepataseturnos_agent.chat.prices import NO_PRICE, prices_for
from entrepataseturnos_agent.chat.service import ChatService
from entrepataseturnos_agent.llm.port import Turn as ModelMessage
from entrepataseturnos_agent.tools.toolbox import ToolAnswer, Toolbox
from entrepataseturnos_agent.web.schemas import ChatRequest
from tests.fakes import FakeLLM
from tests.unit.test_dogs import ME, THOR, FakeTools, Sink, pets


def price(
    value: dict[str, Any], unit: str, size: str | None = None, coat: str | None = None
) -> Any:
    return {"id": 1, "size": size, "coat": coat, "unit": unit, "value": value}


def fixed(cents: int) -> dict[str, Any]:
    return {"kind": "fixed", "amountCents": cents}


def service(name: str, *prices: Any) -> dict[str, Any]:
    return {"id": 1, "code": "x", "name": name, "description": None, "prices": list(prices)}


# The shape of GET /v1/services (API spec 046, contracts/rest-api.md), with real amounts.
PRICE_LIST = json.dumps(
    {
        "categories": [
            {
                "category": "daycare",
                "name": "Creche",
                "services": [
                    service(
                        "Plano Elite",
                        price({"kind": "range", "minCents": 85000, "maxCents": 135000}, "month"),
                    ),
                    service("Diária de creche", price(fixed(8000), "day", "large")),
                    service("Creche comportamental", price({"kind": "on_request"}, "day")),
                ],
            },
            {
                "category": "grooming",
                "name": "Banho & Tosa",
                "services": [
                    service(
                        "Banho",
                        price(fixed(5000), "service", "small", "short"),
                        price(fixed(9000), "service", "large", "short"),
                        price(fixed(10000), "service", "large", "double"),
                    )
                ],
            },
        ]
    }
)


def lines(size: str | None, coat: str | None) -> dict[str, list[str]]:
    dog = Dog(id=1, name="Thor", size=size, coat=coat)
    return {item["service"]: item["prices"] for item in prices_for(PRICE_LIST, dog)}


def test_only_the_dogs_own_price() -> None:
    assert lines("large", "double") == {
        "Plano Elite": ["R$ 850,00 a R$ 1.350,00 por mês"],
        "Diária de creche": ["Grande: R$ 80,00 por dia"],
        "Creche comportamental": ["A combinar"],
        "Banho": ["Grande, Dupla pelagem: R$ 100,00 por serviço"],
    }


def test_an_unknown_size_or_coat_keeps_the_options() -> None:
    assert len(lines(None, None)["Banho"]) == 3
    assert lines("large", None)["Banho"] == [
        "Grande, Pelo curto: R$ 90,00 por serviço",
        "Grande, Dupla pelagem: R$ 100,00 por serviço",
    ]


def test_without_a_dog_every_option_is_kept() -> None:
    everything = {item["service"]: item["prices"] for item in prices_for(PRICE_LIST, None)}
    assert everything == lines(None, None)


def test_a_size_without_a_price_says_so() -> None:
    assert lines("giant", "short")["Diária de creche"] == [NO_PRICE]


def ask(services: ToolAnswer) -> dict[str, Any]:
    """What the model was told, for a large dog with a double coat (as the API writes them)."""
    thor = pets({**THOR, "size": "LARGE", "coat": "DOUBLE"})
    llm = FakeLLM()
    chat = ChatService(cast(Toolbox, FakeTools(thor, services)), llm, deadline_seconds=5)

    async def run() -> None:
        await chat.answer(ChatRequest(message="quanto é?"), ME, ChatStats(), sink=Sink())

    anyio.run(run)
    last = llm.calls[0][1][-1]
    assert isinstance(last, ModelMessage)
    data, _, _ = last.text.removeprefix("<data>").partition("</data>")
    return cast(dict[str, Any], json.loads(data))


def test_the_model_gets_the_dogs_prices() -> None:
    data = ask(ToolAnswer(PRICE_LIST))
    assert data["dogs"] == [{"name": "Thor", "size": "Grande", "coat": "Dupla pelagem"}]
    assert data["prices"][-1] == {
        "service": "Banho",
        "category": "Banho & Tosa",
        "description": None,
        "prices": ["Grande, Dupla pelagem: R$ 100,00 por serviço"],
    }


@pytest.mark.parametrize(
    "answer",
    [
        ToolAnswer("falhou", is_error=True),
        ToolAnswer('{"categories":[…[truncated]'),
        ToolAnswer(PRICE_LIST.replace("on_request", "auction")),
    ],
)
def test_the_chat_goes_on_without_a_price_list(answer: ToolAnswer) -> None:
    assert ask(answer)["prices"] is None
