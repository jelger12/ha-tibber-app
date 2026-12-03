"""Tests for the read-only debug action."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import HOME_ID, FakeTibber


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_debug_query_returns_data(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    result = await hass.services.async_call(
        "tibber_app",
        "debug_query",
        {"query": "{ me { homes { id } } }"},
        blocking=True,
        return_response=True,
    )
    assert result == {"data": {"me": {"homes": [{"id": HOME_ID}]}}}
    assert fake_tibber.logins == 1


async def test_debug_query_returns_graphql_errors(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    fake_tibber.gql_errors = [{"message": "Cannot query field", "extensions": {"code": "X"}}]
    result = await hass.services.async_call(
        "tibber_app",
        "debug_query",
        {"query": "{ me { nope } }"},
        blocking=True,
        return_response=True,
    )
    assert result == {"errors": fake_tibber.gql_errors}


@pytest.mark.parametrize(
    "query",
    [
        "mutation X { me { a } }",
        "  MUTATION{ me { a } }",
        "query A { a } mutation B { b }",
    ],
)
async def test_debug_query_refuses_mutations(
    hass: HomeAssistant,
    fake_tibber: FakeTibber,
    config_entry: MockConfigEntry,
    query: str,
) -> None:
    await setup(hass, config_entry)
    calls = fake_tibber.gql_calls
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "tibber_app",
            "debug_query",
            {"query": query},
            blocking=True,
            return_response=True,
        )
    assert fake_tibber.gql_calls == calls


async def test_debug_query_allows_field_named_like_mutation(
    hass: HomeAssistant, fake_tibber: FakeTibber, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    fake_tibber.gql_errors = [{"message": "x"}]
    result = await hass.services.async_call(
        "tibber_app",
        "debug_query",
        {"query": "{ me { lastMutationTime } }"},
        blocking=True,
        return_response=True,
    )
    assert "errors" in result
