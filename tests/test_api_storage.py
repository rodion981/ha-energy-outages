"""Exercise quota reservations against Home Assistant's real file-backed Store."""

import asyncio
from copy import deepcopy
from threading import get_ident
from unittest.mock import DEFAULT, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    flush_store,
)

from custom_components.alerts_energy_outages.api import (
    STORAGE_KEY,
    AlertsEnergyApiError,
    async_get_api,
)
from custom_components.alerts_energy_outages.const import API_URL, DOMAIN
from custom_components.alerts_energy_outages.diagnostics import (
    async_get_config_entry_diagnostics,
)


@pytest.fixture
def hass_storage():
    """Disable the plugin's mock storage for these tests."""
    return {}


@pytest.fixture
def hass_config_dir(tmp_path):
    """Keep real Store writes in a per-test directory."""
    return str(tmp_path)


@pytest.fixture
def storage_writers():
    """Intercept file writes below Store's error handling."""
    writers = storage if hasattr(storage, "write_utf8_file") else storage.json_helper
    with (
        patch.object(
            writers, "write_utf8_file", wraps=writers.write_utf8_file
        ) as direct,
        patch.object(
            writers, "write_utf8_file_atomic", wraps=writers.write_utf8_file_atomic
        ) as atomic,
    ):
        yield direct, atomic


async def test_store_serializes_request_cache_off_the_event_loop(
    hass, aioclient_mock, schedule
):
    loop_thread = get_ident()
    encoder_threads = []
    legacy = not hasattr(storage.json_helper, "prepare_save_json")
    method = "save_json" if legacy else "prepare_save_json"
    serialize = getattr(storage.json_helper, method)

    def observe_serialization(*args, **kwargs):
        envelope = args[1] if legacy else args[0]
        if envelope.get("key") == STORAGE_KEY:
            encoder_threads.append(get_ident())
        return serialize(*args, **kwargs)

    aioclient_mock.get(API_URL, json=[schedule])
    with patch.object(storage.json_helper, method, side_effect=observe_serialization):
        api = await async_get_api(hass)
        assert await api.async_get_schedules()

    assert len(encoder_threads) == 3  # Identity, request reservation and response.
    assert loop_thread not in encoder_threads


async def test_store_write_error_blocks_request_until_storage_recovers(
    hass, aioclient_mock, schedule, caplog, storage_writers
):
    aioclient_mock.get(API_URL, json=[schedule])
    api = await async_get_api(hass)
    for writer in storage_writers:
        writer.side_effect = WriteError("simulated disk failure")
    with pytest.raises(AlertsEnergyApiError, match="persist") as error:
        await api.async_get_schedules()
    assert error.value.code == "storage_error"
    assert f"Error writing config for {STORAGE_KEY}" in caplog.text
    assert aioclient_mock.call_count == 0

    for writer in storage_writers:
        writer.side_effect = None
    hass.data[DOMAIN].pop("_api")
    restored = await async_get_api(hass)
    assert await restored.async_get_schedules()
    assert aioclient_mock.call_count == 1


async def test_storage_failure_during_setup_allows_ha_to_retry(
    hass, entry, aioclient_mock, schedule, storage_writers, freezer
):
    aioclient_mock.get(API_URL, json=[schedule])
    for writer in storage_writers:
        writer.side_effect = WriteError("simulated disk failure")
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert aioclient_mock.call_count == 0

    for writer in storage_writers:
        writer.side_effect = None
    freezer.tick(60)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize("wrapped", [False, True], ids=["os-error", "ha-error"])
async def test_storage_read_error_allows_setup_and_flow_to_recover(
    hass, entry, directory, aioclient_mock, freezer, caplog, wrapped
):
    api = await async_get_api(hass)
    await api.async_get_schedules()
    await api.async_get_areas()
    hass.data[DOMAIN].pop("_api")
    load = Store.async_load

    async def fail_api_store(store):
        if store.key == STORAGE_KEY:
            error = PermissionError("private storage path")
            if wrapped:
                raise HomeAssistantError("private storage path") from error
            raise error
        return await load(store)

    with patch.object(Store, "async_load", fail_api_store):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        form = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        assert form["errors"] == {"base": "cannot_connect"}
        assert form["description_placeholders"]["error_detail"] == "Storage error"
        assert aioclient_mock.call_count == 2
    assert all(
        "private storage path" not in record.getMessage()
        for record in caplog.records
        if record.name.startswith(f"custom_components.{DOMAIN}")
    )

    freezer.tick(60)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    recovered = await hass.config_entries.flow.async_configure(form["flow_id"], {})
    assert not recovered["errors"]
    assert "error_detail" not in recovered["description_placeholders"]
    restored = await async_get_api(hass)
    assert restored._instance_id == api._instance_id
    assert restored.retry_delay("kyiv") == 840
    assert aioclient_mock.call_count == 2


