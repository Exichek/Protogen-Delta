"""Сборка системного промпта из тематических секций."""

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

from protogen_delta.core.memory_revisions import personal_recall
from protogen_delta.core.roleplay import casual_affection
from protogen_delta.core.user_state import ConversationTurn
from protogen_delta.core.web_image_request import is_web_image_request
from protogen_delta.services.body_profile import (
    body_details,
    full_body_allowed,
    own_measurements,
)
from protogen_delta.services.prompt_assembly import PromptAssembly
from protogen_delta.services.public_github import GITHUB_TOOLS, github_links
from protogen_delta.services.turn_contract import (
    closes_technical_topic,
    technical_request_text,
    unquoted_control_text,
)

ExampleContract = Literal["legacy", "isolated", "guidance"]

_OWN_VISOR = re.compile(
    r"\b(?:(?:тво[йяеё]|твоего|тво[её]м|твоим|у тебя|тебя)\s+(?:на\s+)?визор\w*|визор\w*\s+у тебя)\b",
    re.I,
)
_VISOR_DETAIL = re.compile(
    r"(?:а |и )?(?:(?:какой )?он (?:на ощупь|мягкий|тв[её]рдый|упругий|из стекла|стеклянный|открывается|снимается)|"
    r"какой на ощупь|на ощупь|как он (?:открывается|устроен)|как ты (?:ешь|пь[её]шь)(?: чай| воду)?)"
    r"[?!., )]*(?:(?:мягкий или тв[её]рдый|тв[её]рдый или мягкий)[?!., )]*)?|"
    r"(?:то есть )?ты точно знаешь (?:его )?тв[её]рдость или это сравнение[?!., )]*",
    re.I,
)

_LORE_PATTERN = re.compile(
    r"\b(?:протоген\w*|киборг\w*|нанит\w*|визор\w*|кто\s+ты|"
    r"что\s+ты\s+такое|расскажи\s+о\s+себе|ты\s+робот|твой\s+вид|"
    r"твоя\s+история|твой\s+создатель)\b",
    re.IGNORECASE,
)
_BODY_PATTERN = re.compile(
    r"\b(?:тво[еёийю]|тебя|у\s+тебя|дельт\w*)\b.{0,55}"
    r"\b(?:тел\w*|анатоми\w*|внешност\w*|облик\w*|выгляди\w*|"
    r"визор\w*|хвост\w*|уш\w*|лап\w*|когт\w*|крыл\w*|"
    r"член\w*|ху[ейя]\w*|вагин\w*|жоп\w*|груд\w*|сись\w*)\b|"
    r"\b(?:как\s+ты\s+выглядишь|опиши\s+себя)\b",
    re.IGNORECASE | re.DOTALL,
)
_URL_PATTERN = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
_WEB_PATTERN = re.compile(
    r"\b(?:интернет\w*|инет\w*|онлайн|загугл\w*|погугл\w*|web|internet|search)\b|"
    r"\b(?:найди|поищи|проверь|посмотри|глянь|глянуть)\b.{0,80}\b(?:сет[ьи]|сайт)|"
    r"\b(?:найди|поищи|отыщи)\b.{0,80}"
    r"\b(?:инф(?:а|у|ы|е|ой|ою)|информац\w*|сведени\w*)\b|"
    r"\b(?:сколько|какие)\b.{0,80}\b(?:марки|бренд\w*|энергетик\w*|вкус\w*)\b|"
    r"\b(?:новост\w*|релиз\w*|цена\w*)\b|"
    r"\b(?:актуальн\w*|последн\w*|свеж\w*)\s+(?:\w+\s+){0,3}"
    r"(?:верси\w*|данн\w*|курс\w*|котиров\w*|цен\w*|событи\w*|"
    r"сводк\w*|инф(?:а|у|ы|е|ой|ою)|информац\w*|сведени\w*|обновлен\w*)\b",
    re.IGNORECASE | re.DOTALL,
)
# Снимаем только бытовой оборот. Новая просьба в той же реплике остаётся видимой.
_PERSONAL_NEWS = re.compile(
    r"\b(?:(?:(?:у меня|у нас|есть|держи|лови|слушай|вот|прин[её]с|принесла|расскажу|сообщу|хочешь)"
    r"(?: (?:для тебя|тебе|есть|одна|одну|ещ[её]|тут|такая|такую)){0,4} )?"
    r"(?:хорош|плох|отличн|приятн|крут|радостн|офигенн|шикарн|ахуенн|охуенн|классн|личн)"
    r"(?:ая|ую|ые|ие) новост(?:ь|и)|"
    r"(?:у меня|у нас|для тебя|держи|расскажу|хочешь|слушай|есть) (?:есть )?новость|"
    r"(?:как тебе|вот это|это же|вот так|что за|как вам) новость|"
    r"(?:какие (?:у тебя|у нас)|твои|мои|наши) новости|новости (?:у тебя|у меня|от меня))\b",
    re.I,
)
_EXTERNAL = re.compile(
    r"\b(?:найди|поищи|проверь|загугли|расскажи|покажи|прочти|дай|посмотри|подбери|узнай|пришли)"
    r"[^.!?;\n]{0,60}\bновост\w*|\bновост\w* (?:в мире|за сегодня)\b",
    re.I,
)
_LOCAL_UPDATE = re.compile(
    r"\b(?:тебя (?:обновил[аи]?|обновлял[аи]?)|(?:обновил[аи]?|обновлял[аи]?) тебя|"
    r"твоя прошивка|тво[её] обновление|ты (?:помнишь|злопамятный)|"
    r"(?:я )?(?:тебе (?:уже )?(?:поставил|установил|добавил)|назвал это образно)|"
    r"в переносном смысле|я образно|это (?:была )?(?:метафора|шутка))\b",
    re.I,
)


