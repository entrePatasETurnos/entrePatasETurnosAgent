"""Spec 004 research R8: tool activity is shown as a coarse kind, never as the tool itself."""

from __future__ import annotations

import pytest

from entrepataseturnos_agent.tools.registry import (
    ACTIVITY_KINDS,
    ACTIVITY_LABELS,
    ENTREPATAS_MCP,
    activity_for,
)

KINDS = {"availability", "bookings", "pets", "account", "schedule", "info"}


def test_every_allowlisted_tool_has_a_kind() -> None:
    assert set(ENTREPATAS_MCP.allowed_tools) <= set(ACTIVITY_KINDS)


def test_the_map_names_only_allowlisted_tools() -> None:
    assert set(ACTIVITY_KINDS) <= set(ENTREPATAS_MCP.allowed_tools)


def test_kinds_come_from_the_fixed_vocabulary() -> None:
    assert set(ACTIVITY_KINDS.values()) <= KINDS


def test_unknown_tool_is_a_generic_lookup() -> None:
    assert activity_for("stays_cancel") == ("lookup", "Consultando informações…")


@pytest.mark.parametrize("kind", sorted(ACTIVITY_LABELS))
def test_labels_never_reveal_tool_names(kind: str) -> None:
    label = ACTIVITY_LABELS[kind]  # type: ignore[index]
    assert label.endswith("…")
    assert "_" not in label
    assert not any(name in label for name in ENTREPATAS_MCP.allowed_tools)


def test_example_mapping() -> None:
    assert activity_for("stays_free_dates") == ("availability", "Consultando disponibilidade…")
