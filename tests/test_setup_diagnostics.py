"""Safe, actionable setup diagnostics without new API requests or secrets."""

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from aiohttp import ClientConnectionError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from custom_components.alerts_energy_outages.api import (
    STORAGE_KEY,
    AlertsEnergyApiError,
    async_get_api,
)
from custom_components.alerts_energy_outages.const import API_BASE_URL, API_URL, DOMAIN

FLOW_API = "custom_components.alerts_energy_outages.config_flow.AlertsEnergyApi"
SENSITIVE = "test-secret-DO-NOT-LOG https://user:password@example.invalid/token"


@pytest.mark.parametrize("status", [401, 403, 429, 500])
async def test_http_error_is_visible_in_form_and_log_without_body(
    hass, aioclient_mock, caplog, status
):
    aioclient_mock.get(f"{API_BASE_URL}/atus", status=status, text=SENSITIVE)
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert form["errors"] == {"base": "cannot_connect"}
    detail = form["description_placeholders"]["error_detail"]
    assert f"HTTP {status}" in detail
    assert f"setup failed at user: {detail}" in caplog.text
    assert SENSITIVE not in caplog.text + json.dumps(form["description_placeholders"])
    if status == 429:
        assert "retry_after=900 s" in detail
    again = await hass.config_entries.flow.async_configure(form["flow_id"], {})
    assert "Request deferred" in again["description_placeholders"]["error_detail"]
    assert f"HTTP {status}" in again["description_placeholders"]["error_detail"]
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ("timeout", "Request timed out"),
        ("connection", "Connection error"),
        ("json", "Invalid JSON"),
        ("shape", "Invalid response"),
    ],
)
async def test_transport_and_payload_diagnostics(
    hass, aioclient_mock, response, expected
):
    url = f"{API_BASE_URL}/atus"
    if response == "timeout":
        aioclient_mock.get(url, exc=TimeoutError(SENSITIVE))
    elif response == "connection":
        aioclient_mock.get(url, exc=ClientConnectionError(SENSITIVE))
    elif response == "json":
        aioclient_mock.get(
            url, text=SENSITIVE, headers={"Content-Type": "application/json"}
        )
    else:
        aioclient_mock.get(url, json={"unexpected": SENSITIVE})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert form["description_placeholders"]["error_detail"] == expected


@pytest.mark.parametrize(
    ("step", "method"),
    [
        ("user", "async_get_areas"),
        ("reconfigure", "async_get_areas"),
        ("locality", "async_get_children"),
        ("operator", "async_get_operators"),
        ("queue", "async_get_queues"),
    ],
)
async def test_every_flow_stage_has_safe_diagnostics(
    hass, entry, directory, caplog, step, method
):
    error = AlertsEnergyApiError(SENSITIVE, code="http_error", http_status=403)
    context = (
        {"source": "reconfigure", "entry_id": entry.entry_id}
        if step == "reconfigure"
        else {"source": "user"}
    )
    data = (
        {"area": "kyivska-oblast"}
        if step == "locality"
        else {"area": "kyiv"}
        if step in {"operator", "queue"}
        else None
    )
    with patch(f"{FLOW_API}.{method}", side_effect=error):
        form = await hass.config_entries.flow.async_init(
            DOMAIN, context=context, data=data
        )
        if step == "queue":
            form = await hass.config_entries.flow.async_configure(
                form["flow_id"], {"operator": "kyiv_oblenergo"}
            )
    assert form["step_id"] == step
    assert form["description_placeholders"]["error_detail"] == "HTTP 403"
    assert f"setup failed at {step}: HTTP 403" in caplog.text
    assert SENSITIVE not in caplog.text


async def test_recovery_clears_form_error_details(hass, directory):
    with patch(
        f"{FLOW_API}.async_get_areas",
        side_effect=AlertsEnergyApiError(SENSITIVE, code="timeout"),
    ):
        form = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
    recovered = await hass.config_entries.flow.async_configure(form["flow_id"], {})
    assert not recovered["errors"]
    assert "error_detail" not in recovered["description_placeholders"]


