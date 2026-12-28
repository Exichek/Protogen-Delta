"""Воспроизводимые сценарии поведения; по умолчанию без сети и платных вызовов."""

import argparse
import asyncio
import hashlib
import json
import os
import re
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from dotenv import dotenv_values

from protogen_delta.config.prompt_loader import PROMPTS_DIR
from protogen_delta.config.settings import Settings
from protogen_delta.core.conversation_tone import calm_face
from protogen_delta.core.emotional_memory import EMOTION_LABELS
from protogen_delta.core.reply_outcome import reply_error
from protogen_delta.core.sender import Sender, current_sender
from protogen_delta.core.state import BotState
from protogen_delta.core.user_state import ConversationTurn, UserState, UserStateStore
from protogen_delta.repositories.delta_notes import DeltaNotesRepository
from protogen_delta.repositories.dialogue_archive import (
    DialogueArchiveRepository,
    DialogueMessage,
)
from protogen_delta.repositories.initiative_followups import (
    InitiativeFollowupsRepository,
)
from protogen_delta.repositories.memories import MemoriesRepository
from protogen_delta.repositories.user_state import UserStateRepository
from protogen_delta.services.delta_notes import DeltaNotesService
from protogen_delta.services.dialogue_archive import DialogueArchiveService
from protogen_delta.services.evaluation import EvaluationService
from protogen_delta.services.fetishes import FetishRoleClassifier
from protogen_delta.services.insults import InsultClassifier
from protogen_delta.services.interaction_classification import InteractionClassifier
from protogen_delta.services.memory import MemoryService
from protogen_delta.services.mood import MoodClassifier
from protogen_delta.services.prompt_assembly import BlockMeasure
from protogen_delta.services.prompt_composer import ExampleContract
from protogen_delta.services.release_journal import ReleaseJournal
from protogen_delta.services.response_configuration import (
    load_example_guidance,
    load_response_configuration,
)
from protogen_delta.services.response_engine import ResponseEngine

CASES_PATH = Path(__file__).with_name("behavior_cases.json")
_STATE_EPOCH = 1792022400.0
_INITIAL_FIELDS = {
    "content_mode",
    "roleplay_active",
    "roleplay_configuration",
    "roleplay_stopword",
    "delta_appearance",
    "proactive",
    "emotions",
    "episodes",
    "release_journal",
    "resolved_note",
    "warmup",
    "relationship",
}
_EMOTIONS = {"joy", "curiosity", "sadness", "anxiety", "confidence", "tiredness"}
_STEP_FIELDS = {
    "message",
    "pause_seconds",
    "restart",
    "required",
    "forbidden",
    "prompt_required",
    "prompt_forbidden",
    "expected_rp",
    "max_chars",
    "forwarded",
    "attachment_text",
    "expected_model_calls",
    "expected_restricted",
}


