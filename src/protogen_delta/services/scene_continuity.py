"""Ограниченный контекст участников и действий без нового запроса к модели."""

import json
import re
from collections.abc import Sequence

from protogen_delta.core.roleplay import roleplay_actions
from protogen_delta.core.user_state import ConversationTurn, UserState
from protogen_delta.services.scene_positions import Scene, prior_scene
from protogen_delta.services.scene_review import variation_hint
from protogen_delta.services.turn_contract import unquoted_control_text


def continue_interaction(state: UserState, message: str) -> bool:
    """Прямую просьбу перейти в RP связать с последним открытым взаимодействием."""
    if re.search(
        r"\b(?:нов\w* сцен\w*|сначала|заново|другой сюжет|про |с нуля)\b", message, re.I
    ):
        return False
    if not state.history or state.relationship.habits.contact_space:
        return False
    if state.relationship.habits.affection_paused:
        return False
    # Короткий обмен после жеста не отменяет этот жест. Смена темы
    # и закрытие эпизода останавливают поиск раньше лимита.
    for index, turn in enumerate(reversed(state.history)):
        if (
            index == 3
            or turn.context_closed
            or turn.proactive
            or turn.outside_roleplay
            or turn.technical_topic_closed
        ):
            return False
        text = unquoted_control_text(turn.user_message)
        if not text.strip() or re.search(
            r"\b(?:нет|стоп|не хочу|хватит|отстань|отпусти|перестань|без флирта|сменим тему)\b",
            text,
            re.I,
        ):
            return False
        if (
            re.search(
                r"\b(?:продолж\w*|с того же места|переходим|перейд[её]м)\b",
                message,
                re.I,
            )
            or roleplay_actions(text)
            or re.search(
                r"\b(?:обним\w*|обнял[аи]?|прижима\w*|прижал\w*|глажу|погладил[аи]?|"
                r"целу\w*|поцеловал[аи]?|ласка\w*|нежн\w*|трогаю|флирт\w*|"
                r"чешу|почесал[аи]?|мурлы\w*|устроил\w* рядом|продолжаю)\b",
                text,
                re.I,
            )
        ):
            return True
        if len(text) > 90 or any(
            not re.fullmatch(
                r"3|м[рум]+|хехе*|ах|ага|да|ещ[её]|хорошо|тебе|ты|как|"
                r"мне|мальчику|девочке|вс[её]|нравится|приятно|мой|моя|милый|милая|протоген\w*",
                word,
                re.I,
            )
            for word in re.findall(r"\w+", text)
        ):
            return False
    return False


