# Alerts Energy Outages: робота з репозиторієм

## Архітектура
- `custom_components/alerts_energy_outages/`: custom integration, domain `alerts_energy_outages`.
- `brand/icon.png`, `brand/icon@2x.png`: іконка Alerts Energy для HA 2026.3+ (RGBA 256/512 px), джерело в `docs/BRANDING.md`. Старі HA її не використовують; HACS 2.0.5 може показувати заглушку замість локальної іконки.
- `manifest.json`, `hacs.json`: версія/HA metadata; `const.py`: operator, endpoint, polling, source timezone.
- `config_flow.py`: область → район/громада/населений пункт → оператор → черга; retry/back, duplicate protection, atomic reconfigure зі збереженням entity identity.
- `api.py`: HA-managed aiohttp session; авторизовані GET /atus, /atus/{katottg}, /source-registry/areas/{area}/{suppliers,shutdowns}; Territory validation. Міський довідник не визначає чергу або оператора за адресою.
- Setup diagnostics use only `AlertsEnergyApiError.diagnostic` allowlisted metadata; never log/display raw exceptions or responses. Preserve HTTP cause through deferred/restarted requests. Directory caches/deadlines are persisted with strict path allowlisting. API factory uses its own HA-shutdown-managed session; `_retry_connection=False` is an isolated aiohttp compatibility shim, never applied to HA's shared session; retain the transport disconnect regression.
- `async_get_api(hass)`: єдиний клієнт для config flows і всіх entry. HA Store `alerts_energy_outages.api`: один UUIDv4, кеш/часи запитів області. Зберігай cooldown до мережевого I/O, coalescing та ліміт 15 хв включно з manual refresh/reload/restart. `credentials.py`: погоджений спільний ключ проєкту; ключ, UUID, headers і сирі HTTP errors не виводь у логи, сутності чи diagnostics. API snake_case нормалізується на межі клієнта; старі camelCase підтримуються під час переходу, нові поля мають пріоритет навіть для null/[]; registry identity не змінюється.
- `__init__.py`: first refresh, platform setup/unload, entry adapters у типізованому `entry.runtime_data`, shared area pool у DATA_AREAS; ref-counted acquire/release та cleanup на setup failure/unload.
- `coordinator.py`: один area poller (типово 15 хв) + half-hour clock; найкоротший scan_interval у хвилинах серед активних entry contexts з увімкненим polling. Options flow: 15..1440 цілих хв; update listener переплановує без reload. Не прив’язуй shared source до першого ConfigEntry; зберігай pref_disable_polling та cleanup listener на unload.
- `forecast.py`: UTC half-hour timeline із Kyiv wall codes, DST, поточний/наступний період, невідомий кінець на краю published horizon. Entry coordinator обчислює один прогноз для всіх прогнозних сенсорів на кожне оновлення джерела або годинника.
- `schedule.align_schedule_dates`: per-entry date view on every source/clock update; reuse a matching source day after Kyiv midnight without altering raw cache/dates or health timestamps. Preserve invalid/emergency statuses, move Possible/checked_at with their day, and never carry yesterday's today_announcements into the new day. Prefer the original target field on duplicate dates.
- `schedule.py`: normalize_day/DaySchedule, валідовані planned+Possible та union півгодин (не numeric max). Усі платформи використовують combined для планування; raw hours незмінний, окремі planned/possible_periods і outage_type. Зміни класифікації також є подіями; restore приймає старі list і нові двомасивні snapshots. Контракт і recorded fixtures: docs/POSSIBLE_OUTAGES.md, tests/test_possible.py.
- `sensor.py`, `binary_sensor.py`: незалежна availability днів, union планових/можливих інтервалів і явний outage_type; entity properties без I/O.
- `event.py`: schedule_changed з before/after/added/removed за датою; тихий startup/reload baseline, bounded snapshots у HA restore extra data, без I/O й додаткових запитів. `blueprints/automation/schedule_changes.yaml`: вибір каналу сповіщень, перевіряється справжньою HA automation у tests/test_schedule_events.py.
- `calendar.py`: read-only CalendarEntity, незалежні published дні, shared dated_outage_periods/utc_midnight з forecast.py; краї покриття не є підтвердженим початком/відновленням. Перевіряй range overlap, midnight/DST, HTTP/get_events і lifecycle; calendar triggers мають власний цикл HA, для критичних сповіщень використовуй timestamp/event сутності.
- `diagnostics.py`: allowlist health/public metadata; `strings.json`, `translations/en.json`, `translations/uk.json`: UI.
- `source.py`: timezone-aware per-day checked_at and advisory today_announcements. Emergency active/possible with scope, effective/expiry times are independent of scheduled/measured power; missing/malformed/stale is unknown, explicit [] is off. One shared area boundary timer handles validity without requests and is removed on final unload. Never interpret expires_at as restoration or local scope as proof for an address; only allowlisted metadata reaches entities/diagnostics.
- Репозиторій підтримує встановлення custom integration через HACS/UI. Приклади автоматизацій мають використовувати її фактичні entity IDs і машинні атрибути.
- `examples/outage-card.yaml`: standalone custom:button-card example; IDs are configured in variables, measured power is optional and separate from schedule status. No extra API calls/ticking counters. Validate example YAML with scripts/validate.py.
- Читай обидва README, `CONTRIBUTING.md` та `CHANGELOG.md` перед змінами встановлення/поведінки.

