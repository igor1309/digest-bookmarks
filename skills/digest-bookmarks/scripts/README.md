# bookmarks.py

Локальная утилита Python 3, без внешних зависимостей и собственного сетевого кода. Отправляет только через `iva post` самой Ивы.
По умолчанию state-dir=$ASSISTANT_DATA_DIR/plugin-data/digest-bookmarks (или data/plugin-data/digest-bookmarks); путь приводится к абсолютному. Создаваемые папки — 0700, файлы — 0600; права уже существующих папок не меняются.
Все команды печатают JSON; любая ошибка — `{"error": "..."}` и ненулевой exit code.

Назначение каждого дайджеста задаёт только владелец в `digests.json` в state-dir; скрипт этот файл не пишет. `chat` — id чата Telegram в том виде, в каком он записан в TELEGRAM_ALLOWED_USER_IDS или TELEGRAM_DIGEST_CHAT_ID (иначе `iva post` откажет); `thread` — необязательный id темы форума:

    {"digests": {"ai": {"chat": "-1001234567", "thread": 42}}}

Дайджест или чат, которых там нет, — ошибка во всех командах.

- `show [--digest NAME]` — один дайджест или все настроенные.
- `begin --digest NAME --chat CHAT --run-id RUN_ID --bootstrap ISO_WITH_ZONE SOURCE ...` — закладки источников, все pending этого дайджеста (в том числе без продвигаемых источников), фиксированный cutoff и абсолютный приватный `run_dir` (runs/NAME/RUN_ID). RUN_ID одноразовый. Новые источники регистрируются с bootstrap и не продвигаются.
- `stage --digest NAME BATCH_JSON` — проверяет, что run начат через begin и cutoff совпадает с выданным, дайджест и чат, отчёт (не длиннее 32768 символов) и архивы внутри run_dir, полноту и старые закладки; делает файлы durable (fsync) и только потом сохраняет pending. Закладки не продвигает.
- `deliver --digest NAME RUN_ID` — проверяет, что назначение pending совпадает с текущим из digests.json, записывает попытку, запускает `iva post --md-file REPORT --chat CHAT [--thread-id THREAD]` и только при exit 0 продвигает закладки; запись с выводом `iva post` — в committed/NAME/RUN_ID.json. При ошибке отчёт остаётся pending, попытка с кодом и выводом сохраняется.
- `drop --digest NAME RUN_ID --reason TEXT` — снимает pending без продвижения закладок (интервал будет прочитан заново); запись в committed/NAME/RUN_ID.dropped.json.

Формат batch.json:
{
  "run_id": "ai-20261021-210000",
  "digest": "ai",
  "chat": "-1001234567",
  "cutoff": "<cutoff из begin>",
  "report": "<run_dir>/report.md",
  "sources": {
    "tg:-100123": {
      "expected": {"timestamp":"2000-01-01T00:00:00+03:00","message_id":null,"bootstrap":true},
      "complete": true,
      "timestamp": "2000-01-02T17:59:30+00:00",
      "message_id": 1234,
      "archive": "<run_dir>/messages.json"
    }
  }
}

expected копируется целиком из begin/show. complete=false пропускается. message_id=null означает пустой интервал и не продвигается. Скрипт проверяет механические условия, но не может доказать семантический анализ или полноту пагинации.

Состояние 1.0.x (version 1) читается как дайджест `default`; владелец добавляет его в digests.json; старые pending не доставляются, их снимает drop.

`DIGEST_BOOKMARKS_IVA` — путь к `iva` (по умолчанию `iva` из PATH); тест подставляет сюда заглушку.

Тест: `python3 test_bookmarks.py`; работает только во временном каталоге и ничего не отправляет.
