"""Отличать содержимое публичной страницы от служебной заглушки."""

import re

_TITLE = re.compile(
    r"^(?:just a moment[.!… ]*|access denied|attention required[! ]*|unsupported browser)$",
    re.I,
)
_NOTICE = re.compile(
    r"your browser (?:seems to be |is )(?:outdated|too old|not supported)|"
    r"(?:outdated|unsupported) browser|browser.{0,30}out.of.date|"
    r"please[,. ]+(?:update your browser|enable javascript)|"
    r"checking your browser|verify (?:that )?you are human|"
    r"ваш браузер устарел|проверяем ваш браузер|подтвердите, что вы человек",
    re.I,
)


def page_is_placeholder(title: str, text: str) -> bool:
    """Не считать статью о JavaScript заглушкой из-за одного упоминания."""
    compact = " ".join(text.split())
    return bool(_TITLE.fullmatch(title.strip())) or (
        len(compact) < 4000 and bool(_NOTICE.search(compact[:1000]))
    )
