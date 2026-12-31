"""The person's dogs, and which one the conversation is about.

The last dog the person chose wins. With a session the graph remembers it; without one (or after a
restart) it is worked out again from the history the client sends with every message.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Sequence
from typing import Any, TypedDict

from entrepataseturnos_agent.web.schemas import Turn


class Dog(TypedDict):
    id: int
    name: str
    # Lower case, as in the price list ("large", "double"). None: not informed.
    size: str | None
    coat: str | None


def parse_dogs(text: str) -> list[Dog]:
    """The dogs in a ``pets_list_all`` result (it has cats too), oldest record first.

    Raises ``ValueError``, ``KeyError`` or ``TypeError`` if the text is not such a result.
    """
    dogs = [
        Dog(id=pet["id"], name=pet["name"], size=_lower(pet, "size"), coat=_lower(pet, "coat"))
        for pet in json.loads(text)["items"]
        if pet["species"] == "DOG"
    ]
    return sorted(dogs, key=lambda dog: dog["id"])  # a dog added later never renumbers the others


def _lower(pet: dict[str, Any], key: str) -> str | None:
    value: str | None = pet.get(key)
    return value.lower() if value else None


def option_lines(dogs: Sequence[Dog]) -> list[str]:
    return [f"{number}. {dog['name']}" for number, dog in enumerate(dogs, start=1)]


def select_dog(
    dogs: Sequence[Dog], history: Sequence[Turn], message: str, chosen: Dog | None = None
) -> Dog | None:
    """The dog chosen last, or None if the person still has to choose.

    ``chosen`` is the choice before ``history`` begins.
    """
    if len(dogs) == 1:
        return dogs[0]
    question = ""  # what the assistant said just before the person's turn
    for turn in (*history, Turn(role="user", text=message)):
        if turn.role == "assistant":
            question = turn.text
            continue
        found = _by_number(dogs, question, turn.text) or _by_name(dogs, turn.text)
        if len(found) == 1:
            chosen = found[0]
        elif found:  # "Thor e Mel", or two dogs with the same name: ask again
            chosen = None
        question = ""
    return chosen


def _by_number(dogs: Sequence[Dog], question: str, text: str) -> list[Dog]:
    """A bare number counts only if the question offered that same dog under that number."""
    answer = re.fullmatch(r"\s*([0-9]{1,3})\s*[.)]?\s*", text)
    if answer is None:
        return []
    offered = question.splitlines()
    return [
        dog
        for number, (dog, line) in enumerate(zip(dogs, option_lines(dogs), strict=True), start=1)
        if number == int(answer[1]) and line in offered
    ]


def _by_name(dogs: Sequence[Dog], text: str) -> list[Dog]:
    """Dogs whose name appears as whole words, ignoring case and accents."""
    rest = _plain(text)
    found: list[Dog] = []
    # Longest first, each match removed: "Mel Maria" does not also mean the dog "Mel".
    for name in sorted({_plain(dog["name"]) for dog in dogs}, key=len, reverse=True):
        rest, count = re.subn(rf"(?<!\w){re.escape(name)}(?!\w)", "\n", rest)
        if count:
            found += [dog for dog in dogs if _plain(dog["name"]) == name]
    return found


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))