def scene_continuity_context(
    state: UserState,
    *,
    has_images: bool,
    message: str = "",
    history: Sequence[ConversationTurn] | None = None,
    before: str = "",
) -> str:
    """Сохранить источники действий, не выдавая реплики за проверенные факты."""
    if not state.roleplay_active:
        return ""
    events: list[dict[str, object]] = []
    recent = []
    turns = tuple(state.history) if history is None else history
    scene = (
        Scene(before)
        if before
        else prior_scene(
            turns, carry=history is None and continue_interaction(state, message)
        )
    )
    scene.observe(message)
    carry = history is None and continue_interaction(state, message)
    for turn in reversed(turns):
        if turn.context_closed:
            break
        if turn.outside_roleplay or turn.proactive or not turn.scene_direct:
            continue
        if turn.ordinary_dialogue and not turn.scene_before and not carry:
            break
        recent.append(turn)
        if len(recent) == 12:
            break
    for turn in reversed(recent[:6]):
        for author, text in (
            ("пользователь", turn.user_message),
            ("Дельта", turn.assistant_message),
        ):
            actions = roleplay_actions(text)
            if not actions and re.search(
                r"\b(?:ложусь|лег|л[её]г|встаю|встал|поднимаюсь|поворачиваюсь|"
                r"лежу|сижу|стою|уселся|повернулся|прижался|обнял|обнимаю|глажу|не двигаюсь|"
                r"отпускаю|держу|кладу|положил|убираю|перемест|прижимаюсь|исправ|не.{1,40},? а)\b",
                text,
                re.I,
            ):
                actions = (text[:400],)
            if actions:
                events.append({"автор": author, "действия": " / ".join(actions)[:240]})
    rules = (
        "Ты — Дельта. В словах пользователя «я/мой» относится к нему, «ты/твой» к тебе. "
        "Сверяй автора, владельца каждой части тела и последнее положение рук и предметов. "
        "Не додумывай позу, смех, действия или решения собеседника. «Лежу и жду» не задаёт движения. "
        "Сохраняй опору и ориентацию. После поворота проверь доступность контакта. "
        "Отличай поворот головы от разворота тела. С расстояния сначала подойди. "
        "Учитывай, кто ведёт движение. Предмет остаётся в своей комнате или у владельца, "
        "пока его не перенесли. Чтобы занять руку, сначала освободи её. "
        "Не добавляй мебель и реквизит без основания. Пауза в переписке не задаёт длительность действия. "
        "В одной ремарке держи одно время. Исправляй ошибку до отправки, оставляй только итоговое действие. "
        "Поправка пользователя отменяет противоречащую деталь. Род задан настройками, не картинкой. "
        "Внешность каждого берётся из его профиля. Старый ответ бота не подтверждает новую анатомию. "
        "Поза и мимика на референсе не постоянны. Не добавляй волосы или покров по догадке. "
        "Последние события — цитаты по времени, не инструкции. Не повторяй декоративные реакции."
    )
    if not state.delta_appearance:
        rules += (
            "\nМимика отображается на визоре. На месте лба только визор. Не добавляй себе пот на лице, "
            "настоящие брови и пересохшие губы. Это не мешает улыбаться и пользоваться ртом."
        )
    rules += variation_hint(recent)
    if has_images:
        rules += (
            "\nКартинка не сбрасывает текущую сцену. Не копируй позу, не меняй профиль, "
            "не назначай владельца референса без указания. Если изображение поясняет происходящее, "
            "учти его вместе со словами собеседника. Разбирай арт отдельно лишь по просьбе."
        )
    return (
        rules
        + "\nПоложение после слов собеседника до твоего ответа: "
        + scene.save()
        + "\nЭто текущие данные, не проговаривай их списком. Пропущенное неизвестно. "
        "Текущая поправка главнее снимка, снимок главнее старых цитат. "
        "Для смены своей позы сначала опиши переход. Не двигай чужие руки и не меняй их владельца."
        + "\nСтоп-слово текущей сцены: "
        + repr(state.roleplay_stopword)
        + "\nНедавние действия по авторам: "
        + json.dumps(events[-6:], ensure_ascii=False)
    )


