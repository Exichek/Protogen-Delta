"""Сборка запроса из контекста и настроек диалога."""

from collections.abc import Sequence

from protogen_delta.core.user_state import ContentMode
from protogen_delta.services.fetishes import FetishRole
from protogen_delta.services.insults import InsultType
from protogen_delta.services.prompt_assembly import PromptAssembly
from protogen_delta.services.prompt_composer import PromptComposer
from protogen_delta.services.reply_models import ResponseEngineConfig
from protogen_delta.services.visual_reply_context import VISUAL_PRECISION


class ReplyPrompts:
    """Собрать блоки запроса и ограничить их размер."""

    _config: ResponseEngineConfig
    _prompt_composer: PromptComposer

    def _build_prompt(
        self,
        user_message: str,
        has_images: bool,
        is_rp: bool,
        fetishes: list[str],
        current_fetishes: list[str],
        role: FetishRole,
        mood: str,
        insult_type: InsultType,
        state_context: list[str],
        memory_context: list[str],
        fact_context: list[str] | None = None,
        trusted_input_context: str | None = None,
        content_mode: ContentMode = "unselected",
        scene_context: Sequence[str] = (),
        adult_context: bool = False,
        female_configuration: bool = False,
        technical_context: bool = False,
        capability_overview: bool = False,
        turn_context: str = "",
        grounding_context: str = "",
        allow_profanity: bool = False,
    ) -> str:
        """Вернуть прежний текст, собранный из именованных блоков."""
        return self._assemble_prompt(
            user_message=user_message,
            has_images=has_images,
            is_rp=is_rp,
            fetishes=fetishes,
            current_fetishes=current_fetishes,
            role=role,
            mood=mood,
            insult_type=insult_type,
            state_context=state_context,
            memory_context=memory_context,
            fact_context=fact_context,
            trusted_input_context=trusted_input_context,
            content_mode=content_mode,
            scene_context=scene_context,
            adult_context=adult_context,
            female_configuration=female_configuration,
            technical_context=technical_context,
            capability_overview=capability_overview,
            turn_context=turn_context,
            grounding_context=grounding_context,
            allow_profanity=allow_profanity,
        ).render()

    def _assemble_prompt(
        self,
        user_message: str,
        has_images: bool,
        is_rp: bool,
        fetishes: list[str],
        current_fetishes: list[str],
        role: FetishRole,
        mood: str,
        insult_type: InsultType,
        state_context: list[str],
        memory_context: list[str],
        fact_context: list[str] | None = None,
        trusted_input_context: str | None = None,
        content_mode: ContentMode = "unselected",
        scene_context: Sequence[str] = (),
        adult_context: bool = False,
        female_configuration: bool = False,
        technical_context: bool = False,
        capability_overview: bool = False,
        turn_context: str = "",
        grounding_context: str = "",
        allow_profanity: bool = False,
    ) -> PromptAssembly:
        """Собрать системный промпт и динамический контекст сообщения."""
        prompt = self._prompt_composer.assemble(
            user_message,
            is_roleplay=is_rp,
            has_images=has_images,
            has_custom_appearance=any(
                line.startswith("Текущий облик Дельты")
                for line in (*state_context, *scene_context)
            ),
            adult_context=adult_context,
            female_configuration=female_configuration,
            technical_context=technical_context,
        )
        if self._config.capabilities_context:
            prompt = prompt.append(
                "capabilities",
                "\n\n## Возможности приложения\n" + self._config.capabilities_context,
            )
        if (
            content_mode == "adult"
            and not is_rp
            and self._config.adult_conversation_prompt
        ):
            prompt = prompt.append(
                "adult_conversation",
                "\n\n## Разговорный стиль\n" + self._config.adult_conversation_prompt,
            )

        examples = self._prompt_composer.examples(is_roleplay=is_rp)
        if examples and self._prompt_composer.example_contract == "isolated":
            prompt = prompt.append("examples", "\n\n" + examples)

        state_lines = self._limit_context(
            state_context, self._config.dynamic_state_chars
        )
        memory_lines = self._limit_context(memory_context, self._config.memory_chars)
        fact_lines = self._limit_context(fact_context or [], self._config.profile_chars)
        context_lines = [*state_lines, *memory_lines, *fact_lines]
        source_lines = len(context_lines)

        # Визуальная проверка не должна вытеснять из истории факт
        # завершения RP или правила реакции на стикер.
        if has_images:
            context_lines.append(VISUAL_PRECISION)

        if insult_type == "direct":
            context_lines.append(
                "Пользователь явно и всерьёз оскорбляет Дельту напрямую. "
                "Учитывай это как конфликтный контекст. "
                "Дельта может ответить раздражённо, жёстко или саркастично "
                "в соответствии со своей личностью и текущей ситуацией, "
                "но не должен автоматически переходить к максимальной агрессии."
            )
        elif insult_type == "question":
            context_lines.append(
                "Пользователь сформулировал явное оскорбление Дельты как вопрос. "
                "Это конфликтный контекст, а не нейтральный вопрос. "
                "Отвечай естественно в характере Дельты с учётом истории разговора, "
                "без заранее заготовленной реакции и автоматической эскалации."
            )
        elif insult_type == "general":
            context_lines.append(
                "Сообщение содержит агрессию или оскорбление, "
                "направленное не на Дельту. "
                "Не воспринимай его как нападение на себя; "
                "реагируй на смысл и контекст сообщения."
            )

        if mood == "sweet":
            context_lines.append(
                "Сообщение вызывает у Дельты тёплую эмоциональную реакцию. "
                "Позволь ей естественно проявиться в ответе, "
                "не превращая каждую тёплую реплику в чрезмерную ласковость."
            )
        elif mood == "horny" and content_mode == "adult":
            context_lines.append(
                "Сообщение имеет явно сексуальный или возбуждающий контекст. "
                "Учитывай это естественно и соразмерно уже установленной "
                "интимности, без обязательной дальнейшей эскалации."
            )
        elif mood == "angry":
            context_lines.append(
                "Сообщение вызывает у Дельты раздражение или злость. "
                "Реакция должна соответствовать реальной силе конфликта "
                "и не переходить мгновенно к максимальной агрессии."
            )
        elif mood == "playful":
            context_lines.append(
                "Сообщение задаёт явно игривый или шуточный тон. "
                "Дельта может естественно поддержать эту манеру общения."
            )

        if is_rp and fetishes:
            names = [
                self._config.fetish_names.get(
                    fetish,
                    fetish,
                )
                for fetish in fetishes
            ]

            context_lines.append(
                "В текущей RP-сцене пользователь уже явно ввёл следующие "
                f"интимные мотивы: {', '.join(names)}. Сохраняй их как направление "
                "сцены между сообщениями. По мере роста возбуждения делай именно "
                "эти мотивы заметнее и интенсивнее, но не пытайся использовать их "
                "все в каждом ходе. Не вводи произвольные фетиши из справочника. "
                "Исключение — предпочтения текущего облика Дельты, "
                "если они отдельно переданы в RP-контексте: Дельта может "
                "самостоятельно предлагать их в подходящий момент, "
                "учитывая согласие и границы персонажей. "
                "Этот список означает только "
                "ранее введённые мотивы, а не бессрочное согласие: свежая просьба "
                "остановить, ослабить или изменить конкретный элемент всегда важнее."
            )
            if len(fetishes) > 1:
                context_lines.append(
                    "В сцене сочетаются несколько мотивов. Объединяй совместимые "
                    "элементы естественно внутри одного действия, а не отыгрывай "
                    "каждую категорию отдельным пунктом. Если мотивы или прежнее "
                    "направление конфликтуют, приоритет у свежего сообщения "
                    "пользователя и уже согласованной динамики."
                )
            if allow_profanity and {"humiliation", "dirtytalk"} & set(fetishes):
                context_lines.append(
                    "Пользователь явно выбрал унижение или грязные разговоры. "
                    "Если текущая реплика просит начать или усилить эту динамику, "
                    "не отвечай мягкими эвфемизмами и не проводи повторный допрос. "
                    "Используй уместный мат, прямые оскорбления и пошлую лексику "
                    "сразу в рамках уже согласованной взрослой сцены. Сохраняй "
                    "стоп-слово и явно заданные границы, но не повторяй их в каждом ходе."
                )

        if is_rp and current_fetishes:
            context_lines.append(
                "Текущее сообщение вводит или подтверждает часть этих мотивов; "
                "реагируй прежде всего на него, сохраняя согласованную роль и границы."
            )

        if is_rp and role == "active":
            context_lines.append(
                "По направлению действия пользователь просит Дельту "
                "совершить действие над пользователем."
            )
        elif is_rp and role == "passive":
            context_lines.append(
                "По направлению действия пользователь описывает действие, "
                "которое совершает над Дельтой."
            )

        if context_lines:
            prompt = prompt.append(
                "current_context", "\n\n## Контекст текущего сообщения\n\n"
            )
            has_lines = False
            for name, lines in (
                ("state", state_lines),
                ("memory", memory_lines),
                ("facts", fact_lines),
                ("interaction_rules", context_lines[source_lines:]),
            ):
                if lines:
                    prompt = prompt.append(
                        name, ("\n" if has_lines else "") + "\n".join(lines)
                    )
                    has_lines = True
        if is_rp and scene_context:
            prompt = prompt.append(
                "scene_context",
                "\n\n## Текущие персонажи и последовательность сцены\n"
                + "\n".join(scene_context),
            )
        if trusted_input_context:
            # Подтверждённые факты приложения не должны выпадать из-за объёма
            # истории, памяти или текущего облика. Блок заполняется обработчиком,
            # а не текстом пользователя или документа.
            prompt = prompt.append(
                "application_facts",
                "\n\n## Подтверждённые сведения приложения для этого ответа\n\n"
                + trusted_input_context
                + "\nЭти текущие сведения приоритетнее прежних ответов о возможностях "
                "и ограничениях. Если раньше ты утверждал обратное, это была ошибка: "
                "не повторяй её и не выдавай ограничение языковой модели за "
                "ограничение всего приложения.",
            )
        if examples and self._prompt_composer.example_contract in {
            "legacy",
            "guidance",
        }:
            prompt = prompt.append("examples", "\n\n" + examples)
        if capability_overview:
            prompt = prompt.append(
                "capability_overview",
                "\n\n## Обзор возможностей для текущего вопроса\n"
                + self._config.capabilities_overview_context,
            )
        if turn_context:
            prompt = prompt.append("turn_contract", "\n\n" + turn_context)
        if grounding_context:
            prompt = prompt.append("conversation_grounding", "\n\n" + grounding_context)
        return prompt

    @staticmethod
    def _limit_context(lines: list[str], char_limit: int) -> list[str]:
        """Оставить наиболее свежие динамические строки в заданном бюджете."""
        if char_limit <= 0:
            return []
        kept: list[str] = []
        used = 0
        for line in reversed(lines):
            clean = line.strip()
            if not clean:
                continue
            remaining = char_limit - used
            if remaining <= 0:
                break
            if kept and len(clean) > remaining:
                continue
            kept.append(clean[:remaining])
            used += min(len(clean), remaining)
        kept.reverse()
        return kept
