# bookmarks.py

Локальная утилита Python 3, без внешних зависимостей, сети и отправок.
По умолчанию state-dir=$ASSISTANT_DATA_DIR/plugin-data/digest-bookmarks (или data/plugin-data/digest-bookmarks).
Все команды печатают JSON; ошибки возвращают ненулевой exit code.

- `python3 bookmarks.py [--state-dir DIR] show` — всё состояние.
- `python3 bookmarks.py [--state-dir DIR] begin --bootstrap ISO_WITH_ZONE tg:ID ...` — закладки нужных источников, pending и фиксированный cutoff. Регистрирует новые источники с bootstrap, не продвигает их.
- `python3 bookmarks.py [--state-dir DIR] stage BATCH_JSON` — проверяет архивы, сохранённый отчёт, полноту и старые закладки; сохраняет pending, НЕ продвигает sources.
- `python3 bookmarks.py [--state-dir DIR] commit RUN_ID --delivery-evidence TEXT` — только после фактической проверки доставки по Trace; применяет pending и архивирует транзакцию. Наличие параметра не является автоматической проверкой доставки: это обязанность агента.

Формат batch.json:
{
  "run_id": "ai-20261021-210000",
  "cutoff": "2000-01-02T18:00:00+00:00",
  "report": "/absolute/path/report.md",
  "sources": {
    "tg:-100123": {
      "expected": {"timestamp":"2000-01-01T00:00:00+03:00","message_id":null,"bootstrap":true},
      "complete": true,
      "timestamp": "2000-01-02T17:59:30+00:00",
      "message_id": 1234,
      "archive": "/absolute/path/messages.json"
    }
  }
}

expected копируется целиком из sources/show. complete=false пропускается. message_id=null означает пустой интервал и не продвигается. Скрипт проверяет механические условия, но не может доказать семантический анализ, полноту пагинации или реальность указанного подтверждения доставки. Эти проверки указаны в SKILL.md.

Тест: `python3 test_bookmarks.py`; работает только во временном каталоге.
