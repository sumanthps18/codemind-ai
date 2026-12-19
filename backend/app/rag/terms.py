"""Identifier-aware rewriting shared by lexical retrieval and local feature hashing."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_STOP = frozenset(
    [
        "a",
        "about",
        "all",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "between",
        "by",
        "can",
        "class",
        "code",
        "codebase",
        "could",
        "describe",
        "do",
        "does",
        "doing",
        "done",
        "each",
        "explain",
        "file",
        "files",
        "find",
        "for",
        "from",
        "function",
        "functions",
        "get",
        "give",
        "has",
        "have",
        "help",
        "here",
        "how",
        "implementation",
        "implemented",
        "implement",
        "implementing",
        "in",
        "into",
        "is",
        "it",
        "its",
        "line",
        "me",
        "method",
        "might",
        "my",
        "need",
        "of",
        "on",
        "or",
        "our",
        "project",
        "related",
        "repo",
        "repository",
        "return",
        "should",
        "show",
        "source",
        "tell",
        "that",
        "the",
        "their",
        "these",
        "they",
        "this",
        "to",
        "trace",
        "understand",
        "use",
        "used",
        "using",
        "what",
        "when",
        "where",
        "which",
        "why",
        "will",
        "with",
        "work",
        "works",
        "would",
        "you",
        "your",
    ]
)

# Expand intent terms only for retrieval. Never change the question sent to the model.
_FAMILIES = (
    "auth authenticate authentication authenticated login signin sign in session token jwt password oauth",
    "authorize authorization access permission permissions role scope guard",
    "endpoint endpoints route routes api router controller request http fetch fastapi express",
    "database db schema sql model models query session prisma sequelize sqlalchemy",
    "frontend client ui react component page view",
    "dependencies dependency imports import require package requirements",
    "test tests testing pytest spec unittest",
    "error exception errors traceback raise throw",
    "configuration config configure settings env",
)
_SYNONYMS = {
    word: family.split() for family in _FAMILIES for word in family.split() if word not in _STOP
}
_OVERVIEW = re.compile(
    r"\b(?:architectur\w*|overview|structure|entry\s*points?|tech\s*stack|high.level)\b"
    r"|\b(?:what|explain|describe|summari[sz]e)\b.*\b(?:project|repo(?:sitory)?|codebase)\b(?: do)?[.?! ]*$",
    re.IGNORECASE,
)
_ENTRY = [
    "main",
    "app",
    "index",
    "readme",
    "package",
    "requirements",
    "server",
    "manage",
    "setup",
    "config",
    "start",
]


def tokens(text: str) -> list[str]:
    result = []
    for word in _WORD.findall(text):
        if len(word) < 2 or len(word) > 100:
            continue
        result.append(word.casefold())
        parts = _CAMEL.split(word)
        if len(parts) > 1:
            result.extend(part.casefold() for part in parts if len(part) > 1)
    return result


@dataclass(frozen=True)
class Query:
    text: str
    terms: tuple[str, ...]
    expanded: tuple[str, ...]
    overview: bool


def rewrite(text: str, previous: str | None = None) -> Query:
    """Resolve short follow-ups conservatively and bound the vocabulary of noisy logs."""
    if previous and re.search(
        r"\b(?:that|this|those|these|it|they|same|there|them)\b", text, re.IGNORECASE
    ):
        text = text + "\n" + previous[:500]
    counts = Counter(word for word in tokens(text) if word not in _STOP)
    terms = tuple(term for term, _ in counts.most_common(18))
    overview = bool(_OVERVIEW.search(text)) and not any(word in _SYNONYMS for word in terms)
    extras = dict.fromkeys(_ENTRY if overview else [])
    for word in terms:
        extras.update(dict.fromkeys(_SYNONYMS.get(word, [])))
    expanded = tuple(term for term in extras if term not in terms and term not in _STOP)[:24]
    return Query(text[:1500], terms, expanded, overview)