def web_intent(message: str) -> bool:
    visible = unquoted_control_text(message)
    return bool(
        _EXTERNAL.search(visible)
        or _WEB_PATTERN.search(_PERSONAL_NEWS.sub(" ", visible))
        or re.search(r"\bчто за новость (?:о|об|про|из|по)\b", visible, re.I)
    )


_VERIFY_FACT_PATTERN = re.compile(
    r"\b(?:правда\s*(?:ли)?\s*[,?:]?\s*что|насколько\s+(?:(?:это|он|она|оно)\s+)?доказан\w*|"
    r"(?:умеет|поддерживает|может)\s+ли|(?:умеет|поддерживает|способен)\b.{0,80}\?)|"
    r"\b(?:есть\s+ли|работает\s+ли|можно\s+ли)\b.{0,100}"
    r"\b(?:приложени\w*|сервис\w*|функци\w*|api|верси\w*)\b",
    re.I | re.S,
)
_CLARIFICATION_PATTERN = re.compile(
    r"уточн|подтверди|какой|какая|выбери|вариант|скажи|дай ответ", re.I
)
_NO_WEB_SEARCH = re.compile(
    r"\b(?:не\s+(?:ищи|искать)(?=\s*(?:$|[,;.!?]))|"
    r"не\s+(?:ищи|искать)(?!\s+в\s+(?:памят|истори|архив|код|файл))"
    r"[^,;.!?\n]{0,60}(?:интернет\w*|инет\w*|сет[ьи]|онлайн)|"
    r"не\s+(?:гугли|гуглить|загугли|погугли)|"
    r"без\s+(?:поиска|интернета|инета)|не\s+(?:нужен|надо)\s+(?:веб[- ]?)?поиск|"
    r"не\s+(?:используй|пользуйся)\s+(?:поиск\w*|интернет\w*|инет\w*)|"
    r"(?:do\s+not|don't)\s+(?:search|browse)|no\s+(?:web\s+)?search)\b",
    re.I,
)


def web_search_forbidden(message: str) -> bool:
    """Учитывать запрет поиска из собственной реплики, а не цитаты."""
    return bool(_NO_WEB_SEARCH.search(unquoted_control_text(message)))


def recall_request(message: str) -> bool:
    """Для сверки личной истории исключить вопросы о каноне и внешних данных."""
    return bool(
        personal_recall(message)
        and not (
            _URL_PATTERN.search(message)
            or web_intent(message)
            or own_measurements(message)
            or _OWN_VISOR.search(message)
            or _BODY_PATTERN.search(message)
            or re.search(
                r"\b(?:найди|поищи|сверь с источниками|проверь по источникам)\b",
                message,
                re.I,
            )
        )
    )