class MeasuredResponseEngine(ResponseEngine):
    """Собирать только карту блоков; рабочий движок её не сохраняет и не логирует."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Хранить измерения только в отдельном экземпляре оценочного сценария."""
        super().__init__(*args, **kwargs)
        self.assemblies: list[list[BlockMeasure]] = []

    def _build_prompt(self, *args: Any, **kwargs: Any) -> str:
        """Измерить ту же сборку, которую обычный движок отправляет модели."""
        assembly = self._assemble_prompt(*args, **kwargs)
        self.assemblies.append(assembly.describe())
        return assembly.render()


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    """Проверить весь набор до создания клиента или первого запроса."""
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("Нужен непустой список сценариев")
    ids: set[str] = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) - {
            "id",
            "category",
            "criteria",
            "initial",
            "steps",
        }:
            raise ValueError("Неизвестные поля сценария")
        for field in ("id", "category"):
            if not isinstance(case.get(field), str) or not case[field].strip():
                raise ValueError("Нужно строковое поле " + field)
        if case["id"] in ids:
            raise ValueError("Повтор ID сценария: " + case["id"])
        ids.add(case["id"])
        criteria = case.get("criteria")
        if (
            not isinstance(criteria, list)
            or not criteria
            or not all(isinstance(item, str) and item.strip() for item in criteria)
        ):
            raise ValueError("Нужны критерии ручной оценки")
        initial = case.get("initial", {})
        if not isinstance(initial, dict) or set(initial) - _INITIAL_FIELDS:
            raise ValueError("Неизвестные поля начального состояния")
        if initial.get("content_mode", "soft") not in ("soft", "adult"):
            raise ValueError("Неверный возрастной режим")
        if initial.get("roleplay_configuration", "male") not in ("male", "female"):
            raise ValueError("Неверная конфигурация сцены")
        if type(initial.get("roleplay_active", False)) is not bool:
            raise ValueError("roleplay_active должен быть boolean")
        for field in ("roleplay_stopword", "delta_appearance", "proactive"):
            if field in initial and not isinstance(initial[field], str):
                raise ValueError("Нужно строковое начальное состояние")
        if type(initial.get("release_journal", False)) is not bool:
            raise ValueError("Для журнала нужен логический флаг")
        if "resolved_note" in initial and (
            not isinstance(initial["resolved_note"], str)
            or not 1 <= len(initial["resolved_note"].strip()) <= 400
        ):
            raise ValueError("Нужен короткий текст закрытой заметки")
        warmup = initial.get("warmup", [])
        if (
            not isinstance(warmup, list)
            or len(warmup) > 100
            or any(
                not isinstance(item, str) or not 1 <= len(item) <= 400
                for item in warmup
            )
        ):
            raise ValueError("Нужны до 100 коротких реплик бесплатной предыстории")
        episodes = initial.get("episodes", [])
        if (
            not isinstance(episodes, list)
            or len(episodes) > 32
            or any(
                not isinstance(item, str) or not 1 <= len(item) <= 400
                for item in episodes
            )
        ):
            raise ValueError("Нужны до 32 коротких синтетических эпизодов")
        relationship = initial.get("relationship", {})
        if (
            not isinstance(relationship, dict)
            or set(relationship) - {"trust", "affection", "familiarity", "resentment"}
            or any(
                type(value) not in {int, float} or not 0 <= value <= 1
                for value in relationship.values()
            )
        ):
            raise ValueError("Некорректное начальное отношение")
        emotions = initial.get("emotions", {})
        if (
            not isinstance(emotions, dict)
            or set(emotions) - _EMOTIONS
            or any(
                type(value) not in {int, float} or not 0 <= value <= 1
                for value in emotions.values()
            )
        ):
            raise ValueError("Некорректный эмоциональный фон")
        steps = case.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ValueError("В сценарии нужны ходы")
        for step in steps:
            if not isinstance(step, dict) or set(step) - _STEP_FIELDS:
                raise ValueError("Неизвестные поля хода")
            if not isinstance(step.get("message"), str) or not step["message"].strip():
                raise ValueError("У хода нет сообщения")
            if (
                type(step.get("restart", False)) is not bool
                or type(step.get("pause_seconds", 0)) is not int
                or not 0 <= step.get("pause_seconds", 0) <= 30 * 86400
            ):
                raise ValueError("Неверная пауза или признак перезапуска")
            for field in (
                "required",
                "forbidden",
                "prompt_required",
                "prompt_forbidden",
            ):
                patterns = step.get(field, [])
                if not isinstance(patterns, list) or not all(
                    isinstance(pattern, str) and pattern for pattern in patterns
                ):
                    raise ValueError("Ожидается список регулярных выражений")
                for pattern in patterns:
                    re.compile(pattern, re.I)
            if (
                type(step.get("max_chars", 16000)) is not int
                or not 1 <= step.get("max_chars", 16000) <= 16000
            ):
                raise ValueError("Неверное ограничение длины ответа")
            for field in ("expected_rp", "forwarded", "expected_restricted"):
                if field in step and type(step[field]) is not bool:
                    raise ValueError(field + " должен быть boolean")
            if "expected_model_calls" in step and (
                type(step["expected_model_calls"]) is not int
                or not 0 <= step["expected_model_calls"] <= 10
            ):
                raise ValueError("Неверное ожидаемое число запросов")
            if "attachment_text" in step and not isinstance(
                step["attachment_text"], str
            ):
                raise ValueError("Вложение должно быть текстом")
    return cases