@pytest.mark.parametrize(
    "code,status",
    [(SENSITIVE, 429), ([], True), ("http_error", 999), ("http_error", SENSITIVE)],
)
def test_diagnostic_allowlist(code, status):
    error = AlertsEnergyApiError(
        SENSITIVE,
        code=code,
        http_status=status,
        deferred=True,
        retry_after=float("inf"),
    )
    assert SENSITIVE not in error.diagnostic
    assert "inf" not in error.diagnostic


async def test_original_http_cause_survives_restart_and_retry_countdown(
    hass, hass_storage, aioclient_mock, freezer
):
    aioclient_mock.get(
        API_URL, status=429, headers={"Retry-After": "3600"}, text=SENSITIVE
    )
    api = await async_get_api(hass)
    with pytest.raises(AlertsEnergyApiError):
        await api.async_get_schedules()
    assert SENSITIVE not in json.dumps(hass_storage[STORAGE_KEY])
    hass.data[DOMAIN].pop("_api")
    restored = await async_get_api(hass)
    freezer.move_to(dt_util.utcnow() + timedelta(seconds=900))
    with pytest.raises(AlertsEnergyApiError) as failure:
        await restored.async_get_schedules()
    assert failure.value.http_status == 429
    assert (
        failure.value.diagnostic
        == "Request deferred; last failure: HTTP 429; retry_after=2700 s"
    )
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize(
    "filename", ["strings.json", "translations/en.json", "translations/uk.json"]
)
def test_translated_setup_error_includes_reason_placeholder(filename):
    data = json.loads(
        (Path("custom_components/alerts_energy_outages") / filename).read_text(
            encoding="utf-8"
        )
    )
    assert "{error_detail}" in data["config"]["error"]["cannot_connect"]


@pytest.mark.parametrize(
    ("path", "method", "args"),
    [
        ("atus", "async_get_areas", ()),
        ("atus/UA32000000000030281", "async_get_children", ("UA32000000000030281",)),
        ("source-registry/areas/kyiv/suppliers", "async_get_operators", ("kyiv",)),
    ],
)
async def test_directory_cache_survives_restart_and_expires_normally(
    hass, hass_storage, aioclient_mock, freezer, path, method, args
):
    aioclient_mock.get(f"{API_BASE_URL}/{path}", json=[])
    api = await async_get_api(hass)
    await asyncio.gather(*(getattr(api, method)(*args) for _ in range(8)))
    assert aioclient_mock.call_count == 1
    hass.data[DOMAIN].pop("_api")
    restored = await async_get_api(hass)
    await getattr(restored, method)(*args)
    assert aioclient_mock.call_count == 1
    freezer.move_to(dt_util.utcnow() + timedelta(seconds=899))
    await getattr(restored, method)(*args)
    assert aioclient_mock.call_count == 1
    freezer.move_to(dt_util.utcnow() + timedelta(seconds=2))
    await getattr(restored, method)(*args)
    assert aioclient_mock.call_count == 2


async def test_directory_retry_after_and_cause_survive_restart(
    hass, hass_storage, aioclient_mock
):
    aioclient_mock.get(
        f"{API_BASE_URL}/atus", status=429, headers={"Retry-After": "3600"}
    )
    api = await async_get_api(hass)
    with pytest.raises(AlertsEnergyApiError):
        await api.async_get_areas()
    hass.data[DOMAIN].pop("_api")
    restored = await async_get_api(hass)
    with pytest.raises(AlertsEnergyApiError) as failure:
        await restored.async_get_areas()
    assert failure.value.http_status == 429
    assert failure.value.deferred
    assert failure.value.retry_after == 3600
    assert aioclient_mock.call_count == 1


async def test_dedicated_api_session_does_not_modify_shared_ha_session(hass):
    default = async_get_clientsession(hass)
    before = getattr(default, "_retry_connection", None)
    api = await async_get_api(hass)
    assert api._session is not default
    assert not api._session._retry_connection
    assert getattr(default, "_retry_connection", None) == before