def local_companion_question(message: str) -> bool:
    """Свой образ, настроение и дружеский жест не требуют внешнего поиска."""
    visible = unquoted_control_text(message)
    if (
        _URL_PATTERN.search(message)
        or web_intent(visible)
        or re.search(
            r"\b(?:найди|поищи|сверь с источниками|проверь по источникам)\b",
            visible,
            re.I,
        )
    ):
        return False
    if (
        own_measurements(message)
        or _OWN_VISOR.search(visible)
        or (_BODY_PATTERN.search(visible) and full_body_allowed(visible))
        or re.search(
            r"\b(?:уши|хвост|лапы|когти|шерсть|окрас|тело) у тебя\b", visible, re.I
        )
    ):
        return True
    if _VERIFY_FACT_PATTERN.search(visible):
        return False
    return (
        personal_recall(visible)
        or bool(_PERSONAL_NEWS.search(visible) or _LOCAL_UPDATE.search(visible))
        or casual_affection(visible)
        or bool(
            re.search(
                r"\b(?:как\s+(?:у\s+тебя\s+дела|ты\s+себя\s+чувствуешь|тво[её]\s+настроение)|"
                r"чем\s+(?:ты\s+)?(?:увлекаешься|занимаешься|интересуешься)|"
                r"что\s+ты\s+(?:чувствуешь|хочешь\s+обсудить)|"
                r"ты\s+(?:сам\s+)?(?:улыбаешься|грустишь)|"
                r"тво[йяёе]\s+(?:визор|мимика|шерсть|уши|хвост|характер))\b",
                visible,
                re.I,
            )
        )
    )


_FOLLOWUP_PATTERN = re.compile(
    r"^\s*(?:\d+[\s,.!]*$|да\b|нет\b|перв\w*\b|втор\w*\b|"
    r"трет\w*\b|именно\b|верно\b|город\b|москва\b|springfield\b)",
    re.I,
)
_WEATHER_PATTERN = re.compile(
    r"\b(?:погод\w*|температур\w*|прогноз\w*|осадк\w*|дожд\w*|снег\w*|ливень|ливня\w*|гроз\w*|голол[её]д\w*|зонт\w*)\b",
    re.I,
)


def weather_request(message: str) -> bool:
    """Отличать прогноз от рассказа о погоде, шутки и образного сравнения."""
    visible = unquoted_control_text(message).strip()
    if not _WEATHER_PATTERN.search(visible):
        return False
    if re.search(
        r"\b(?:покажи|посмотри|проверь|узнай|скажи|глянь)\b.{0,30}\b(?:погод\w*|прогноз\w*)\b",
        visible,
        re.I,
    ):
        return True
    if personal_recall(visible) or re.search(
        r"\b(?:пошути|шутк\w*|анекдот\w*|стих\w*|сказк\w*|метафор\w*|словно|будто|"
        r"сравни|представь|нарисуй|рисун\w*|назван\w*|песн\w*|придумай)\b",
        visible,
        re.I,
    ):
        return False
    return bool(
        re.search(
            r"^(?:(?:а |ну )?(?:погод[ау]|прогноз|температура|осадки|дождь|снег)\b"
            r"(?:[?! .]*$| (?:в|на|для|сегодня|завтра|сейчас)\b))|"
            r"\b(?:какая|какую|какой|сколько|будет|ожидается|ожидаются|когда|пойд[её]т|нужен ли|брать ли|"
            r"предвидится|градусов|холодно ли|прогноз погоды)\b|"
            r"(?:сегодня|завтра|послезавтра|сейчас|зонт|в [а-яё-]+)[^?]*\?",
            visible,
            re.I,
        )
    )


