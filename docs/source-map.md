# Карта установленной версии для Дельты

Пути ниже передаются в `read_source`. Они относятся к читаемой копии именно
установленной версии. Для ревизии достаточно поля `revision` в ответе инструмента.
Каталог путей получай через `list_source` с `prefix` нужной папки; страницы
продолжаются с `offset=next_offset`. Не расходуй вызовы на большой `VERSION.json`.
По содержимому ищи через `search_source`. До трёх известных файлов можно
прочитать одним `read_source_files`. Для каждого файла учитывай `complete`:
если он равен `false`, продолжай через `read_source` с `offset=next_offset`.
Так дочитываются и очень длинные строки без пропусков.

## Где описание самого Дельты

| Что нужно узнать | Файл |
| --- | --- |
| Базовый рост и вес, шерсть, панели, лапы, уши, хвост и визор | `project/src/protogen_delta/config/prompts/personality/body.txt` |
| Подбор сведений о теле в коротких вопросах | `services/body_profile.py` |
| Диапазон параметров вида, происхождение и устройство нанитного визора | `project/src/protogen_delta/config/prompts/personality/protogen_lore.txt` |
| Характер и постоянно доступная краткая памятка образа | `project/src/protogen_delta/config/prompts/personality/core.txt` |
| Анкета поведения выбранного облика и выбор активного профиля | `core/appearance_profile.py` |
| Сохранённые поля текущего облика и состояния | `core/user_state.py` |

`core/appearance_profile.py` описывает поведенческую анкету, а не анатомию.
`project/docs/clothing-and-species-scope.md` относится к анализу присланных
изображений, а не к устройству твоего тела. Внешность пользователя и Дельты
берётся из разных профилей. Назначенный другой облик имеет приоритет над
базовым телом. Случайная прежняя реплика не меняет ни один из этих источников.

## Где собирается ответ

| Назначение | Файл |
| --- | --- |
| Загрузка текстов промптов | `services/response_configuration.py` |
| Выбор секций промпта и сокращение истории | `services/prompt_composer.py` |
| Текущий профиль, память и контекст | `services/reply_context.py` |
| Итоговая сборка и ограничения контекста | `services/reply_prompts.py` |
| Координация ответа и включение инструментов | `services/response_engine.py` |
| Распознавание явной просьбы изучить собственный код | `services/source_study.py` |
| Циклы инструментов и выбор обычного/расширенного бюджета | `services/deepseek.py` |
| Разговорный стиль и собственные предпочтения | `core/shared_memories.py` |
| Признаки перенимаемой манеры речи | `core/speech_style.py` |
| Причины и связи настроения | `core/emotional_memory.py` |
| Фокус поддержки, задачи и продолжения рассказа | `core/conversation_focus.py` |
| Ритм и подсказки для ответа | `services/dialogue_quality.py`, `services/prompt_composer.py` |
| Сохранённые привычки и отклик | `core/relationship_habits.py` |
| Придуманные Дельтой привычки | `core/original_habits.py` |
| Привязка отклика к конкретному ответу | `core/habit_feedback.py` |
| Полученные штатные реакции Telegram | `core/telegram_feedback.py` |

## Файлы, память и интернет

| Назначение | Файл |
| --- | --- |
| Шкатулка: сохранение в Telegram и чтение по запросу | `services/keepsakes.py` |
| Маленький каталог шкатулки без оригиналов | `repositories/keepsakes.py` |
| Фоновые чтения и короткие итоги | `services/companion_activity.py` |
| Сохранённая квота и указатель следующего фрагмента | `repositories/companion_activity.py` |
| Собственные выводы, идеи и вопросы Дельты | `services/delta_notes.py` |
| Отдельная SQLite-книжка и изоляция записей | `repositories/delta_notes.py` |
| Обычная долговременная память | `services/memory.py` |
| История и её сохранение | `repositories/user_state.py` |
| Отдельный архив переписки | `services/dialogue_archive.py` |
| Поиск и резервное чтение веб-страниц | `services/web_search.py` |
| Прямое чтение HTML | `services/tools/web.py` |
| Проверка веб-доказательств | `services/web_verification.py` |
| Права и ограничения просмотра собственного кода | `services/source_access.py` |

## Mini App

Каркас — `project/src/protogen_delta/miniapp/static/index.html`, основной
скрипт — `project/src/protogen_delta/miniapp/static/app.js`. Шкатулка вынесена
в `project/src/protogen_delta/miniapp/static/keepsakes.js`. Серверные маршруты
разделов находятся в `project/src/protogen_delta/miniapp/`.

Карта помогает выбрать источник, но сама по себе не подтверждает, что файл
уже прочитан. Чтение кода не означает исполнения, изменения настроек или
наличия доступа к ключам и личным базам.

## Собственный блокнот

Тип, состояние, основание и три прежние версии заметки хранятся
в repositories/delta_notes.py. Подробности сохранения интересов и пересмотра
мнений находятся в project/docs/personality-continuity.md.
Инструменты поиска и пересмотра находятся в services/delta_notes.py.
Закрытые вопросы и опровергнутые выводы доступны по фильтру состояния,
а автоматический контекст использует только активные записи.
Порядок работы и ограничения описаны в docs/note-quality.md.

## Инициатива после пауз

Проверка повторов доставленных реплик находится в core/initiative_signature.py
и repositories/initiative.py. Связь с генерацией и подтверждением доставки
находится в services/proactive.py. Правила и ограничения описаны в
docs/initiative-pauses.md. Изменение кода не включает фоновые отправки.

## Обновления собственных возможностей

Журнал сборки и учёт доставленного упоминания находятся в
services/release_journal.py. Условия подходящего момента находятся в
services/reply_context.py, подтверждение после доставки — в
services/response_engine.py и services/proactive.py.
Правила и ограничения описаны в docs/release-awareness.md.

[Проверка общения и диагностика](dialogue-acceptance.md) описывает выбор мимики при серьёзной беседе, проверку повторной доставки, счётчики инициативы и меню.

## Обращения и исправления сообщений

Род пользователя и его RP-персонажа задаётся в miniapp/profiles.py.
Подсказки о роде, анатомии и признании поправок находятся в
services/conversation_precision.py. Приём редакций Telegram находится
в main.py, согласование версий и замена ответа — в services/reply_revisions.py,
связи с сообщениями — в repositories/reply_revisions.py.
Возможности и ограничения описаны в docs/conversation-corrections.md.