async def test_failed_initialization_reuses_one_ha_managed_session(hass):
    with patch(
        "custom_components.alerts_energy_outages.api.Store.async_save",
        side_effect=OSError(SENSITIVE),
    ):
        for _ in range(3):
            with pytest.raises(AlertsEnergyApiError):
                await async_get_api(hass)
            session = hass.data[DOMAIN]["_api_session"]
    api = await async_get_api(hass)
    assert api._session is session
    assert not session.closed


async def test_preflight_storage_error_does_not_invent_connection_failure(
    hass, aioclient_mock
):
    aioclient_mock.get(API_URL, json=[])
    api = await async_get_api(hass)
    with patch.object(api._store, "async_save", side_effect=OSError(SENSITIVE)):
        with pytest.raises(AlertsEnergyApiError) as failure:
            await api.async_get_schedules()
    assert failure.value.diagnostic == "Storage error"
    assert aioclient_mock.call_count == 0
    assert await api.async_get_schedules() == []
    assert aioclient_mock.call_count == 1


async def test_invalid_directory_is_a_persisted_failure_without_response_data(
    hass, hass_storage, aioclient_mock
):
    aioclient_mock.get(f"{API_BASE_URL}/atus", json=[{"katottg": SENSITIVE}])
    api = await async_get_api(hass)
    with pytest.raises(AlertsEnergyApiError) as failure:
        await api.async_get_areas()
    assert failure.value.code == "invalid_response"
    stored = hass_storage[STORAGE_KEY]["data"]["requests"]["atus"]
    assert stored["failed"]
    assert "rows" not in stored
    assert SENSITIVE not in json.dumps(stored)
    hass.data[DOMAIN].pop("_api")
    restored = await async_get_api(hass)
    with pytest.raises(AlertsEnergyApiError) as deferred:
        await restored.async_get_areas()
    assert deferred.value.diagnostic.startswith(
        "Request deferred; last failure: Invalid response"
    )
    assert aioclient_mock.call_count == 1


async def test_unknown_directory_fields_are_not_persisted(
    hass, hass_storage, aioclient_mock, directory
):
    aioclient_mock.clear_requests()
    row = {
        **directory["root"][0],
        "unexpected": SENSITIVE,
        "full_name": {"unexpected": SENSITIVE},
    }
    aioclient_mock.get(f"{API_BASE_URL}/atus", json=[row])
    api = await async_get_api(hass)
    assert (await api.async_get_areas())[0].slug == "kyiv"
    assert SENSITIVE not in json.dumps(hass_storage[STORAGE_KEY])


async def test_cancelled_request_reports_interruption_not_connection_error(hass):
    api = await async_get_api(hass)
    started = asyncio.Event()

    async def blocked(path):
        started.set()
        await asyncio.Event().wait()

    with patch.object(api, "_async_fetch_rows", side_effect=blocked):
        task = asyncio.create_task(api.async_get_schedules())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    with pytest.raises(AlertsEnergyApiError) as deferred:
        await api.async_get_schedules()
    assert "interrupted" in deferred.value.diagnostic


async def test_transport_disconnect_makes_only_one_request(hass, socket_enabled):
    requests = 0
    finished = asyncio.Event()

    async def disconnect(reader, writer):
        nonlocal requests
        try:
            await reader.readuntil(b"\r\n\r\n")
            requests += 1
            writer.transport.abort()
        finally:
            writer.close()
            await writer.wait_closed()
            finished.set()

    server = await asyncio.start_server(disconnect, "127.0.0.1", 0)
    try:
        port = server.sockets[0].getsockname()[1]
        api = await async_get_api(hass)
        with (
            patch(
                "custom_components.alerts_energy_outages.api.API_BASE_URL",
                f"http://127.0.0.1:{port}",
            ),
            patch(
                "custom_components.alerts_energy_outages.credentials.API_KEY",
                "fake-local-test-key",
            ),
        ):
            with pytest.raises(AlertsEnergyApiError) as failure:
                await api.async_get_schedules()
            assert failure.value.code == "connection_error"
            await finished.wait()
            assert requests == 1
            with pytest.raises(AlertsEnergyApiError) as deferred:
                await api.async_get_schedules()
            assert deferred.value.deferred
            assert requests == 1
    finally:
        server.close()
        await server.wait_closed()