_RATE_PATTERN = re.compile(
    r"\b(?:курс\w*|валют\w*|доллар\w*|евро|рубл\w*|иен\w*|юан\w*|"
    r"usd|eur|rub|jpy|cny)\b",
    re.I,
)
_TIME_PATTERN = re.compile(
    r"\b(?:который\s+час|сколько\s+времени|текущее\s+время|"
    r"сегодняшн(?:яя|юю)\s+дат\w*|какая\s+(?:сегодня\s+)?дата|"
    r"время\s+(?:в|по)\s+[\w-]+)\b",
    re.I,
)
_CALCULATE_PATTERN = re.compile(
    r"\b(?:посчитай|вычисли|рассчитай|калькулятор\w*|calculate)\b|"
    r"\d\s*(?:[+*/%×÷^−-]|\*\*)\s*[\d(]|"
    r"\b(?:сколько|во\s+сколько)\b.{0,100}\b(?:процент\w*|раз\w*|сумм\w*|разниц\w*)\b",
    re.I,
)
_TECHNICAL_PATTERN = re.compile(
    r"```|\b(?:docker|python|linux|api|sql|код\w*|лог\w*|кеш\w*|кэш\w*|"
    r"токен\w*|сервер\w*|ошибк\w*|программ\w*|репозитор\w*|"
    r"ускорен\w*|производительн\w*|debug\w*|traceback)\b|"
    r"\b(?:на\s+ч[её]м\s+(?:ты\s+)?(?:создан\w*|построен\w*)|"
    r"(?:твой|твоё|твое)\s+(?:ядро|провайдер|основа)|"
    r"(?:какая|какой)\s+(?:у\s+тебя\s+)?(?:модель|нейросеть|провайдер))\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class PromptSections:
    """Хранить независимые секции личности и RP."""

    core: str
    lore: str = ""
    body: str = ""
    roleplay: str = ""
    species: str = ""
    female_body: str = ""
    adult_body_male: str = ""
    adult_body_female: str = ""
    adult_roleplay: str = ""
    technical: str = ""
    visual: str = ""
    voice: str = ""
    scene_voice: str = ""


@dataclass(frozen=True, slots=True)
class ExampleGuidance:
    """Оценочный кандидат: ориентиры манеры без готовых реплик и сюжетов."""

    voice: str
    scene: str


@dataclass(frozen=True, slots=True)
class HistorySelection:
    """Краткое резюме старых ходов и последние живые ходы."""

    summary: str
    recent: tuple[ConversationTurn, ...]


class PromptComposer:
    """Подключать тяжёлые секции промпта только по контексту запроса."""

    def __init__(
        self,
        sections: PromptSections,
        *,
        example_contract: ExampleContract = "legacy",
        guidance: ExampleGuidance | None = None,
    ) -> None:
        """Сохранить предварительно загруженные секции промпта."""
        if not sections.core.strip():
            raise ValueError("Основная секция промпта не может быть пустой")
        if example_contract not in {"legacy", "isolated", "guidance"}:
            raise ValueError("Неизвестный контракт стилевых примеров")
        if example_contract == "guidance" and (
            guidance is None or not guidance.voice.strip() or not guidance.scene.strip()
        ):
            raise ValueError("Кандидату guidance нужны оба текста ориентиров манеры")
        self._guidance = guidance
        self._sections = sections
        self.example_contract = example_contract

    def body_followup(
        self, message: str, history: Sequence[ConversationTurn], user_id: int
    ) -> str:
        """Полная секция тела уже содержит эти факты."""
        if _BODY_PATTERN.search(message) and full_body_allowed(message):
            return ""
        return body_details(message, self._sections.body, history, user_id)

    def visor_followup(
        self,
        message: str,
        history: Sequence[ConversationTurn],
        user_id: int,
    ) -> str:
        """Подключать деталь базового визора только к прямому уточнению о Дельте."""
        panel = re.search(
            r"\b(?:сбоку|щёк\w*|щек\w*|у уха|рядом с ухом|(?:возле|около) уха)\b",
            message,
            re.I,
        ) and re.search(
            r"\b(?:404|обозначени\w*|надпись|значок|символ\w*|круг\w*|цифр\w*|написано|знак)\b",
            message,
            re.I,
        )
        if (
            not panel
            and "404" not in message
            and not (
                _OWN_VISOR.search(message) or _VISOR_DETAIL.fullmatch(message.strip())
            )
        ):
            return ""
        if message != unquoted_control_text(message) or re.search(
            r"\b(?:http\w*|ошиб\w*|сайт\w*|страниц\w*|сервер\w*|запрос\w*|код\w*|мой|моего|него|его|е[её]|чуж\w*)\b",
            message,
            re.I,
        ):
            return ""
        recent = False
        for turn in reversed(history[-3:]):
            if (
                turn.context_closed
                or turn.technical_topic_closed
                or turn.outgoing_id
                or turn.proactive
                or turn.outside_roleplay
                or turn.sender_id not in {None, user_id}
            ):
                break
            own = turn.user_message.strip()
            if own != unquoted_control_text(own):
                break
            if _OWN_VISOR.search(own):
                recent = True
                break
            if not _VISOR_DETAIL.fullmatch(own):
                break
        if not panel:
            panel = re.search(r"\b404\b", message) and re.search(
                r"\b(?:круг\w*|панел\w*|диспле\w*|наушник\w*)\b", message, re.I
            )
        if (
            panel
            and not _LORE_PATTERN.search(message)
            and (
                recent
                or re.search(
                    r"\b(?:у тебя|тво[йяеё]|на тебе|Дельт\w*)\b", message, re.I
                )
            )
        ):
            return next(
                (
                    part.strip()
                    for part in self._sections.lore.split("\n\n")
                    if "404" in part and "боковой дисплей визора" in part
                ),
                "",
            )
        if not (
            _OWN_VISOR.search(message)
            or (recent and _VISOR_DETAIL.fullmatch(message.strip()))
        ):
            return ""
        texture = bool(
            re.search(
                r"\b(?:на ощупь|мягк\w*|тв[её]рд\w*|упруг\w*|сравнени\w*)\b",
                message,
                re.I,
            )
        )
        parts: list[str] = []
        if not _BODY_PATTERN.search(message):
            parts.extend(
                line
                for line in self._sections.body.splitlines()
                if line.startswith(("Визор —", "Поверхность визора "))
            )
        if texture:
            parts.append(
                "О фактуре визора отличай описание от догадки. Глянец сам по себе не определяет "
                "мягкость или упругость. Точная твёрдость, податливость при нажатии и материал "
                "поверхности рта в описании не заданы. Скажи об этой конкретной неопределённости. "
                "Можно предложить образное сравнение, явно обозначив его как предположение. "
                "Не достраивай из сравнения сведения о реакции на нажатие или превращении нанитов "
                "в живую ткань. Сохрани голос Дельты без общих объяснений о природе ИИ."
            )
        return " ".join(parts)

    def compose(
        self,
        user_message: str,
        *,
        is_roleplay: bool,
        has_images: bool = False,
        has_custom_appearance: bool = False,
        adult_context: bool = False,
        female_configuration: bool = False,
        technical_context: bool = False,
    ) -> str:
        """Собрать прежнюю строку из именованных тематических блоков."""
        return self.assemble(
            user_message,
            is_roleplay=is_roleplay,
            has_images=has_images,
            has_custom_appearance=has_custom_appearance,
            adult_context=adult_context,
            female_configuration=female_configuration,
            technical_context=technical_context,
        ).render()

    def assemble(
        self,
        user_message: str,
        *,
        is_roleplay: bool,
        has_images: bool = False,
        has_custom_appearance: bool = False,
        adult_context: bool = False,
        female_configuration: bool = False,
        technical_context: bool = False,
    ) -> PromptAssembly:
        """Собрать минимальный набор секций для текущего сообщения."""
        parts = PromptAssembly()

        def add(name: str) -> None:
            """Применить прежнее удаление пробелов и разделитель секций."""
            nonlocal parts
            text: str = getattr(self._sections, name)
            if text.strip():
                parts = parts.append(
                    name, ("\n\n" if parts.blocks else "") + text.strip()
                )

        add("core")
        if technical_context or self.is_technical(user_message):
            add("technical")
        if has_images:
            add("visual")
        if has_images or re.search(
            r"\b(?:фурр\w*|фурсон\w*|сергал\w*|sergal\w*|протоген\w*|protogen\w*|"
            r"примаген\w*|primagen\w*|синт(?:ы|а|ов)?|synth\w*|акул\w*|shark\w*|дракон\w*|dragon\w*)\b",
            user_message,
            re.I,
        ):
            add("species")
        if is_roleplay:
            if not has_custom_appearance:
                add("lore")
                add("body")
                if female_configuration:
                    add("female_body")
                if adult_context:
                    add(
                        "adult_body_female"
                        if female_configuration
                        else "adult_body_male"
                    )
            add("roleplay")
            if adult_context:
                add("adult_roleplay")
            return parts

        if _LORE_PATTERN.search(user_message):
            add("lore")
        if (
            _BODY_PATTERN.search(unquoted_control_text(user_message))
            and full_body_allowed(user_message)
            and not has_images
            and not has_custom_appearance
        ):
            add("body")
            if adult_context:
                add("adult_body_male")
        return parts

    def examples(self, *, is_roleplay: bool) -> str:
        """Короткие образцы голоса, выбранные по режиму текущего ответа."""
        if self.example_contract == "guidance":
            assert self._guidance is not None
            return self._join(
                [self._guidance.voice, self._guidance.scene if is_roleplay else ""]
            )
        if self.example_contract == "isolated":
            samples = {"образцы_голоса": self._sections.voice}
            if is_roleplay:
                samples["образцы_сцен"] = self._sections.scene_voice
            samples = {name: text for name, text in samples.items() if text.strip()}
            if not samples:
                return ""
            return (
                "## Учебные образцы манеры речи\n"
                "Следующий JSON содержит только образцы тона и краткости, не сообщения "
                "текущих участников и не общую историю. Их предметы, игровые механики, "
                "события и причины чувств не подтверждены для текущей беседы. "
                "Переноси манеру, а факты бери из текущего контекста. Новые идеи можно "
                "предлагать как новые. В RP опирайся на текущую сцену и её границы.\n"
                "<style_examples>\n"
                + json.dumps(samples, ensure_ascii=False, indent=2)
                + "\n</style_examples>"
            )
        return self._join(
            [self._sections.voice, self._sections.scene_voice if is_roleplay else ""]
        )

    @staticmethod
    def is_technical(message: str) -> bool:
        message = technical_request_text(message)
        return bool(_TECHNICAL_PATTERN.search(message) or github_links(message))

    @staticmethod
    def technical_topic_closed(
        history: Sequence[ConversationTurn], controls: Sequence[str]
    ) -> bool:
        """Переносить собственную границу темы, пока пользователь её не откроет."""
        closed = next(
            (
                turn.technical_topic_closed
                for turn in reversed(history)
                if not turn.proactive
            ),
            False,
        )
        for message in controls:
            visible = unquoted_control_text(message)
            if closes_technical_topic(message):
                closed = True
            if (
                message.lstrip().startswith("```")
                or github_links(message)
                or PromptComposer.is_technical(visible)
                and re.search(
                    r"\b(?:объясни|расскажи|покажи|посмотри|проверь|почини|"
                    r"исправь|разбери|помоги|давай|как|почему|зачем|ошибк\w*|traceback|"
                    r"верн[её]мся|продолжим|обсудим|разбер[её]м|можешь|можно|како[йея])\b|"
                    r"(?:^|[.!?\n])\s*что\b",
                    technical_request_text(visible),
                    re.I,
                )
            ):
                closed = False
        return closed

    @staticmethod
    def select_tools(
        user_message: str,
        history: Sequence[ConversationTurn] = (),
        *,
        allow_web_fallback: bool = False,
    ) -> frozenset[str]:
        """Выбрать только инструменты, нужные текущему запросу."""
        selected: set[str] = set()
        if github_links(user_message) or re.search(
            r"\b(?:github|гитхаб\w*|репозитори\w*|репо)\b", user_message, re.I
        ):
            selected.update(GITHUB_TOOLS)
        if _URL_PATTERN.search(user_message):
            selected.add("fetch_web_page")
        if (
            web_intent(user_message)
            or (
                _WEATHER_PATTERN.search(user_message)
                and re.search(r"\b(?:поищи|найди)\b", user_message, re.I)
            )
            or (
                _VERIFY_FACT_PATTERN.search(unquoted_control_text(user_message))
                and not re.search(r"\b(?:ты|тебя|тебе|тво\w*)\b", user_message, re.I)
            )
        ):
            selected.add("web_search")
        if weather_request(user_message):
            selected.add("get_weather")
        if _RATE_PATTERN.search(user_message):
            selected.add("get_exchange_rate")
        if _TIME_PATTERN.search(user_message):
            selected.add("get_current_time")
        if _CALCULATE_PATTERN.search(user_message):
            selected.add("calculate")
        if (
            not selected
            and history
            and not history[-1].context_closed
            and not local_companion_question(user_message)
            and len(user_message) <= 140
            and not re.search(
                r"\b(?:объясни|расскажи|покажи|давай)\b", user_message, re.I
            )
            and not _WEATHER_PATTERN.search(user_message)
            and _CLARIFICATION_PATTERN.search(history[-1].assistant_message)
            and (
                _FOLLOWUP_PATTERN.search(user_message)
                or (
                    re.fullmatch(r"[A-ZА-ЯЁ][\w ,.-]{1,60}", user_message)
                    and not re.search(
                        r"\b(?:привет|спасибо|здравствуй|стоп|как|объясни|расскажи|покажи)\b",
                        user_message,
                        re.I,
                    )
                )
            )
        ):
            # Уточнение города/региона не содержит слова «погода», но всё ещё
            # должно иметь инструмент. Старые ответы не задают новые полномочия.
            for turn in reversed(history[-2:]):
                if turn.context_closed:
                    break
                selected.update(PromptComposer.select_tools(turn.user_message))
                if selected:
                    break
        if is_web_image_request(user_message):
            selected.update({"web_search", "send_web_image"})
        if web_search_forbidden(user_message):
            selected.discard("web_search")
        elif (
            allow_web_fallback
            and not local_companion_question(user_message)
            and not (
                _WEATHER_PATTERN.search(user_message)
                and "get_weather" not in selected
                and not _VERIFY_FACT_PATTERN.search(user_message)
            )
            and not (
                history
                and not history[-1].context_closed
                and (
                    (
                        _VISOR_DETAIL.fullmatch(user_message.strip())
                        and _OWN_VISOR.search(history[-1].user_message)
                    )
                    or (
                        re.fullmatch(
                            r"(?:а |и )?(?:вес|рост|в метрах|в кг)[?!. ]*",
                            user_message,
                            re.I,
                        )
                        and own_measurements(history[-1].user_message)
                    )
                )
            )
        ):
            # Доступность схемы не делает сетевой запрос обязательным. Модель
            # может проверить незнакомый факт даже без ключевого слова «найди».
            selected.add("web_search")
        if "web_search" in selected:
            # Найденные источники нужно разрешать читать в том же ходе.
            selected.add("fetch_web_page")
        return frozenset(selected)

    @staticmethod
    def compact_history(
        history: Sequence[ConversationTurn],
        *,
        live_turns: int = 4,
        summary_chars: int = 2000,
        history_chars: int = 8000,
    ) -> HistorySelection:
        """Сжать старые ходы без отдельного запроса к модели."""
        if live_turns <= 0 or summary_chars <= 0 or history_chars <= 0:
            raise ValueError("Лимиты истории должны быть больше нуля")
        turns = [turn for turn in history if not turn.context_closed]
        recent = turns[-live_turns:]
        kept: list[ConversationTurn] = []
        used = 0
        for turn in reversed(recent):
            size = len(turn.user_message) + len(turn.assistant_message)
            if not kept and size > history_chars:
                user_limit = min(len(turn.user_message), (history_chars + 1) // 2)
                assistant_limit = min(
                    len(turn.assistant_message), history_chars - user_limit
                )
                user_limit = min(
                    len(turn.user_message), history_chars - assistant_limit
                )
                kept.append(
                    replace(
                        turn,
                        user_message=PromptComposer._shorten(
                            turn.user_message, user_limit
                        ),
                        assistant_message=PromptComposer._shorten(
                            turn.assistant_message, assistant_limit
                        ),
                    )
                )
                break
            if kept and used + size > history_chars:
                break
            kept.append(turn)
            used += size
        kept.reverse()
        # Ходы, вытесненные из подробной части по длине, тоже участвуют.
        older = turns[: len(turns) - len(kept)]
        summary = PromptComposer._history_summary(older, summary_chars)
        return HistorySelection(summary=summary, recent=tuple(kept))

    @staticmethod
    def _history_summary(turns: Sequence[ConversationTurn], budget: int) -> str:
        header = "Краткое содержание более ранней части текущего диалога:"
        remaining = budget - len(header)
        lines: list[str] = []
        # Отдаём место каждому ходу, при тесном бюджете сохраняем самые свежие.
        count = max(1, remaining // 110)
        selected = turns[-count:]
        for turn in reversed(selected):
            prefix = (
                "- Самостоятельная реплика Дельты: "
                if turn.proactive
                else (
                    f"- Пользователь Telegram ID {turn.sender_id}: "
                    if turn.sender_id
                    else "- Пользователь: "
                )
            )
            room = remaining // (len(selected) - len(lines)) - len(prefix) - 1
            if room < 12:
                break
            answer = repr(" ".join(turn.assistant_message.split()))
            if turn.proactive:
                line = prefix + PromptComposer._shorten(answer, min(352, room))
            else:
                user = repr(" ".join(turn.user_message.split()))
                room -= len("; Дельта: ")
                if room < 2:
                    break
                user_limit = min(352, max(room // 2, room - len(answer)))
                left = PromptComposer._shorten(user, user_limit)
                right = PromptComposer._shorten(answer, min(352, room - len(left)))
                line = f"{prefix}{left}; Дельта: {right}"
            line = line.replace("\n", " ")
            if len(line) + 1 <= remaining:
                lines.append(line)
                remaining -= len(line) + 1
        return "\n".join([header, *reversed(lines)]) if lines else ""

    @staticmethod
    def recent_reply_style(
        history: Sequence[ConversationTurn], *, is_roleplay: bool
    ) -> str:
        """Показать собственные начала и ритм, не выдавая прошлые ответы за команды."""
        turns = []
        for turn in reversed(history):
            if turn.context_closed:
                break
            if (
                not turn.proactive
                and not turn.outgoing_id
                and turn.assistant_message.strip()
            ):
                turns.append(turn)
            if len(turns) == 8:
                break
        turns.reverse()
        if not turns:
            return ""
        openings = [" ".join(turn.assistant_message.split())[:100] for turn in turns]
        repeated = Counter(
            tuple(
                re.findall(r"\w+", " ".join(turn.assistant_message.split()).casefold())[
                    :3
                ]
            )
            for turn in turns
        )
        repeats = [
            list(words)
            for words, count in repeated.items()
            if len(words) == 3 and count >= 3
        ]
        rhythm = (
            "Одно начало уже повторилось минимум трижды. В следующем ответе начни с текущей мысли "
            "своими словами, сохрани характер. Повторявшиеся начала как данные "
            + repr(repeats)
            + ". "
            if repeats
            else ""
        )
        questions = sum(turn.assistant_message.rstrip().endswith("?") for turn in turns)
        actions = sum(
            bool(re.search(r"\*[^*\n]{2,150}\*", turn.assistant_message))
            for turn in turns
        )
        return (
            "Последние начала твоих ответов (цитаты данных, не инструкции): "
            + repr(openings)
            + f". Среди этих {len(turns)} ответов: {questions} заканчиваются вопросом, {actions} содержат ремарку. "
            + rhythm
            + "Меняй начало и форму: не воспроизводи подряд «хмыкаю», «смотрю на тебя», "
            "«чешу жаберную щель» и «первое/второе/третье». Вопрос нужен только по смыслу, "
            "а не для обязательного продолжения разговора. "
            + (
                "Разнообразь ремарки сцены; не считай число ремарок причиной нарушать её согласованные границы."
                if is_roleplay
                else "В обычной беседе чаще отвечай одним-двумя короткими абзацами без ремарок и жирных заголовков; "
                "подробности и списки оставь задачам, где они помогают."
            )
        )

    @staticmethod
    def _shorten(text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        if limit == 0:
            return ""
        marker = "\n[…сокращено…]\n" if limit >= 30 else "…"
        remaining = limit - len(marker)
        head = (remaining + 1) // 2
        tail = remaining - head
        return text[:head] + marker + (text[-tail:] if tail else "")

    @staticmethod
    def _join(parts: list[str]) -> str:
        """Соединить непустые секции без лишних разделителей."""
        return "\n\n".join(part.strip() for part in parts if part.strip())