## Стиль і перевірки
- Python 3.12+: 4 пробіли, подвійні лапки, англійські docstrings, анотації, snake_case, async networking.
- Sensor descriptions: frozen/kw_only dataclass; сутності: CoordinatorEntity. Зберігай стиль відповідного файлу.
- Команди в Linux/WSL після встановлення `requirements-dev.txt`: `python scripts/validate.py`, `ruff check .`, `ruff format --check .`, `mypy`, `pytest -q --cov --cov-report=term-missing`.
- Форматування: `ruff format .`. Pre-commit необов’язковий: `pre-commit run --all-files` після встановлення.
- Повний runtime-набір: HA 2026.10.0 / Python 3.14 з requirements-dev.txt. CI smoke-матриця: HA 2024.6.0 / Python 3.12, HA 2026.10.0 та HA 2026.12.3 / Python 3.14. Оновлюй крайні версії матриці разом із заявленою підтримкою.
- CI: `.github/workflows/validate.yml`, Ruff, mypy, metadata, runtime tests, hassfest і HACS.
- Mypy не обходить HA source tree; HA APIs перевіряються runtime-тестами.

## Безпечні зміни та backward compatibility
- Спершу перевір реалізацію й відтвори проблему. Змінюй найвужчий шар; уникай unrelated refactoring.
- Зберігай domain, schema VERSION=1 (MINOR_VERSION=2), entity keys та існуючі атрибути. Зміни їх контракту потребують compatibility plan.
- Entry unique ID для Києва = operator_queue; для інших областей = area_operator_queue. Не додавай locality до ID: графік регіональний. Entity/device identity = збережений `entity_unique_id`, інакше entry.unique_id/entry_id. Reconfigure змінює queue/entry unique ID, але залишає registry identity; не створюй колізії при повторному використанні старої черги.
- Не підміняй відсутню чергу схожим номером. Отримуй точні варіанти з API й вимагай явного вибору користувача.
- `async_migrate_entry`: idempotent expand-only area=kyiv для старих записів; зберігай дані й registry identity. Старі версії підтримують лише київські записи.
- Дні незалежні. Невідомі/невалідні/недатовані/застарілі графіки не означають «без відключень» чи off.
- Request failure зберігає доступність раніше отриманих published графіків лише за коректної дати; `data_is_cached` відокремлює кеш від стану запиту, `last_update_success`/data_status не підміняй успіхом. Нова непридатна відповідь замінює кеш; відповідь і cooldown зберігаються через HA Store та підтримують offline startup лише з раніше отриманими даними. Retry: мінімум 15 хв, exponential backoff до 24 год, Retry-After може бути довшим; успіх повертає configured interval; зберігай disable-polling, clock/date expiry та final-unload cleanup. Без зайвих timestamp attrs на кожній сутності, щоб не збільшувати Recorder churn.
- Source timezone: Europe/Kyiv. Перевіряй midnight, DST, half-hour boundaries та unavailable/recovery. Clock updates мають працювати без зміни payload.
- Коди в planned/Possible: 0=немає відповідного інтервалу, 1=вся година, 2=перші 30 хв, 3=другі 30 хв; лише int, не bool/string. NoShutdowns потребує актуальної дати й нульового planned, окремий Possible усе одно враховуй. Відсутній/[] Possible = нулі, null/невалідний = invalid; int 9 у будь-якому масиві на актуальну дату = emergency. Інтервали [start,end), межі 0..48, кінець доби 24:00.
- Нові forecast keys additive: next_outage (лише майбутнє), expected_restoration/outage_duration (current-or-next). Unknown start/end/no window -> None, не нуль/північ. Відключення на початку today може починатися вчора: full duration невідома. Тривалість у хвилинах без state_class. Data status/last_successful_update залишаються доступними при API failure; це response time, не source publication.
- State має ліміт 255 символів; усі періоди зберігай в атрибутах. Локалізований текст не є machine contract.
- HA-managed session не закривай самостійно; blocking I/O не додавай. Зберігай first refresh до platform setup, успішний unload і timer cleanup.
- Для сповіщень про завтра перевіряй availability і schedule_status=published, використовуй date та повні periods. Відрізняй зміну графіка від updated/API recovery; захист від повторів має враховувати перезапуск HA.
- Не змінюй робочий HA під час тестів.
- Після змін запускай релевантні gates. Окремо повідомляй static, runtime, hosted CI, live API та frontend результати; пропущені перевірки не називай успішними.
- Push/tag/release лише з дозволу власника й після релевантних gates; двомовні release notes.