def prompt_inventory(root: Path = PROMPTS_DIR) -> dict[str, Any]:
    """Опознать версию всех TXT без пользовательской истории и секретов."""
    files = {
        path.relative_to(root)
        .as_posix(): hashlib.sha256(path.read_text(encoding="utf-8").strip().encode())
        .hexdigest()
        for path in sorted(root.rglob("*.txt"))
    }
    revision = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"revision": revision, "files": files}


def check_patterns(text: str, required: list[str], forbidden: list[str]) -> list[str]:
    """Проверить узкие наблюдаемые требования, без оценки естественности речи."""
    return [
        "Нет совпадения: " + p for p in required if not re.search(p, text, re.I)
    ] + ["Запрещённое совпадение: " + p for p in forbidden if re.search(p, text, re.I)]


def prepare_state(state: UserState, initial: dict[str, Any]) -> None:
    """Установить только синтетическое состояние отдельного сценария."""
    state.content_mode = initial.get("content_mode", "soft")
    state.roleplay_active = initial.get("roleplay_active", False)
    state.roleplay_configuration = initial.get("roleplay_configuration", "male")
    state.roleplay_stopword = initial.get("roleplay_stopword", "стоп")
    state.delta_appearance = initial.get("delta_appearance", "")
    state.emotions.memory.adjust(**initial.get("emotions", {}))
    state.relationship.adjust(**initial.get("relationship", {}))
    if initial.get("proactive"):
        state.history.append(ConversationTurn("", initial["proactive"], proactive=True))


