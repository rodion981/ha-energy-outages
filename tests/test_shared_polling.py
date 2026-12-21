"""Shared area polling, setup races and ownership cleanup."""

import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.alerts_energy_outages.api import (
    AlertsEnergyApi,
    AlertsEnergyApiError,
)
from custom_components.alerts_energy_outages.const import (
    DATA_AREAS,
    DEFAULT_OPERATOR,
    DOMAIN,
    SCAN_INTERVAL_SECONDS,
)
from custom_components.alerts_energy_outages.coordinator import (
    async_acquire_area,
    async_release_area,
)

FETCH = (
    "custom_components.alerts_energy_outages.api.AlertsEnergyApi.async_get_schedules"
)


def second_entry(hass, area="kyiv", queue="2.1", disable_polling=False):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Second",
        unique_id=f"{area}_{DEFAULT_OPERATOR}_{queue}",
        minor_version=2,
        data={"area": area, "operator": DEFAULT_OPERATOR, "queue": queue},
        pref_disable_polling=disable_polling,
    )
    entry.add_to_hass(hass)
    return entry


async def test_one_request_for_multiple_queues_and_surviving_owner(
    hass, entry, schedule, freezer
):
    second = deepcopy(schedule)
    second["queue"] = "2.1"
    with patch(FETCH, return_value=[schedule, second]) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        other = second_entry(hass)
        assert await hass.config_entries.async_setup(other.entry_id)
        await hass.async_block_till_done()
        assert fetch.call_count == 1
        first_coordinator = entry.runtime_data
        other_coordinator = other.runtime_data
        source = first_coordinator.source
        assert source is other_coordinator.source
        assert source.config_entry is None
        assert source.users == 2
        assert first_coordinator.data["queue"] == "2.2"
        assert other_coordinator.data["queue"] == "2.1"
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert source.users == 1
        boundary = datetime(2026, 10, 7, 9, tzinfo=UTC) + timedelta(
            seconds=SCAN_INTERVAL_SECONDS + 5
        )
        freezer.move_to(boundary)
        async_fire_time_changed(hass, boundary)
        await hass.async_block_till_done()
        assert fetch.call_count == 2
        assert await hass.config_entries.async_unload(other.entry_id)
        await hass.async_block_till_done()
        assert not hass.data[DOMAIN][DATA_AREAS]
        later = boundary + timedelta(minutes=5)
        freezer.move_to(later)
        async_fire_time_changed(hass, later)
        await hass.async_block_till_done()
        assert fetch.call_count == 2


async def test_concurrent_first_setups_are_coalesced(hass, entry, schedule):
    other = second_entry(hass)
    second = {**schedule, "queue": "2.1"}
    started = asyncio.Event()
    finish = asyncio.Event()

    async def read(area):
        started.set()
        await finish.wait()
        return [schedule, second]

    with patch(FETCH, side_effect=read) as fetch:
        first_task = asyncio.create_task(
            hass.config_entries.async_setup(entry.entry_id)
        )
        await started.wait()
        # Loading the integration schedules all pre-existing entries itself.
        await asyncio.sleep(0)
        finish.set()
        assert await first_task
        await hass.async_block_till_done()
        assert other.state.value == "loaded"
    assert fetch.call_count == 1
    assert entry.runtime_data.source is other.runtime_data.source


async def test_unloading_one_queue_keeps_shared_inflight_refresh(hass, entry, schedule):
    other_schedule = {**schedule, "queue": "2.1"}
    started, finish = asyncio.Event(), asyncio.Event()

    async def refresh(_area):
        started.set()
        await finish.wait()
        return [schedule, {**other_schedule, "today": [0] * 24}]

    with patch(FETCH, return_value=[schedule, other_schedule]) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        other = second_entry(hass)
        assert await hass.config_entries.async_setup(other.entry_id)
        await hass.async_block_till_done()
        old = entry.runtime_data
        remaining = other.runtime_data
        fetch.side_effect = refresh
        task = asyncio.create_task(old.async_refresh())
        try:
            await asyncio.wait_for(started.wait(), 5)
            assert await asyncio.wait_for(
                hass.config_entries.async_unload(entry.entry_id), 5
            )
            assert not task.done()
            assert remaining.source is old.source
            assert remaining.source.users == 1
        finally:
            finish.set()
            await asyncio.wait_for(task, 5)
        assert remaining.data["today"] == [0] * 24
        assert fetch.call_count == 2


