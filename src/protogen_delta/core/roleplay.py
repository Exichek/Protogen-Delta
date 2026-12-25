"""Явные команды сцены без дополнительных запросов к модели."""

import re

_SCENE = r"(?:rp|рп|сцен[ау]|сценк[ау]|ролку|ролевую\s+игру)"
STOP_PATTERN = re.compile(
    r"^\s*(?:давай\s+)?(?:стоп\s*[,!;:—–-]\s*)?(?:"
    r"(?:стоп|хватит|выйди\s+из|выходим\s+из|закончим|закончи|закончили|"
    r"заверши|завершим|завершили|закрыли|закроем|закрой|останови|не\s+продолжай)\s+"
    + _SCENE
    + r"|"
    + _SCENE
    + r"\s+(?:закончили|закрыли|закончена|окончена|завершена|завершили))"
    r"(?=$|[\s,.!?…;:—–-])\s*[,!.?…;:—–-]*\s*",
    re.IGNORECASE,
)
CONFIG_PATTERN = re.compile(
    r"^\s*(?:давай\s+)?(?:в этой сцене\s+)?ты\s+"
    r"в\s+(женской|мужской)\s+конфигурации(?=$|[\s.!;,])",
    re.IGNORECASE,
)
CHARACTER_PATTERN = re.compile(
    r"^\s*мой персонаж\s*:\s*([^\n]{1,500})\s*$", re.IGNORECASE
)
INTENT_PATTERN = re.compile(
    r"(?:\b(?:давай|хочу|начн[её]м|начать)\b.{0,40}\b(?:rp|рп(?:шить|шиться|ить)?|рол(?:ку|евую))\b|"
    r"\b(?:сыграем|поиграем|отыграем)\b.{0,40}\b(?:сцену|сюжет|роли?)\b)",
    re.IGNORECASE | re.DOTALL,
)
APPEARANCE_REFERENCE_PATTERN = re.compile(
    r"(?:\b(?:хочу\s+тебя\s+видеть|будь|будешь|выгляди|отыгрывай)\b"
    r".{0,80}\b(?:так(?:им|ой)|в\s+таком\s+(?:виде|облике)|персонаж(?:ем|а)?|"
    r"образе?|как\s+на\s+(?:арте|картинке|фото))\b|"
    r"\b(?:это|вот)\b.{0,40}\b(?:твой|для\s+тебя)\b.{0,40}"
    r"\b(?:образ|облик|персонаж|внешность)\b)",
    re.IGNORECASE | re.DOTALL,
)
APPEARANCE_RESET_PATTERN = re.compile(
    r"\b(?:сбрось|забудь|убери|отмени|верни)\b.{0,40}"
    r"\b(?:облик|образ|внешность|обычный\s+вид)\b|"
    r"\b(?:будь|стань)\s+(?:снова\s+)?собой\b",
    re.IGNORECASE | re.DOTALL,
)


def roleplay_actions(text: str) -> tuple[str, ...]:
    """Извлечь действия в одиночных звёздочках вне кода и формул."""
    actions: list[str] = []
    without_code = re.sub(r"```.*?(?:```|$)|`[^`\n]*(?:`|$)", "", text, flags=re.DOTALL)
    for match in re.finditer(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", without_code):
        action = match[1].strip()
        if re.search(r"[^\W\d_]{2,}", action) and not re.search(r"[=+^<>/\\|]", action):
            actions.append(action)
    return tuple(actions)


def has_roleplay_action(text: str) -> bool:
    return bool(roleplay_actions(text))


def casual_affection(text: str) -> bool:
    """Короткий дружеский жест сам по себе не начинает отдельную сцену."""
    actions = roleplay_actions(text)
    return (
        bool(actions)
        and len(actions) <= 2
        and all(
            re.fullmatch(
                r"(?:нежно\s+|мягко\s+|крепко\s+|тихонько\s+)?(?:"
                r"обнимаю(?:\s+тебя)?|обнял(?:\s+тебя)?|"
                r"(?:глажу|погладил)(?:\s+тебя)?\s+по\s+(?:голове|головке|ушам|спине)|"
                r"(?:чешу|почесал)(?:\s+тебя)?\s+за\s+уш(?:ком|ками)|"
                r"буп(?:аю)?(?:\s+тебя)?|hug(?:s)?(?:\s+you)?|pats?\s+your\s+head"
                r")[.!… ]*",
                action,
                re.I,
            )
            for action in actions
        )
    )


def has_scene_action(text: str) -> bool:
    return has_roleplay_action(text) and not casual_affection(text)


def user_will_start_scene(text: str) -> bool:
    """Пользователь берёт первый ход на себя вместо запроса завязки."""
    return bool(
        re.search(
            r"(?:^|[\s,.!;:])(?:я\s+)?(?:начну|начинаю|первым\s+начну|первой\s+начну)\b",
            text,
            re.I,
        )
    )


def has_roleplay_intent(text: str) -> bool:
    """Распознать явное предложение начать RP без действия в звёздочках."""
    match = INTENT_PATTERN.search(text)
    return match is not None and not re.search(r"\bне\s*$", text[: match.start()], re.I)


def has_delta_appearance_intent(text: str) -> bool:
    """Распознать назначение Дельте облика по приложенному изображению."""
    return APPEARANCE_REFERENCE_PATTERN.search(text) is not None


def has_delta_appearance_reset(text: str) -> bool:
    """Распознать просьбу вернуть базовый облик Дельты."""
    return APPEARANCE_RESET_PATTERN.search(text) is not None


def split_roleplay_stop(text: str) -> str | None:
    """Вернуть оставшийся вопрос; None означает отсутствие команды остановки."""
    match = STOP_PATTERN.match(text)
    if match is None:
        return None
    start = match.end()
    remaining = text[start:].strip()
    if re.match(r"(?:вчера|раньше|тогда|или|если|когда)\b", remaining, re.I):
        return None
    return remaining


def scene_configuration(text: str) -> str | None:
    """Распознавать только явное назначение конфигурации Дельты."""
    match = CONFIG_PATTERN.match(text)
    if match is None:
        return None
    return "female" if match[1].lower() == "женской" else "male"


def scene_character(text: str) -> str | None:
    """Сохранить только описание, явно заданное пользователем."""
    match = CHARACTER_PATTERN.match(text)
    return match[1].strip() if match else None
