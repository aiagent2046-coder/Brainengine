# Кристина на BrainEngine: план миграции

Статус: **предложено**, ждёт утверждения фаундера. Дата: 2026-12-09.
Решение: [ADR-0002](decisions/0002-kristina-runs-on-brainengine.md). Общий план: [ROADMAP](ROADMAP.md), этап 3.

## Цель
Кристина работает на мозге BrainEngine последнего выпуска, и все его отделы влияют на
поведение. Параллельный мозг в `kristina-revolutionary` удалён полностью. Состояние
живых пользователей (эмоции, характер, история) сохраняется.

## Исходная точка (по коду, 2026-12-09)

**Бот работает на собственной копии мозга.** В `RUNTIME_ARCHITECTURE.md` бота
каноническим путём записан именно он:
`Telegram → bot.py → AgentRouter → KristinaPersonaAgent → BrainBridge → cognitive_appraisal → EmotionalCore`,
а проактивность — `EmotionalCore.evolve() → DesireEngine → DecisionEngine`.

Модули старого мозга, достижимые из `bot.py`:

| Модуль | Строк | Аналог в движке |
|---|---|---|
| `emotional_core.py` | 441 | `emotions.py` |
| `organism_modes.py` | 597 | `modes.py` |
| `cognitive_appraisal.py` | 178 | `appraisal.py` |
| `mood_engine.py` | 84 | `pacing.py` (задержка и длина) плюс метка настроения для промпта (нет в движке) |
| `dialogue_state.py` | 426 | `dialogue.py` (гейты); claims доставки в Telegram остаются в боте |
| `autonomy_decision.py` | 291 | `autonomy.py` |
| `shadow_telemetry.py` | 438 | `shadow.py` |
| `brain_integration.py` (`BrainBridge`) | 171 | `BrainEngine.ingest_message` |
| `brain_unified.py`, `brain_core.py`, `brain_llm_integration.py`, `brain_agents_freelance_integrated.py` | 1 301 | нет; обёртки и прототипы |
| `live_synaptic_bridge.py`, синаптическая часть `self_learning.py` | ~400 | `ingest_message`, `heartbeat_tick`, петля обучения 1.8.0 |
| `night_mode.py` | 56 | правило ночи есть, текст-модификатор промпта — нет |

Уже мёртвые, удаляются без миграции: `internal_dialogue.py`, `semantic_memory.py`
(Chroma, нет в зависимостях), `kristina_spontaneous.py`.

**Остаются в боте (это продукт, а не мозг):** персона и `kristina_identity.py`,
`persistent_memory.py` (сообщения, люди, аккаунты), `telegram_runtime.py`,
`creative_life.py` (дневник, публикации), `intention_cycle.py` (исследования и
эксперименты), документы, TrendScout.

**Тесты:** 31 из 60 тестовых файлов бота касаются старого мозга. Их нужно перенести
на адаптер или удалить вместе с модулем, но не отключать.

**Состояние.** Оба мозга пишут в один файл `kristina_state.db`, и у них есть таблицы с
одинаковыми именами. Схемы `organism_mode_events` и `shadow_decision_telemetry`
совпадают; у `emotional_message_events` и `experiment_effects` в движке больше
колонок. Это проверяется на копии прод-БД до любой миграции.

Пары таблиц для переноса: `emotional_state` → `brain_emotional_state`,
`kristina_modes` → `brain_organism_modes`, `dialogue_states` → `brain_dialogue_states`,
`agent_intentions` → `brain_durable_intentions` (если движок берёт намерения себе),
`nightly_rem_runs` → не нужна, автосон движка ведёт `brain_learning_states`.

**В самом движке отделы подключены не все** (см. разбор 2026-12-09). Решение принимают
эмоции и правила. Моды работают только в тени, нейроны и шина в решения не входят,
гомеостаз частично хранится в памяти процесса. Поэтому «все отделы» — это работа
и в движке (фаза 1), а не только в боте.

## Фазы