async def test_different_areas_have_separate_sources(hass, entry, schedule):
    with patch(FETCH, return_value=[schedule]) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        other = second_entry(hass, "kyivska-oblast")
        assert await hass.config_entries.async_setup(other.entry_id)
        await hass.async_block_till_done()
    assert fetch.call_count == 2
    assert {call.args[0] for call in fetch.call_args_list} == {"kyiv", "kyivska-oblast"}
    assert len(hass.data[DOMAIN][DATA_AREAS]) == 2


async def test_initial_failure_discards_source_and_retries(hass, entry, schedule):
    with patch(FETCH, side_effect=AlertsEnergyApiError("offline")):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert not hass.data[DOMAIN][DATA_AREAS]
    with patch(FETCH, return_value=[schedule]):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert len(hass.data[DOMAIN][DATA_AREAS]) == 1


async def test_cancelled_acquire_cleans_clock_and_source(hass):
    started = asyncio.Event()

    async def read(area):
        started.set()
        await asyncio.Event().wait()

    api = AlertsEnergyApi(async_get_clientsession(hass))
    with patch(FETCH, side_effect=read):
        task = asyncio.create_task(async_acquire_area(hass, api, "kyiv"))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not hass.data[DOMAIN][DATA_AREAS]


async def test_cancelled_release_drains_before_same_area_can_be_acquired(
    hass, schedule
):
    started, finish, closing = asyncio.Event(), asyncio.Event(), asyncio.Event()
    api = AlertsEnergyApi(async_get_clientsession(hass))

    async def read(_area):
        started.set()
        await finish.wait()
        return [schedule]

    with patch(FETCH, return_value=[schedule]) as fetch:
        old = await async_acquire_area(hass, api, "kyiv")
        shutdown = old.async_shutdown
        fetch.side_effect = read
        refresh = asyncio.create_task(old.async_refresh())

        async def observe_shutdown():
            closing.set()
            await shutdown()

        with patch.object(old, "async_shutdown", side_effect=observe_shutdown):
            release = None
            acquire = None
            try:
                await asyncio.wait_for(started.wait(), 5)
                release = asyncio.create_task(async_release_area(hass, old))
                await asyncio.wait_for(closing.wait(), 5)
                release.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await release
                acquire = asyncio.create_task(async_acquire_area(hass, api, "kyiv"))
                await asyncio.sleep(0)
                assert hass.data[DOMAIN][DATA_AREAS]["kyiv"] is old
                assert not acquire.done()
                assert fetch.call_count == 2
            finally:
                finish.set()
                await asyncio.wait_for(refresh, 5)
                if acquire is not None:
                    new = await asyncio.wait_for(acquire, 5)
                    await asyncio.wait_for(async_release_area(hass, new), 5)
                if release is not None and not release.cancelled():
                    await asyncio.wait_for(release, 5)

    assert new is not old
    assert not hass.data[DOMAIN][DATA_AREAS]
    assert fetch.call_count == 3


async def test_disable_polling_and_enabled_subscriber(hass, entry, schedule, freezer):
    hass.config_entries.async_update_entry(entry, pref_disable_polling=True)
    with patch(FETCH, return_value=[schedule]) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        boundary = datetime(2026, 10, 7, 9, 1, 5, tzinfo=UTC)
        freezer.move_to(boundary)
        async_fire_time_changed(hass, boundary)
        await hass.async_block_till_done()
        assert fetch.call_count == 1
        other = second_entry(hass)
        assert await hass.config_entries.async_setup(other.entry_id)
        await hass.async_block_till_done()
        boundary += timedelta(seconds=SCAN_INTERVAL_SECONDS + 5)
        freezer.move_to(boundary)
        async_fire_time_changed(hass, boundary)
        await hass.async_block_till_done()
        assert fetch.call_count == 2
        assert await hass.config_entries.async_unload(other.entry_id)
        await hass.async_block_till_done()
        boundary += timedelta(seconds=65)
        freezer.move_to(boundary)
        async_fire_time_changed(hass, boundary)
        await hass.async_block_till_done()
        assert fetch.call_count == 2
