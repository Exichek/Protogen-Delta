# Протоген Дельта

[![Проверки develop](https://github.com/Exichek/Protogen-Delta/actions/workflows/tests.yml/badge.svg?branch=develop)](https://github.com/Exichek/Protogen-Delta/actions/workflows/tests.yml?query=branch%3Adevelop)
[![Лицензия MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Дельта — Telegram-бот с памятью, настраиваемым характером и ролевыми сценами.
Он разбирает документы и голосовые сообщения, ищет информацию, скачивает видео
и напоминает о делах. В Mini App можно настроить персонажа и пользоваться
переводчиком, конвертером, картой погоды и рыночными графиками.

**[Открыть Дельту в Telegram](https://t.me/Protogen_Delta_bot)** · [Запуск](#setup) · [Mini App и Docker](#docker) · [Проверки](#testing)

## С чего начать

Отправьте `/start`, выберите режим общения и откройте `/menu`. Список доступных
в вашем режиме команд можно посмотреть через `/funcs` или `/help`.

| Задача | Что отправить |
| --- | --- |
| Задать вопрос по файлу | PDF, DOCX, XLSX, ZIP или изображение с вопросом в подписи |
| Найти информацию | Вопрос, ссылку на страницу или публичный репозиторий GitHub |
| Создать напоминание в личке | `/remind через 1 час проверить проект` |
| Посмотреть и отменить напоминание | `/reminders`, затем, например, `/reminders cancel 12` |
| Посчитать выражение | `/calc (25+17)*3` |
| Скачать видео | `/download <ссылка>` |
| Узнать ID | `/id` или команда в ответ на сообщение |
| Проверить память и избранное | `/memory` и `/favorites` |
| Завершить сцену с сохранением профиля | `/rp off` |
| Изменить возрастной режим | `/adult` |
| Найти арт или его источник | `/e6 dragon order:favcount` или `/source` в ответ на фото при подключённом SauceNAO |

### Видео и Mini App

**Скачивание по ссылке** работает в чате и Mini App. Поддерживаются публичные
ролики YouTube, Instagram, TikTok, Vimeo, VK и X/Twitter, а также GIF из X.
Лимит одного ролика — **20 минут и 300 МиБ**. Крупные файлы бот сжимает перед
отправкой. Доступность ролика зависит от сайта. [Подробнее о загрузчике](docs/video-downloader.md)

**Конвертер** принимает загруженный файл до **10 минут и 100 МиБ**.
В нём можно поменять формат или извлечь звуковую дорожку. [Форматы и ограничения](docs/miniapp-media-converter.md)

| Раздел Mini App | Возможности |
| --- | --- |
| [Профиль](docs/appearance-profiles.md) | Облик, описание персонажа и настройки RP |
| [Переводчик](docs/miniapp-translator.md) | Текст, изображения и документы, экспорт в TXT и DOCX |
| [Погода](docs/weather-map.md) | Прогноз, карта осадков и время по Москве. Для наблюдений за молниями нужен доступ к Foreca |
| [Рынки](docs/markets.md) | Графики, новости, валютный калькулятор и анализ инструментов |
| [Память](docs/keepsakes-and-activity.md) | Шкалы настроения, события, общие моменты, журнал чтения и записная книжка Дельты |
| [Шкатулка](docs/keepsakes-and-activity.md) | Файлы в Telegram, поиск, заметки и повторная отправка владельцу |

### Обновления 25–26 декабря 2026 года

- [Отношения и привычки](docs/living-dialogue.md#отношения-и-привычки) меняются по ходу личного общения. Дельта может сам придумать до шести привычек в дополнение к семи базовым. По отклику собеседника он может менять привычки или отказываться от них. В Mini App откройте «Память» → «Как мы общаемся».
- [Смысловая память и общие шутки](docs/living-dialogue.md) помогают узнать перефразированную тему и подхватить привычный оборот. Фраза «Не копируй мою речь» отключает подсказки со словечками.
- [Фиолетовая голова протогена](docs/animated-face.md) показывает настроение в шапке Mini App. В чате доступны GIF с эмоциями и прежние контекстные стикеры.
- [Контекст собеседника](docs/companion-context-and-sources.md) учитывает привычные смайлики и манеру речи. Уточнены лор визора, собственный образ и узнавание своей GIF-мимики.
- [Шкатулка](docs/keepsakes-and-activity.md) хранит оригиналы в Telegram, а небольшой каталог — в базе. До 200 записей и 20 МиБ на загрузку; файлы доступны при выключенном компьютере.
- [Карта исходников](docs/source-map.md), каталог и пакетное чтение помогают Дельте изучать установленную версию. По явной просьбе настроенного владельца доступны **8 циклов и 18 вызовов** на ответ; обычное общение сохраняет **3 цикла и 6 вызовов**.
- [Фоновые занятия](docs/keepsakes-and-activity.md) читают доступные материалы не чаще раза в неделю, сохраняют короткие итоги и немного влияют на настроение. Настройка и журнал находятся в «Памяти»; сообщения в чат этот обработчик не отправляет.
- [Записная книжка Дельты](docs/keepsakes-and-activity.md) хранит его собственные выводы, идеи и открытые вопросы в отдельной базе. Он может создавать и уточнять записи во время разговора и по желанию сохранять результат еженедельного чтения. Владелец может скрыть, вернуть или удалить заметку в Mini App.
- [Живой разговор](docs/living-dialogue.md) учитывает бытовые жесты, темп беседы, недавние события и незаконченные творческие планы.

Подготовленные заметки текущей сборки находятся в [журнале](src/protogen_delta/config/data/release_journal.json), предыдущие — в [истории](src/protogen_delta/config/data/release_history.json).

## Память и данные

Для ответа бот передаёт внешнему API модели текст запроса, выбранный контекст
и необходимые вложения. Поиск и обработка медиа могут задействовать другие
сервисы. Полный текстовый архив личной переписки по умолчанию выключен.
Список обрабатываемых данных доступен по команде `/privacy`.

Команда `/reset` после подтверждения очищает историю, разговорную память,
настройки и личные напоминания. Счётчики расходов API и признак возрастного
ограничения сохраняются. Прежние данные могут оставаться в резервных копиях,
Telegram и у внешних сервисов. [Как работает сброс](docs/age-reset-and-data-notice.md)

<a id="setup"></a>
## Локальный запуск

Для ветки `develop` нужны Python 3.14 и Poetry. В CI используется Poetry 2.4.1.
Бот работает через long polling. Для одного токена запускайте один экземпляр.

```sh
git clone --branch develop https://github.com/Exichek/Protogen-Delta.git
cd Protogen-Delta
poetry install
```

Создайте `.env` из [шаблона](.env.example) командой `cp .env.example .env`
или `Copy-Item .env.example .env` в PowerShell. Заполните обязательные поля.

| Переменная | Значение |
| --- | --- |
| `TELEGRAM_TOKEN` | Токен бота от BotFather |
| `LLM_API_KEY` | Ключ API модели. Поддерживается прежнее имя `DEEPSEEK_API_KEY` |
| `ART_CHAT_ID` | Числовой ID группы или канала для коллекции артов |

По умолчанию используется DeepSeek. Для другого совместимого API укажите
`LLM_PROVIDER=openai-compatible`, `LLM_BASE_URL` и `LLM_MODEL`.
Запустите бота и проверьте ответ на `/start`.

```sh
poetry run python -m protogen_delta.main
```

<a id="docker"></a>
## Mini App и Docker

Для запуска через Compose подготовьте `.env` и укажите `MINI_APP_DOMAIN`
без схемы и порта. Направьте DNS-запись на сервер. Откройте TCP-порт 80
и порт HTTPS, по умолчанию 443. Для другого порта задайте, например,
`MINI_APP_HTTPS_PORT=8443`. Compose настроит адрес кнопки бота и Caddy.

Перед переносом действующего бота сделайте резервную копию и перенесите данные
в том `delta_data`. При первом запуске Compose создаёт пустой том.

```sh
docker compose config --quiet
docker compose up -d --build
docker compose ps
```

Откройте `/menu` в личном чате с ботом. При проблемах проверьте `/health`
на том же домене и порту. HTTP 200 означает, что бот недавно успешно связался
с Telegram. Доступность модели стоит проверять отдельно.

- [Развёртывание и диагностика после смены IP](docs/deployment.md)
- [Онлайн-копия данных и пробное восстановление](docs/online-data-backups.md)
- [Коллекция артов и команды администратора](docs/art-and-administration.md)
- [Лимиты запросов и хранение данных](docs/runtime-and-storage.md)

<a id="testing"></a>
## Проверки

```sh
poetry check
poetry run black --check src tests scripts
poetry run isort --check-only src tests scripts
poetry run flake8 src tests scripts
poetry run mypy src tests scripts
poetry run pytest --cov=src/protogen_delta --cov-fail-under=95
poetry build
```

В обязательном задании `tests` также запускаются сценарии `scripts/check_miniapp_*.cjs`
с Playwright и Google Chrome. Для локального запуска установите Playwright 1.62.1,
задайте `MINIAPP_PYTHON` из `poetry env info --executable` и выберите
`MINIAPP_BROWSER_CHANNEL=chrome` или `msedge`. Например, выполните
`node scripts/check_miniapp_converter.cjs`.

Порог покрытия — 95%. Результаты по веткам и PR доступны в [GitHub Actions](https://github.com/Exichek/Protogen-Delta/actions/workflows/tests.yml).

## Выпуски

Номер пакета хранится в [pyproject.toml](pyproject.toml). Для исправлений
увеличиваем PATCH, для совместимых возможностей MINOR, для несовместимых
изменений MAJOR. Перед выпуском обновляем [журнал сборки](docs/release-journal.md).
CI проверяет формат номера и требует его увеличения в PR в `main`.

После принятия релизного PR ставим тег `vMAJOR.MINOR.PATCH` на проверенный
коммит `main`. При отправке тега CI сверяет его с версией пакета.

## Внутреннее устройство

Точка входа — [main.py](src/protogen_delta/main.py). Telegram-обработчики находятся
в [handlers](src/protogen_delta/handlers), HTTP-интерфейс и статика в
[miniapp](src/protogen_delta/miniapp), работа с данными в
[repositories](src/protogen_delta/repositories).

- [Сборка промптов](docs/prompt-modules.md) и [проверка поведения](docs/behavior-evaluation.md)
- [Поиск в памяти](docs/memory-search.md) и [восстановление диалога](docs/dialogue-recovery.md)
- [Публичные репозитории GitHub](docs/public-github.md) и [чтение ZIP](docs/zip-archives.md)
- [Медиа и распознавание](docs/media-services.md) и [контекстные стикеры](docs/sticker-contexts.md)
- [Правила работы с репозиторием](AGENTS.md) и [журнал сборки](docs/release-journal.md)

Код распространяется по [лицензии MIT](LICENSE).