### Фаза 0. Основание движка
- [x] Мерж PR20, релиз brain-core **1.8.0** (флаг обучения выключен). Выпущен 2026-12-09: тег `v1.8.0` (#20–#24), на прод не выкатывался.
- [x] Отдельный небольшой PR в бот: удалить три мёртвых модуля — [kristina-revolutionary#120](https://github.com/donjonson-hash/kristina-revolutionary/pull/120).

### Фаза 1. Проводка отделов в движке (brain-core 1.9.0) — [kristina-brain-core#21](https://github.com/donjonson-hash/kristina-brain-core/pull/21), поверх #20
Каждая связь за своим флагом профиля, с тестом «отдел → решение» и с теневой метрикой:
- [ ] **Характер:** включение `enable_slow_modes_in_decisions` после анализа уже
      накопленной теневой телеметрии.
- [x] **Нервная сеть:** `gate_urgent_escalation` держит проактивность 6 ч;
      `gate_creative_imagination` поднимает желание `share`; `gate_proactive_outreach`
      учится в петле 1.8.0. Флаг `neural_gates_in_decisions`.
- [x] ~~**Шина отделов** в ingest/heartbeat~~ — **не подключаем** (решение по пробе на
      движке). Кризисная ветка шины дублирует «боль», которую ingest уже вносит через
      гомеостаз. Привычки, правила и PFC шины служат B2B-действиям, а не диалогу.
      Для Кристины шина остаётся инструментом MCP/песочницы.
- [x] **Гомеостаз → воля:** оцепенение, «биоробот» и ГАМК ≥ 0.55 держат проактивность.
      Флаг `homeostasis_in_decisions`. Режим мышления уже управлял вызовом LLM в
      appraisal (`prepare_ingest_gate`), это было и раньше.
- [ ] In-process LRU гомеостаза в `live_observatory` сделать кэшем состояния из БД.
      На решения не влияет (только Neuro Studio), отдельный PR.
- [x] Контракт для продукта: движок отдаёт метку настроения (`calm`/`curious`/`tired`)
      и флаг ночи. Тексты голоса Кристины («ты устала…», ночные модификаторы) — это
      персона, они переезжают в слой персоны бота, а `mood_engine`/`night_mode`
      как логика удаляются.

### Фаза 2. Адаптер в боте — [kristina-revolutionary#121](https://github.com/donjonson-hash/kristina-revolutionary/pull/121) (draft), движок: [#22](https://github.com/donjonson-hash/kristina-brain-core/pull/22), [#23](https://github.com/donjonson-hash/kristina-brain-core/pull/23)
- [x] **Решение фаундера 2026-12-09: одна душа + отношения.** Эмоции и 12 мод общие
      (`kristina:core`, `affect_scope` в движке, #23), расписание, диалог, синапсы,
      гомеостаз и обучение — по `person:<id>`. Так сейчас устроен и старый мозг.
- [x] Найден и исправлен баг движка: ночной спад энергии и одиночество применялись
      за вызов, а не за время (#22). При heartbeat раз в минуту душа «выгорала».
- [x] `brain_adapter.py` — единственная точка входа бота в мозг. В нём два метода:
      `process_message` поверх `ingest_message` (заменяет `BrainBridge.process_signal`)
      и `heartbeat` поверх `heartbeat_tick` (заменяет `EmotionalCore.evolve →
      DesireEngine → DecisionEngine` в `bot.py`).
- [x] Флаг `KRISTINA_BRAIN_BACKEND` = `legacy` (по умолчанию) / `shadow` / `engine`;
      отдельная БД движка в бэкапе перед деплоем.
- [x] Движок подключается как библиотека в процессе, по тегу, как сейчас. Работа
      через API `brain.drydock.co` — позже, отдельным решением.
- [x] Сон и обучение синапсов идут по каждому `person:<id>` (автосон в heartbeat),
      сон души — раз в ночь вместе со старым REM (закрывает баг scope-ов).
- [x] Контрактные тесты адаптера (16) и встройки (7).
- [x] Перед мержем #121: релиз brain-core с #20–#23 и замена фиксации версии на тег (`v1.8.0`, CI зелёный).
- [x] Мерж #121 = деплой brain-core 1.8.0 + адаптера (с `legacy` по умолчанию). Задеплоено 2026-12-09 (бот `d862ad6`, `/healthz` 1.8.0, шлюз и `/v1/learning` на месте).

### Фаза 3. Перенос состояния — выполнено 2026-12-09 ([kristina-revolutionary#122](https://github.com/donjonson-hash/kristina-revolutionary/pull/122))
- [x] Скрипт `scripts/migrate_legacy_brain_state.py`: с `--dry-run` и `--verify-only`, отказ
      без `--force` поверх живой души. Память на проде — **PostgreSQL** (`KRISTINA_DATABASE_URL`),
      `kristina_memory.db` на сервере устарел (30 ноября); скрипт читает PG только `SELECT`.
- [x] Репетиция на копии `kristina_state.db` (SQLite backup API): душа (7 эмоций, 12 мод),
      2 человека, 0 пропущенных сессий, `--verify-only` → OK.
- [x] Бэкап `backups/pre-deploy-r6cyumxu`, затем перенос в `/opt/kristina-revolutionary/kristina_engine.db`
      (права 600), сверка OK. Синапсы не переносились (заводские веса), старые таблицы не тронуты.
- [x] На время тени движок пишет в **отдельную** БД (`kristina_engine.db`).

### Фаза 4. Тень на проде (5–7 дней) — включена 2026-12-09 03:51 UTC (`KRISTINA_BRAIN_BACKEND=shadow` в `.env`)
- [x] Точность тени: каждая реальная отправка фиксируется в движке (`record_external_proactive`,
      brain-core v1.8.1; бот [#123](https://github.com/donjonson-hash/kristina-revolutionary/pull/123)).
- [x] Отчёт: `sudo -u kristina venv/bin/python scripts/brain_shadow_report.py [--since-hours N] [--json]`.
- [ ] Движок получает те же сообщения и heartbeat, что и старый мозг. Решения
      движка пишутся в телеметрию и не исполняются.
- [ ] Сравнение: совпадение решений «писать/молчать», траектории эмоций по
      пользователям, частота проактивности, ошибки и задержки.
- [ ] Критерий перехода: нет ошибок адаптера; расхождения решений объяснимы
      (новые отделы) и не дают роста проактивности выше суточных лимитов.

### Фаза 5. Переключение
- [ ] Флаг `KRISTINA_BRAIN_BACKEND=engine`. Старый мозг остаётся запасным на 1–2 недели.
- [ ] Откат — переключить флаг обратно. Оговорка: состояние, накопленное движком
      после переключения, в старый мозг не возвращается.
- [ ] Проверки после деплоя: `/healthz` с версией, живой диалог в боте, проактивность,
      ночной сон и `learning_status` по нескольким пользователям.

### Фаза 6. Удаление старого мозга
- [ ] Удалить модули из таблицы выше и их тесты; перенесённые тесты остаются.
- [ ] Переписать `RUNTIME_ARCHITECTURE.md`: канонический путь — `brain_adapter` → BrainEngine.
- [ ] Удалить старые таблицы только после отдельного согласия и бэкапа.

## Порядок и оценка
Фазы 0 → 1 → 2 → 3 → 4 → 5 → 6. Фазы 1 и 2 частично параллельны: адаптер можно делать
на 1.8.0, а новые отделы включаются флагами по мере готовности.
Грубая оценка работы (без календаря тени): фаза 1 — 4–6 дней, фаза 2 — 2–3 дня,
фаза 3 — 1–2 дня, фаза 6 — 1–2 дня.

## Не делаем
- Переключение одним махом без тени и без переноса состояния.
- Удаление старых таблиц вместе с кодом.
- Перенос в движок продуктовых частей Кристины (память сообщений, Telegram,
  творческий дневник, исследования).