@pytest.mark.parametrize("recovery", ["same-area", "other-area", "concurrent"])
async def test_unsaved_response_reaches_entities_and_recovers_without_another_get(
    hass, entry, aioclient_mock, schedule, freezer, recovery
):
    aioclient_mock.get(API_URL, json=[schedule])
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    api = await async_get_api(hass)
    changed = deepcopy(schedule)
    changed["today"][12] = 0
    changed["today"][13] = 1
    freezer.tick(901)
    original_write = Store._async_write_data
    writes = 0

    async def fail_outcome_write(store, *args):
        nonlocal writes
        if store.key == STORAGE_KEY:
            writes += 1
            if writes > 1:
                raise WriteError("simulated outcome write failure")
        await original_write(store, *args)

    with patch.object(api, "_async_fetch_rows", return_value=[changed]) as fetch:
        with patch.object(Store, "_async_write_data", fail_outcome_write):
            await coordinator.async_refresh()
            state = hass.states.get("sensor.alerts_energy_today_s_schedule")
            assert state.state == "13:00–14:00"
            assert state.attributes["data_is_cached"] is True
            snapshot, received_at = api.cached_schedule("kyiv")
            assert snapshot[0]["today"] == coordinator.data["today"]
            assert received_at == coordinator.last_successful_update == dt_util.utcnow()
            diagnostic = await async_get_config_entry_diagnostics(hass, entry)
            assert diagnostic["api_error"]["error_code"] == "storage_error"
            await coordinator.async_refresh()
            assert not coordinator.last_update_success

        if recovery == "concurrent":
            started = asyncio.Event()
            release = asyncio.Event()
            other_area_writes = 0

            async def pause_reservation(store, *args):
                nonlocal other_area_writes
                if store.key == STORAGE_KEY:
                    other_area_writes += 1
                    if other_area_writes == 1:
                        started.set()
                        await release.wait()
                await original_write(store, *args)

            with patch.object(Store, "_async_write_data", pause_reservation):
                other = asyncio.create_task(api.async_get_schedules("kyivska-oblast"))
                await asyncio.wait_for(started.wait(), timeout=2)
                refresh = asyncio.create_task(coordinator.async_refresh())
                await asyncio.sleep(0)
                assert not refresh.done()
                release.set()
                await asyncio.gather(other, refresh)
            # Only the other area's GET reservation and result.
            assert other_area_writes == 2
        elif recovery == "other-area":
            await api.async_get_schedules("kyivska-oblast")
            # The other area's confirmed snapshot already included Kyiv.
            with patch.object(Store, "_async_write_data", fail_outcome_write):
                await coordinator.async_refresh()
        else:
            await coordinator.async_refresh()
        assert coordinator.last_update_success
        state = hass.states.get("sensor.alerts_energy_today_s_schedule")
        assert state.attributes["data_is_cached"] is False

        # A fresh HTTP request still needs a durable reservation after the deadline.
        freezer.tick(901)
        with patch.object(Store, "_async_write_data", fail_outcome_write):
            await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert fetch.await_count == (1 if recovery == "same-area" else 2)


async def test_cancelled_setup_keeps_store_io_ordered(hass):
    started = asyncio.Event()
    release = asyncio.Event()
    write_data = Store._async_write_data

    async def hold_first_write(store, *args):
        if not started.is_set():
            started.set()
            await release.wait()
        await write_data(store, *args)

    with patch.object(
        Store, "_async_write_data", autospec=True, side_effect=hold_first_write
    ):
        first = asyncio.create_task(async_get_api(hass))
        await started.wait()
        first.cancel()
        second = asyncio.create_task(async_get_api(hass))
        await asyncio.sleep(0)
        cancelled_setup_waited = not first.done()
        second_setup_waited = not second.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        restored = await second
        assert restored is await async_get_api(hass)
    assert cancelled_setup_waited
    assert second_setup_waited


async def test_restart_after_store_response_write_error_keeps_quota(
    hass, aioclient_mock, schedule, freezer, storage_writers
):
    aioclient_mock.get(API_URL, json=[schedule])
    api = await async_get_api(hass)
    for writer in storage_writers:
        writer.side_effect = [DEFAULT, WriteError("simulated response write failure")]
    with pytest.raises(AlertsEnergyApiError, match="persist"):
        await api.async_get_schedules()
    assert aioclient_mock.call_count == 1

    for writer in storage_writers:
        writer.side_effect = None
    freezer.tick(60)
    hass.data[DOMAIN].pop("_api")
    restored = await async_get_api(hass)
    freezer.tick(840)
    with pytest.raises(AlertsEnergyApiError) as error:
        await restored.async_get_schedules()
    assert error.value.deferred
    assert error.value.retry_after == 60
    assert aioclient_mock.call_count == 1

    freezer.tick(60)
    assert await restored.async_get_schedules()
    assert aioclient_mock.call_count == 2


async def test_response_retry_after_is_written_during_graceful_shutdown(hass):
    api = await async_get_api(hass)
    original_state = hass.state

    async def rate_limited(path):
        hass.set_state(CoreState.stopping)
        raise AlertsEnergyApiError(
            "HTTP 429", code="http_error", http_status=429, retry_after=7200
        )

    try:
        with (
            patch.object(api, "_async_fetch_rows", side_effect=rate_limited),
            pytest.raises(AlertsEnergyApiError) as error,
        ):
            await api.async_get_schedules()
        assert error.value.http_status == 429
        await flush_store(api._store)
    finally:
        hass.set_state(original_state)

    hass.data[DOMAIN].pop("_api")
    restored = await async_get_api(hass)
    with pytest.raises(AlertsEnergyApiError) as error:
        await restored.async_get_schedules()
    assert error.value.deferred
    assert error.value.http_status == 429
    assert error.value.retry_after == 7200
