"""Локальное сравнение коротких реплик без отдельного архива переписки."""

import asyncio
import hashlib
import logging
import os
import re
from collections import OrderedDict
from importlib import import_module
from pathlib import Path
from threading import Lock

import numpy as np
from numpy.typing import NDArray

from protogen_delta.core.memory_search import memory_terms

logger = logging.getLogger(__name__)
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
MODEL = "onnx/model_qint8_avx512_vnni.onnx"
FILES = {
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    MODEL: "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88",
}
type Vector = NDArray[np.float32]


def filename(remote: str) -> str:
    return "model.onnx" if remote == MODEL else remote


def verified(path: Path, expected: str) -> bool:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


_REQUEST = re.compile(
    r"\b(?:нуж(?:ен|на|но|ны)|посоветуй|порекомендуй|подбери|придумай|составь|подскажи|"
    r"найди|покажи|какие есть|есть идеи|как (?:сделать|приготовить|выбрать|настроить))\b",
    re.I,
)
_RECALL = re.compile(
    r"\b(?:помнишь|напомни|вспомни\w*|обсуждали|говорили|раньше|тогда|прошл\w*|"
    r"любим\w*|нрави\w*|мо[ийяеё]|наши?|у меня|у нас)\b",
    re.I,
)


def eligible_query(text: str) -> bool:
    return (
        12 <= len(text) <= 400
        and (not _REQUEST.search(text) or bool(_RECALL.search(text)))
        and len([t for t in memory_terms(text) if len(t) >= 3]) >= 2
        and not re.search(
            r"\b(?:забудь|не вспоминай|не надо вспоминать|удали|ты ошибся|ты перепутал|"
            r"я больше не|на самом деле я|просто выслушай|как дела|чем занимаешься)\b",
            text,
            re.I,
        )
    )


class _Encoder:
    def __init__(self, path: Path) -> None:
        for name, digest in FILES.items():
            if not verified(path / filename(name), digest):
                raise ValueError("Повреждена модель памяти")
        ort = import_module("onnxruntime")
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(path / filename(MODEL)), options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = import_module("tokenizers").Tokenizer.from_file(
            str(path / "tokenizer.json")
        )
        self.tokenizer.enable_truncation(max_length=96)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")

    def encode(self, texts: list[str]) -> Vector:
        # Симметричное сравнение реплик E5, один префикс с обеих сторон.
        batch = self.tokenizer.encode_batch(["query: " + text for text in texts])
        mask = np.asarray([item.attention_mask for item in batch], dtype=np.int64)
        states = self.session.run(
            None,
            {
                "input_ids": np.asarray([item.ids for item in batch], dtype=np.int64),
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(mask),
            },
        )[0]
        pooled = np.sum(states * mask[..., None].astype(np.float32), axis=1)
        return np.asarray(
            pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9),
            dtype=np.float32,
        )


class SemanticMemory:
    """Сравнивать только текущую выборку владельца, кешировать без исходных текстов."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._encoder: _Encoder | None = None
        self._lock = Lock()
        self._cache: OrderedDict[tuple[int, bytes], Vector] = OrderedDict()
        self._disabled = False

    @classmethod
    def installed(cls) -> SemanticMemory | None:
        home = os.getenv("HF_HOME")
        if not home:
            return None
        path = Path(home) / "delta-e5-v1"
        if not all((path / filename(name)).is_file() for name in FILES):
            return None
        # Разбор токенизатора удерживает GIL. Завершаем его до начала приёма сообщений.
        instance = cls(path)
        try:
            instance._encoder = _Encoder(path)
        except Exception:
            logger.warning(
                "Не удалось загрузить локальную модель памяти, сохранён поиск по словам"
            )
            return None
        logger.info("Локальная модель смысловой памяти загружена")
        return instance

    async def forget(self, owner: int) -> None:
        def drop() -> None:
            with self._lock:
                for key in list(self._cache):
                    if key[0] == owner:
                        del self._cache[key]

        await asyncio.to_thread(drop)

    async def best(self, owner: int, query: str, documents: list[str]) -> int | None:
        if (
            self._disabled
            or not documents
            or not eligible_query(query)
            or self._lock.locked()
        ):
            return None
        try:
            async with asyncio.timeout(1.5):
                return await asyncio.to_thread(self._best, owner, query, documents)
        except TimeoutError:
            return None
        except Exception:
            self._disabled = True
            logger.warning(
                "Смысловая память недоступна до перезапуска, сохранён поиск по словам"
            )
            return None

    def _best(self, owner: int, query: str, documents: list[str]) -> int | None:
        if not self._lock.acquire(blocking=False):
            return None
        try:
            if self._encoder is None:
                self._encoder = _Encoder(self.path)
            keys = [
                (owner, hashlib.sha256(text.encode()).digest()) for text in documents
            ]
            missing = [i for i, k in enumerate(keys) if k not in self._cache]
            for k in keys:
                if k in self._cache:
                    self._cache.move_to_end(k)
            for start in range(0, len(missing), 8):
                end = start + 8
                indexes = missing[start:end]
                vectors = self._encoder.encode([documents[i] for i in indexes])
                for i, vector in zip(indexes, vectors, strict=True):
                    self._cache[keys[i]] = vector.copy()
            while len(self._cache) > 512:
                self._cache.popitem(last=False)
            query_vector = self._encoder.encode([query])[0]
            scores = np.stack([self._cache[key] for key in keys]) @ query_vector
            best = int(scores.argmax())
            # При единственном кандидате нет второго результата для сравнения.
            if len(scores) == 1:
                return best if scores[best] >= 0.89 else None
            second = np.partition(scores, -2)[-2]
            if scores[best] >= 0.835 and scores[best] - second >= 0.03:
                return best
            return None
        finally:
            self._lock.release()
