"""Choosing one of the person's dogs, over messages that carry their own history."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, cast

import anyio
import pytest
from pydantic import SecretStr

from entrepataseturnos_agent.chat.dogs import Dog, select_dog
from entrepataseturnos_agent.chat.port import ChatStats
from entrepataseturnos_agent.chat.service import ChatService
from entrepataseturnos_agent.llm.port import ToolSpec
from entrepataseturnos_agent.tools.catalog import CatalogEntry
from entrepataseturnos_agent.tools.client import McpUnavailable
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from entrepataseturnos_agent.tools.toolbox import ToolAnswer, Toolbox
from entrepataseturnos_agent.web.auth import CallerIdentity
from entrepataseturnos_agent.web.schemas import ChatRequest, Turn
from tests.fakes import FakeLLM

THOR = {"id": 1, "name": "Thor", "species": "DOG"}
MEL = {"id": 2, "name": "Mel", "species": "DOG"}
MINGAU = {"id": 3, "name": "Mingau", "species": "CAT"}
ME = CallerIdentity("42", SecretStr("token"), "p", 0.0)


# Everything the registry allows: more than the model may see.
CATALOG = CatalogEntry(
    instructions="",
    tools=tuple(
        ToolSpec(name, "", {"type": "object"}) for name in sorted(ENTREPATAS_MCP.allowed_tools)
    ),
)


class FakeTools:
    def __init__(self, pets: ToolAnswer, services: ToolAnswer | None = None) -> None:
        self.pets = pets
        self.services = services or ToolAnswer("not available", is_error=True)

    async def available(self) -> CatalogEntry:
        return CATALOG

    async def call(
        self, name: str, arguments: Mapping[str, Any], identity: CallerIdentity
    ) -> ToolAnswer:
        assert identity is ME
        if name == "services_list":
            return self.services
        return self.pets if name == "pets_list_all" else ToolAnswer('{"name":"Ana"}')


class Sink:
    text = ""

    async def delta(self, text: str) -> None:
        self.text += text

    async def activity(self, kind: str, label: str) -> None: ...


def named(number: int, name: str) -> Dog:
    return Dog(id=number, name=name, size=None, coat=None)


def pets(*items: dict[str, Any]) -> ToolAnswer:
    return ToolAnswer(json.dumps({"items": items}))


def ask(answer: ToolAnswer, message: str, history: tuple[Turn, ...] = ()) -> str:
    service = ChatService(cast(Toolbox, FakeTools(answer)), FakeLLM(), deadline_seconds=5)
    sink = Sink()

    async def run() -> None:
        request = ChatRequest(message=message, history=history)
        await service.answer(request, ME, ChatStats(), sink=sink)

    anyio.run(run)
    return sink.text


def test_asks_then_remembers_the_choice() -> None:
    mine = pets(MEL, MINGAU, THOR)
    question = ask(mine, "quero um banho")
    assert question.splitlines()[1:] == ["1. Thor", "2. Mel"]  # no cat
    history: tuple[Turn, ...] = (
        Turn(role="user", text="quero um banho"),
        Turn(role="assistant", text=question),
    )
    chosen = ask(mine, "2", history)
    assert chosen == "Cachorro selecionado: Mel."
    history += (Turn(role="user", text="2"), Turn(role="assistant", text=chosen))
    assert ask(mine, "amanhã de manhã", history) == chosen
    assert ask(mine, "na verdade, o THOR", history) == "Cachorro selecionado: Thor."


def test_one_dog_is_chosen_and_no_dog_is_fine() -> None:
    assert ask(pets(THOR, MINGAU), "oi") == "Cachorro selecionado: Thor."
    assert ask(pets(MINGAU), "oi") == "Para qual cachorro?"  # the model still answers


@pytest.mark.parametrize(
    "answer", [ToolAnswer("falhou", is_error=True), ToolAnswer('{"items":[…[truncated]')]
)
def test_a_failed_list_is_not_an_empty_list(answer: ToolAnswer) -> None:
    with pytest.raises(McpUnavailable):
        ask(answer, "oi")


@pytest.mark.parametrize(
    ("names", "message", "expected"),
    [
        (["Mel", "Mel Maria"], "a mel maria", 2),
        (["Mel", "Mel Maria"], "a Mel", 1),
        (["José", "Thor"], "o jose", 1),
        (["Mel", "Thor"], "melhor horário?", None),
        (["Mel", "Thor"], "Mel e Thor", None),
        (["Mel", "Mel"], "Mel", None),
        (["Mel", "Thor"], "2", None),  # a number nobody asked for
    ],
)
def test_names(names: list[str], message: str, expected: int | None) -> None:
    dogs = [named(i, n) for i, n in enumerate(names, start=1)]
    chosen = select_dog(dogs, (), message)
    assert (chosen["id"] if chosen else None) == expected


def test_a_number_is_ignored_when_the_list_changed() -> None:
    history = (Turn(role="assistant", text="Para qual?\n1. Thor\n2. Mel\n3. Bob"),)
    now = [named(1, "Thor"), named(3, "Bob")]
    assert select_dog(now, history, "2") is None
