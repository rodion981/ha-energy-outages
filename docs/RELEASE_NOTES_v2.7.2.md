# v2.7.2: Setup diagnostics / Діагностика налаштування

Release date / Дата релізу: 2026-12-19.

## Українською

- Форма додавання й переналаштування тепер показує технічну причину збою: HTTP-код, timeout, помилку з'єднання, некоректний JSON/формат або помилку сховища. Попередження з причиною та кроком також доступне в **Налаштування → Система → Журнали** без увімкнення debug.
- Якщо запит відкладено, видно попередню причину й залишок очікування в секундах, наприклад `Request deferred; last failure: HTTP 429; retry_after=900 s`. HTTP-код зберігається після перезапуску. Секрети, UUID, заголовки та тіла відповідей не виводяться.
- Виділена керована HA сесія API запобігає прихованому негайному повтору GET при обриві з'єднання. Спільна HTTP-сесія Home Assistant не змінюється.
- Кеш областей, територіальних довідників і операторів разом із термінами дозволених повторів зберігається між перезапусками, зменшуючи повторні запити налаштування.

Оновіть через HACS і перезапустіть Home Assistant, потім повторіть додавання інтеграції. Якщо помилка залишиться, надішліть її текст і час. Оновлення додає діагностику та захист від зайвих запитів; воно не гарантує усунення серверної відмови 403/429.

Ліміти графіків залишаються окремими для кожної області, мінімум 15 хв. UUID, наявні записи, entity IDs, графіки й налаштовані інтервали збережено. Джерело даних: [Alerts Energy](https://alerts.energy/).

## English

- Setup and reconfiguration forms now show the safe technical cause: HTTP status, timeout, connection error, invalid JSON/response or storage error. A warning with the reason and setup step is also recorded in **Settings → System → Logs**, without enabling debug logging.
- Deferred requests show the original failure and remaining wait in seconds; HTTP metadata survives restart. Keys, installation UUIDs, headers, raw exceptions and response bodies are excluded.
- A dedicated HA-managed API session prevents hidden immediate GET retries after a disconnected transport without modifying Home Assistant's shared session.
- Persist region, territory and supplier directory caches and request deadlines across restarts to avoid repeated setup requests.

Update through HACS, restart Home Assistant and retry setup. This release improves diagnostics and request discipline; it does not guarantee resolution of a server-side 403/429. Existing identities, entries, cached schedules, configured polling and per-region minimum 15-minute limits remain intact. Data provided by [Alerts Energy](https://alerts.energy/).

## Validation / Перевірки

Local HA 2026.10/Python 3.14 validation: 379 tests and 99% integration coverage, with a further focused pass after the final cache-projection adjustment. Tests cover real config flows, sanitized error feedback, persisted failures and directories, shared quotas, reload/unload and a loopback transport disconnect with a fake key. Metadata, Ruff, formatting, mypy, hosted CI, hassfest and HACS are separate gates. No live provider request is needed for these tests. Installation on an existing HA and frontend acceptance remain separate from publication.
