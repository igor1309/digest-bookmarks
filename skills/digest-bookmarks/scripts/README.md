# bookmarks.py

Локальная утилита Python 3, без внешних зависимостей, сети и отправок.
По умолчанию state-dir=$ASSISTANT_DATA_DIR/plugin-data/digest-bookmarks (или data/plugin-data/digest-bookmarks), права 0700.
Все команды печатают JSON; любая ошибка — `{"error": "..."}` и ненулевой exit code.

Состояние хранится по дайджестам: имя, один чат доставки (привязывается первым begin), закладки источников и pending-отчёты.

- `python3 bookmarks.py [--state-dir DIR] show [--digest NAME]` — всё состояние или один дайджест.
- `python3 bookmarks.py [--state-dir DIR] begin --digest NAME --chat CHAT --run-id RUN_ID --bootstrap ISO_WITH_ZONE tg:ID ...` — закладки нужных источников, все pending этого дайджеста (в том числе без продвигаемых источников), фиксированный cutoff и приватный `run_dir` (runs/NAME/RUN_ID). Чужой чат для уже привязанного дайджеста — ошибка. Новые источники регистрируются с bootstrap и не продвигаются.
- `python3 bookmarks.py [--state-dir DIR] stage --digest NAME BATCH_JSON` — проверяет дайджест и чат, архивы и отчёт внутри run_dir, полноту и старые закладки; сохраняет pending, НЕ продвигает sources.
- `python3 bookmarks.py [--state-dir DIR] commit --digest NAME RUN_ID --delivered-chat CHAT --delivered-report PATH --delivery-evidence TEXT` — только после проверки по Trace, что именно этот отчёт доставлен именно в этот чат; чат и путь должны совпасть с pending. Применяет pending и сохраняет транзакцию в committed/NAME/.

Формат batch.json:
{
  "run_id": "ai-20261021-210000",
  "digest": "ai",
  "chat": "tg:-100999",
  "cutoff": "2000-01-02T18:00:00+00:00",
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

expected копируется целиком из begin/show. complete=false пропускается. message_id=null означает пустой интервал и не продвигается. Скрипт проверяет механические условия, но не может доказать семантический анализ, полноту пагинации или реальность указанного подтверждения доставки. Эти проверки указаны в SKILL.md.

Состояние 1.0.x (version 1) читается как дайджест `default`; чат привязывается при следующем begin.

Тест: `python3 test_bookmarks.py`; работает только во временном каталоге.
