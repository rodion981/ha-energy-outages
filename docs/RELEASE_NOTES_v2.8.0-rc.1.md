# v2.8.0-rc.1

## Українською

Кандидат на реліз з покращеним відновленням після збоїв сховища Home Assistant. Якщо API вже повернув новий графік, сутності показують його навіть при невдалому записі на диск. У діагностиці видно помилку сховища, а повторне оновлення в межах паузи пробує зберегти відповідь без нового GET.

- При тимчасовій помилці читання сховища Home Assistant повторює запуск наявного запису. Форми додавання й переналаштування дозволяють повторити спробу.
- Якщо причина послідовних збоїв змінюється, статус і завантажувана діагностика відображають актуальну причину.
- Під час перезавантаження або вивантаження запису інші черги області продовжують спільне опитування. При вивантаженні останньої черги поточний запит може завершитися та зберегти результат перед створенням нового poller.
- Прогноз і класифікація відключення як планового чи можливого використовують один час відліку.
- Кожен новий GET потребує підтвердженого запису про спробу. Мінімальний інтервал для запитів графіка становить 15 хвилин на область. Довший `Retry-After` враховується після перезапуску, якщо його вдалося зберегти.

Потрібен Home Assistant **2024.6.0 або новіший**. Після публікації, щоб спробувати RC, увімкніть попередні релізи для цього репозиторію в HACS, виберіть `v2.8.0-rc.1` і перезапустіть HA. Оновлення з `v2.7.2` використовує наявні записи, ідентифікатори сутностей, інтервали опитування та сховище. Ручна міграція при цьому оновленні не потрібна.

## English

This release candidate improves recovery from Home Assistant storage failures. Entities use a newly fetched schedule even if writing it to disk fails. Diagnostics report the storage error, and a refresh within the cooldown retries the write without another GET.

- Home Assistant retries existing entries after a temporary storage read failure. The setup and reconfiguration forms let you retry.
- When consecutive refreshes fail for different reasons, the data status and downloaded diagnostics reflect the latest cause.
- Reloading or unloading one entry keeps shared polling active for other queues in the same area. When unloading the final entry, an in-flight request can finish and save its outcome before a new poller starts.
- Forecasts use the same reference time to classify scheduled and possible outages.
- Every new GET requires a confirmed request reservation. The schedule request minimum stays at 15 minutes per area. A longer `Retry-After` survives restart when its outcome was saved.

Requires Home Assistant **2024.6.0 or newer**. After publication, enable pre-releases for this repository in HACS, select `v2.8.0-rc.1` and restart HA. Updates from `v2.7.2` use the existing config entries, entity IDs, polling intervals and storage format. No manual migration is needed for this update.
