"""Явные команды сцены без дополнительных запросов к модели."""

import re

from protogen_delta.services.turn_contract import unquoted_control_text

_SCENE = r"(?:rp|рп|сцен[ау]|сценк[ау]|ролку|ролевую\s+игру)"
STOP_PATTERN = re.compile(
    r"^\s*(?:давай\s+)?(?:стоп\s*[,!;:—–-]\s*)?(?:"
    r"(?:стоп|хватит|выйди\s+из|выходим\s+из|закончим|закончи|закончили|"
    r"заверши|завершим|завершили|закрыли|закроем|закрой|останови|не\s+продолжай)\s+"
    + _SCENE
    + r"|"
    + _SCENE
    + r"\s+(?:закончили|закрыли|закончена|окончена|завершена|завершили))"
    r"(?=$|[\s,.!?…;:—–)\-\U0001F300-\U0001FAFF\u2600-\u27BF])\s*[,!.?…;:—–-]*\s*",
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
    r"(?:\b(?:включи|включай|перейд[её]м|переходим|продолжим|продолжи)\s+(?:в\s+)?(?:режим\s+)?(?:рп|rp)\b|"
    r"\b(?:давай|хочу|начн[её]м|начать)\b.{0,40}\b(?:rp|рп(?:шить|шиться|ить)?|рол(?:ку|евую))\b|"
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


# Распознаём весь жест, чтобы «обнял и достал меч» оставалось сюжетным ходом.
_GESTURE = re.compile(
    r"(?:(?:нежно|мягко|крепко|тихо(?:нько)?|слегка|осторожно|аккуратно|сонно|улыбаясь)\s+)?(?:"
    r"(?:обнимаю|обнял[аи]?|приобнял[аи]?|приобнимаю)(?:\s+тебя)?|"
    r"(?:глажу|погладил[аи]?)(?:\s+тебя)?\s+по\s+(?:голове|головке|ушам|спине|шерсти)|"
    r"(?:чешу|почесал[аи]?|почёсываю|почесываю)(?:\s+тебя)?\s+за\s+уш(?:ком|ками|ами)|"
    r"(?:чешу|почесал[аи]?|поч[её]сываю)(?:\s+тебя)?\s+за\s+ухом|"
    r"(?:прижал(?:ся|ась|ись)|прижимаюсь|прильнул[аи]?)(?:\s+к\s+тебе)?|"
    r"(?:уткнул(?:ся|ась)|утыкаюсь)(?:\s+носом)?\s+в\s+(?:твою\s+)?шерсть|"
    r"(?:л[её]г|легла|ложусь|сел[аи]?|сажусь)\s+рядом(?:\s+с\s+тобой)?|"
    r"улыбнул(?:ся|ась|ись)|улыбаюсь|вздохнул[аи]?|вздыхаю|кивнул[аи]?|киваю|"
    r"смеюсь|засмеял(?:ся|ась)|подмигнул[аи]?|подмигиваю|"
    r"(?:машу|помахал[аи]?)(?:\s+тебе)?\s+(?:рукой|лапой|лапкой)|"
    r"waves?(?:\s+hello)?|smiles?|sighs?|"
    r"буп(?:аю|нул[аи]?)?(?:\s+тебя)?(?:\s+в\s+(?:нос|визор))?|hug(?:s)?(?:\s+you)?|pats?\s+your\s+head)",
    re.I,
)


def casual_affection(text: str) -> bool:
    """Бытовые жесты сохраняют текущий режим. Любое сюжетное действие важнее."""
    gestures = [
        part
        for action in roleplay_actions(text)
        for part in re.split(r"\s*,\s*|\s+и\s+", action.rstrip(".!… "), flags=re.I)
    ]
    return bool(gestures) and all(_GESTURE.fullmatch(part) for part in gestures)


def _declines_scene(text: str) -> bool:
    """Явное ограничение на начало сцены вне цитат, кода и самих действий."""
    direct = re.sub(r"\*[^*\n]+\*", " ", unquoted_control_text(text))
    return bool(
        re.search(
            r"\b(?:без (?:сцены|рп|rp|ролки|отыгрыша)|не (?:хочу|надо|начинай|давай) (?:сцен[уы]|рп|rp|ролку))\b",
            direct,
            re.I,
        )
    )


def has_scene_action(text: str) -> bool:
    return (
        has_roleplay_action(text)
        and not casual_affection(text)
        and not _declines_scene(text)
    )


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
    if _declines_scene(text):
        return False
    match = INTENT_PATTERN.search(unquoted_control_text(text))
    return match is not None and not re.search(r"\bне\s*$", text[: match.start()], re.I)


def has_delta_appearance_intent(text: str) -> bool:
    """Распознать назначение Дельте облика по приложенному изображению."""
    return APPEARANCE_REFERENCE_PATTERN.search(text) is not None


def has_delta_appearance_reset(text: str) -> bool:
    """Распознать просьбу вернуть базовый облик Дельты."""
    return APPEARANCE_RESET_PATTERN.search(text) is not None


_STOP_TAIL = r"(?:[.!… )\t\n\U0001F300-\U0001FAFF\u2600-\u27BF\ufe0f\u200d]|:[3)])*"
_FINAL_STOP = re.compile(
    r"(?:[,;.!…\n]|\b(?:ладно|вс[её]|окей|хорошо)\b)\s*(?:давай\s+)?стоп\s+(?:рп|rp)"
    + _STOP_TAIL
    + r"$",
    re.I,
)


def split_roleplay_stop(text: str) -> str | None:
    """Вернуть оставшийся вопрос; None означает отсутствие команды остановки."""
    match = STOP_PATTERN.match(text)
    if match is None:
        # «Я тут :3, стоп рп». Не исполнять цитаты, примеры и косвенную речь.
        visible = unquoted_control_text(text)
        if not _FINAL_STOP.search(visible):
            return None
        visible = re.sub(r"\bя\s+вс[её]\s+сказал[а]?\b", "", visible, flags=re.I)
        if re.search(
            r"\b(?:если|например|пример|скажи|переведи|напиши|сказал[аи]?|цитирую)\b",
            visible,
            re.I,
        ):
            return None
        return ""
    # Двоеточие смайлика могло войти в разделитель после команды.
    end = match.end()
    start = end - int(text[end - 1] == ":")
    if re.fullmatch(_STOP_TAIL, text[start:]):
        return ""
    remaining = text[end:].strip()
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