async def evaluate(
    cases: list[dict[str, Any]],
    service: EvaluationService,
    settings: Settings,
    *,
    output: Path,
    prompt_contract: Literal["legacy", "single"] = "single",
    example_contract: ExampleContract = "legacy",
    stop_on_error: bool = False,
    prompts_dir: Path | None = None,
) -> dict[str, Any]:
    """Прогнать общую сборку без Telegram, рабочих баз и внешних инструментов."""
    root = prompts_dir or PROMPTS_DIR

    def prompt(name: str) -> str:
        filename = name if name.endswith(".txt") else name + ".txt"
        return (root / filename).read_text(encoding="utf-8").strip()

    config = load_response_configuration(
        settings, fetish_triggers={}, fetish_names={}, loader=prompt
    )
    # Оценка речи не должна обещать неподключённые в стенде функции рабочего бота.
    config = replace(
        config,
        capabilities_context=(
            "Это изолированный оценочный диалог Дельты. Внешние инструменты, поиск, "
            "чтение репозиториев и постоянный профиль не подключены. "
            f"Настроенное имя модели запросов: {settings.llm_model!r}. "
            "Эти ограничения относятся к этому стенду, а не ко всем установкам Дельты."
        ),
        capabilities_overview_context="",
        implementation_context="",
    )
    report: dict[str, Any] = {
        "mode": "model" if service.trace["run_model"] else "preview",
        "model": settings.llm_model,
        "prompt_contract": prompt_contract,
        "example_contract": example_contract,
        "history_scope": (
            "synthetic_scenario_ram_and_temporary_sqlite"
            if any(
                case.get("initial", {}).get("episodes")
                or case.get("initial", {}).get("warmup")
                or case.get("initial", {}).get("resolved_note")
                or case.get("initial", {}).get("release_journal")
                or any(
                    step.get("restart") or step.get("pause_seconds")
                    for step in case["steps"]
                )
                for case in cases
            )
            else "synthetic_scenario_ram"
        ),
        "state_clock": {"kind": "synthetic", "epoch": _STATE_EPOCH, "step_seconds": 60},
        "warmup_mode": "preview_without_network",
        "prompts": prompt_inventory(root),
        "cases_sha256": hashlib.sha256(
            json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest(),
        "limitations": [
            "Предпросмотр проверяет сборку с нейтральным классификатором; качество речи не измеряется.",
            "Реальный прогон оценивает ответы в изолированном движке, без Telegram и внешних инструментов.",
            "Регулярные выражения не заменяют ручную оценку смысла и естественности.",
        ],
        "results": [],
    }
    output.parent.mkdir(parents=True, exist_ok=True)

    def save() -> None:
        """Сохранять завершённые ходы, даже если следующий запрос завершится ошибкой."""
        report["calls"] = len(service.trace["requests"])
        report["budget_exceeded"] = service.trace["budget_exceeded"]
        output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    temporary = TemporaryDirectory(prefix="delta-evaluation-")
    try:
        for case_index, case in enumerate(cases):
            elapsed = [0.0]
            data = Path(temporary.name) / str(case_index)
            timeline = bool(
                case.get("initial", {}).get("warmup")
                or any(
                    step.get("restart") or step.get("pause_seconds")
                    for step in case["steps"]
                )
            )

            def make_states() -> UserStateStore:
                return UserStateStore(
                    clock=lambda: elapsed[0],
                    wall_clock=lambda: _STATE_EPOCH + elapsed[0],
                    persistence=UserStateRepository(data) if timeline else None,
                )

            states = make_states()
            if timeline:
                async with states.use(1) as owner:
                    prepare_state(owner, case.get("initial", {}))
            else:
                prepare_state(states.get(1), case.get("initial", {}))

            initial = case.get("initial", {})
            case_config = replace(
                config,
                capabilities_context=config.capabilities_context
                + (
                    " Доступен журнал сборки."
                    if initial.get("release_journal")
                    else " Журнал обновлений не подключён."
                ),
            )
            if note := initial.get("resolved_note"):
                notes = DeltaNotesRepository(data)
                await notes.save(
                    1,
                    "Старый план",
                    note,
                    "conversation",
                    "seed",
                    _STATE_EPOCH - 600,
                    await notes.generation(1),
                    kind="open_question",
                    status="resolved",
                    basis="Задача выполнена.",
                )

            def make_engine(
                active_service: EvaluationService,
            ) -> MeasuredResponseEngine:
                return MeasuredResponseEngine(
                    active_service,
                    InsultClassifier(active_service, prompt("insult_classification")),
                    MoodClassifier(active_service, prompt("mood_classification")),
                    FetishRoleClassifier(
                        active_service, prompt("fetish_role_classification")
                    ),
                    BotState(),
                    states,
                    case_config,
                    release_journal=(
                        ReleaseJournal(
                            data,
                            frozenset({1}),
                            clock=lambda: _STATE_EPOCH + elapsed[0],
                        )
                        if initial.get("release_journal")
                        else None
                    ),
                    delta_notes=(
                        DeltaNotesService(
                            DeltaNotesRepository(data),
                            clock=lambda: _STATE_EPOCH + elapsed[0],
                        )
                        if initial.get("resolved_note")
                        else None
                    ),
                    example_contract=example_contract,
                    example_guidance=(
                        load_example_guidance(loader=prompt)
                        if example_contract == "guidance"
                        else None
                    ),
                    interaction_classifier=InteractionClassifier(
                        active_service,
                        prompt("mood_classification"),
                        prompt("insult_classification"),
                        favorite_prompt=prompt("favorite_selection"),
                        prompt_contract=prompt_contract,
                    ),
                )

            engine = make_engine(service)
            if timeline or case.get("initial", {}).get("episodes"):
                data = Path(temporary.name) / str(case_index)
                memories = MemoriesRepository(data)
                archive = DialogueArchiveRepository(data)
                for episode_index, text in enumerate(
                    case.get("initial", {}).get("episodes", [])
                ):
                    stamp = _STATE_EPOCH - 600 + episode_index
                    await memories.remember(1, "topic", text, stamp, ordinary=True)
                    await archive.save(
                        1, DialogueMessage(f"seed:{episode_index}", "user", text, stamp)
                    )
                engine._memory = MemoryService(
                    memories,
                    followups=InitiativeFollowupsRepository(data),
                    clock=lambda: _STATE_EPOCH + elapsed[0],
                    dialogue_archive=DialogueArchiveService(
                        archive, frozenset({1}), data
                    ),
                )
            warmup = case.get("initial", {}).get("warmup", [])
            if warmup:
                preview_service = EvaluationService(
                    run_model=False,
                    max_calls=300,
                    api_key="preview-no-network",
                    model=settings.llm_model,
                    base_url=settings.llm_base_url,
                )
                preview_engine = make_engine(preview_service)
                preview_engine._memory = engine._memory
                try:
                    for seed_index, message in enumerate(warmup):
                        answer = await preview_engine.respond(1, message)
                        if engine._memory and engine._memory.dialogue_archive:
                            archive = engine._memory.dialogue_archive.repository
                            stamp = _STATE_EPOCH + elapsed[0]
                            await archive.save(
                                1,
                                DialogueMessage(
                                    f"warmup:{seed_index}:u", "user", message, stamp
                                ),
                            )
                            await archive.save(
                                1,
                                DialogueMessage(
                                    f"warmup:{seed_index}:a",
                                    "assistant",
                                    answer,
                                    stamp + 0.1,
                                ),
                            )
                        elapsed[0] += 60
                finally:
                    await preview_service.close()
            for index, step in enumerate(case["steps"], 1):
                if index > 1:
                    elapsed[0] += 60
                elapsed[0] += step.get("pause_seconds", 0)
                if step.get("restart"):
                    memory = engine._memory
                    states = make_states()
                    engine = make_engine(service)
                    engine._memory = memory
                engine.assemblies.clear()
                generation_failed = [False]

                async def capture_delivery(text: str) -> None:
                    """Подтвердить синтетический ответ и прочитать признак сбоя без Telegram."""
                    generation_failed[0] = reply_error.get()

                before = len(service.trace["requests"])
                token = current_sender.set(
                    Sender(1, forwarded=step.get("forwarded", False))
                )
                try:
                    reply = await engine.respond(
                        1,
                        step["message"],
                        deliver=capture_delivery,
                        attachment_text=step.get("attachment_text"),
                        attachment_name=(
                            "example.txt" if "attachment_text" in step else None
                        ),
                        # Хранилище фактов не подключено; обычный режим нужен
                        # для сохранения синтетических ходов в RAM-истории.
                        use_personal_facts=True,
                    )
                finally:
                    current_sender.reset(token)
                requests = service.trace["requests"][before:]
                errors = []
                if generation_failed[0]:
                    errors.append("Ответ модели не был сформирован")
                if any("error" in request for request in requests):
                    errors.append("Ошибка запроса API")
                if (
                    "expected_rp" in step
                    and states.get(1).roleplay_active != step["expected_rp"]
                ):
                    errors.append("Неожиданное состояние RP")
                if (
                    "expected_restricted" in step
                    and states.get(1).age_restricted != step["expected_restricted"]
                ):
                    errors.append("Неожиданное возрастное ограничение")
                if (
                    "expected_model_calls" in step
                    and len(requests) != step["expected_model_calls"]
                ):
                    errors.append("Неожиданное число запросов модели")
                if report["mode"] == "preview":
                    prompts = "\n\n".join(
                        request.get("preview_system", "")
                        for request in requests
                        if request["kind"] == "reply"
                    )
                    errors.extend(
                        check_patterns(
                            prompts,
                            step.get("prompt_required", []),
                            step.get("prompt_forbidden", []),
                        )
                    )
                else:
                    if not reply.strip() or len(reply) > step.get("max_chars", 16000):
                        errors.append("Пустой или слишком длинный ответ")
                    errors.extend(
                        check_patterns(
                            reply,
                            [
                                p.replace("{{model}}", re.escape(settings.llm_model))
                                for p in step.get("required", [])
                            ],
                            step.get("forbidden", []),
                        )
                    )
                report["results"].append(
                    {
                        "case": case["id"],
                        "category": case["category"],
                        "step": index,
                        "warmup_turns": len(warmup),
                        "elapsed_seconds": elapsed[0],
                        "restarted": step.get("restart", False),
                        "teasing_allowed": states.get(1).relationship.habits.teasing,
                        "calm_face": calm_face(states.get(1), 1, states.wall_clock()),
                        "levels": {
                            label: round(
                                100 * getattr(states.get(1).emotions.memory, key)
                            )
                            for key, label in EMOTION_LABELS.items()
                        },
                        "message": step["message"],
                        "reply": (
                            reply
                            if report["mode"] == "model" and not generation_failed[0]
                            else None
                        ),
                        "generation_error": generation_failed[0],
                        "checks": "passed" if not errors else "failed",
                        "errors": errors,
                        "quality_review": (
                            "pending"
                            if report["mode"] == "model" and not generation_failed[0]
                            else "not_run"
                        ),
                        "criteria": case["criteria"],
                        "prompt_assemblies": list(engine.assemblies),
                        "requests": [
                            {k: v for k, v in r.items() if k != "preview_system"}
                            for r in requests
                        ],
                        "style": (
                            {
                                "chars": len(reply),
                                "questions": reply.count("?"),
                                "ends_with_question": reply.rstrip().endswith("?"),
                                "actions": len(
                                    re.findall(r"(?<!\*)\*[^*\n]+\*(?!\*)", reply)
                                ),
                            }
                            if report["mode"] == "model" and not generation_failed[0]
                            else None
                        ),
                    }
                )
                save()
                if service.trace["budget_exceeded"] or (
                    stop_on_error
                    and (
                        generation_failed[0]
                        or any("error" in request for request in requests)
                    )
                ):
                    return report
    finally:
        try:
            save()
        finally:
            temporary.cleanup()
    return report


async def main() -> None:
    """По умолчанию проверить состав; модель требует отдельного явного флага."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-model", action="store_true")
    parser.add_argument("--prompts-dir", type=Path)
    parser.add_argument("--stop-on-error", action="store_true")
    credentials = parser.add_mutually_exclusive_group()
    credentials.add_argument("--env-file", type=Path)
    credentials.add_argument("--use-environment", action="store_true")
    parser.add_argument(
        "--prompt-contract", choices=("legacy", "single"), default="single"
    )
    parser.add_argument("--max-calls", type=int, default=200)
    parser.add_argument(
        "--example-contract",
        choices=("legacy", "isolated", "guidance"),
        default="legacy",
    )
    args = parser.parse_args()
    if not 1 <= args.max_calls <= 1000:
        parser.error("--max-calls должен быть от 1 до 1000")
    try:
        cases = load_cases(args.cases)
        unknown = set(args.case) - {case["id"] for case in cases}
        if unknown:
            raise ValueError("Неизвестные сценарии: " + ", ".join(sorted(unknown)))
        if args.case:
            cases = [case for case in cases if case["id"] in args.case]
    except (ValueError, OSError) as error:
        parser.error(str(error))
    env = dotenv_values(args.env_file) if args.run_model and args.env_file else {}
    if args.run_model and args.use_environment:
        env = {
            name: os.environ.get(name)
            for name in (
                "DEEPSEEK_API_KEY",
                "DEEPSEEK_MODEL",
                "DEEPSEEK_BASE_URL",
            )
        }
    if args.run_model and not env.get("DEEPSEEK_API_KEY"):
        parser.error(
            "Для --run-model нужен --env-file или --use-environment с DEEPSEEK_API_KEY"
        )
    settings = Settings(
        telegram_token="",
        deepseek_api_key="",
        art_chat_id=0,
        deepseek_model=env.get("DEEPSEEK_MODEL") or "deepseek-flash",
        deepseek_base_url=env.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com",
    )
    service = EvaluationService(
        run_model=args.run_model,
        max_calls=args.max_calls,
        api_key=env.get("DEEPSEEK_API_KEY") or "preview-no-network",
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        adaptive_thinking=True,
        disable_thinking=True,
    )
    try:
        report = await evaluate(
            cases,
            service,
            settings,
            output=args.output,
            prompt_contract=args.prompt_contract,
            example_contract=args.example_contract,
            prompts_dir=args.prompts_dir,
            stop_on_error=args.stop_on_error,
        )
    finally:
        await service.close()
    failed = sum(item["checks"] == "failed" for item in report["results"])
    print(
        json.dumps(
            {
                "mode": report["mode"],
                "turns": len(report["results"]),
                "failed": failed,
                "calls": report["calls"],
                "budget_exceeded": report["budget_exceeded"],
                "quality_review": "pending" if args.run_model else "not_run",
            },
            ensure_ascii=False,
        )
    )
    if failed or report["budget_exceeded"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
