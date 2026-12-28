"""Короткие отпечатки доставленных инициатив для проверки повторов."""

import hashlib
import re

from protogen_delta.core.memory_search import memory_terms

RETENTION = 30 * 86400
MAX_SENT = 5


def initiative_signature(text: str) -> tuple[str, list[str]]:
    normalized = " ".join(re.findall(r"\w+", text.casefold()))[:2000]
    fingerprint = hashlib.sha256(normalized.encode()).hexdigest()
    terms = list(memory_terms(text))[:64]
    tokens = [hashlib.sha256(word.encode()).hexdigest()[:24] for word in terms]
    return fingerprint, tokens


def similar_signature(
    fingerprint: str, tokens: list[str], prior: str, prior_tokens: list[str]
) -> bool:
    if fingerprint == prior:
        return True
    left, right = set(tokens), set(prior_tokens)
    shared = len(left & right)
    return bool(shared >= 2 and shared / max(1, len(left | right)) >= 0.7)