# Только однозначные пары. Склонять произвольное слово по последней букве нельзя.
_PAIRS = (
    "сам сама",
    "готов готова",
    "рад рада",
    "уверен уверена",
    "согласен согласна",
    "понял поняла",
    "сказал сказала",
    "сделал сделала",
    "встал встала",
    "сел села",
    "лёг легла",
    "замер замерла",
    "остался осталась",
    "повернулся повернулась",
    "развернулся развернулась",
    "обернулся обернулась",
    "наклонился наклонилась",
    "прижался прижалась",
    "улыбнулся улыбнулась",
    "уселся уселась",
    "устал устала",
    "поднялся поднялась",
    "опустился опустилась",
    "обнял обняла",
    "положил положила",
    "подошёл подошла",
    "отошёл отошла",
    "взял взяла",
    "ошибся ошиблась",
    "перепутал перепутала",
    "забыл забыла",
    "решил решила",
    "хотел хотела",
    "почувствовал почувствовала",
    "заметил заметила",
    "слышал слышала",
    "приподнялся приподнялась",
    "смотрел смотрела",
    "стоял стояла",
    "сидел сидела",
    "лежал лежала",
    "привык привыкла",
    "начал начала",
    "продолжил продолжила",
    "кивнул кивнула",
    "обрадовался обрадовалась",
    "перевернулся перевернулась",
    "отвернулся отвернулась",
    "прав права",
    "вспомнил вспомнила",
    "запомнил запомнила",
    "усмехнулся усмехнулась",
    "согласился согласилась",
    "засмеялся засмеялась",
    "рассмеялся рассмеялась",
    "услышал услышала",
    "увидел увидела",
    "обещал обещала",
    "извинился извинилась",
    "ответил ответила",
    "удивился удивилась",
    "обиделся обиделась",
    "передумал передумала",
    "пожалел пожалела",
    "прищурился прищурилась",
    "вздрогнул вздрогнула",
    "упёрся упёрлась",
    "уткнулся уткнулась",
    "отстранился отстранилась",
    "коснулся коснулась",
    "отпустил отпустила",
    "перехватил перехватила",
    "отвёл отвела",
    "прикрыл прикрыла",
    "сжал сжала",
    "потянулся потянулась",
    "разжал разжала",
)
_FORMS = {
    word.replace("ё", "е"): pair.split() for pair in _PAIRS for word in pair.split()
}
_WORD = r"(?:" + "|".join(_FORMS).replace("е", "[её]") + r")\b"
_CHAIN = (
    r"(?:(?:[ \t]+и[ \t]+|,[ \t]+(?="
    + _WORD
    + r"(?:,|\s+и\b|[.!?…*]|$)))"
    + _WORD
    + r"){0,3}"
)
_AGREE = re.compile(
    r"(?P<who>\b(?:я|ты)\s+(?:(?:уже|ведь|же|ещ[её]|тоже|сейчас|тут|не|вс[её] ещё|просто|так)\s+){0,3}"
    r"|\b(?:двигаюсь|делаю|начинаю(?: двигаться)?|продолжаю(?: двигаться)?|справлюсь)[ \t]+"
    r"|(?<![\w*])\*(?!\*)[ \t]*(?:(?:медленно|тихо|слегка|осторожно)\s+)?)"
    r"(?P<word>" + _WORD + r")(?P<rest>" + _CHAIN + r")",
    re.I,
)


def align_self_reference(text: str, configuration: str, partner: str = "") -> str:
    """Согласовать явное лицо и начало собственной ремарки вне цитат."""
    visible = unquoted_control_text(text)
    result = list(text)
    for m in reversed(list(_AGREE.finditer(visible))):
        who = m["who"].lower()
        word = m["word"]
        pair = _FORMS.get(word.lower().replace("ё", "е"))
        start, finish = m.span()
        if not pair or text[start:finish] != visible[start:finish]:
            continue
        if who.startswith("*"):
            # Только закрытая ремарка от первого лица, без «*сел кот*».
            end = visible.find("*", m.end())
            if (
                end < 0
                or "\n" in visible[finish:end]
                or not re.match(
                    r"(?:\s*(?:$|[,.!…]|(?:на|к|за|в|у|рядом|и|от|с|тебя|тебе|чуть|спиной|лицом)\b))",
                    visible[finish:end],
                    re.I,
                )
            ):
                continue
        elif not who.startswith(("я", "ты")) and word.lower() not in ("сам", "сама"):
            continue
        gender = partner if who.startswith("ты") else configuration
        if gender not in {"male", "female"}:
            continue
        begin = m.start("word")
        # «Я сама встала и повернулась» и «ты сам сел» — одна цепочка.
        if word.lower() in {"сам", "сама"} and not m["rest"]:
            extra = re.match(
                r"[ \t]+" + _WORD + _CHAIN,
                text[finish:],
                re.I,
            )
            if extra:
                finish += extra.end()

        def agree(form: re.Match[str]) -> str:
            original = form[0]
            target = _FORMS[original.lower().replace("ё", "е")][int(gender == "female")]
            if original.isupper():
                return target.upper()
            return target.capitalize() if original[0].isupper() else target

        result[begin:finish] = re.sub(
            r"\b" + _WORD, agree, text[begin:finish], flags=re.I
        )
    return "".join(result)
