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
_PROJECT = set("app application project repository repo codebase system".split())
_FACETS = {
    "overview": set("architecture architectural overview purpose summary".split()),
    "stack": set(
        "tech technology technologies techstack stack framework frameworks programming "
        "language languages libraries dependencies packages".split()
    ),
    "folders": set(
        "folders folder directories directory structure layout tree organized organised "
        "structured modules".split()
    ),
    "entry": set("entry entrypoint entrypoints startup starts start".split()),
}
_SCOPE_WORDS = _PROJECT.union(
    *_FACETS.values(),
    _STOP - {"class", "function", "functions", "method", "line"},
    "please list summarise summarize overall general entire whole complete full detailed "
    "brief main major important top high level point points components interact i "
    "written built uses we s identify include references walk through depend depends "
    "possible likely key overview underlying".split(),
)
_EXPAND = {
    "overview": "main app index readme package requirements server manage setup config start",
    "stack": "package dependencies requirements pyproject gemfile readme config",
    "folders": "readme structure directory directories modules src",
    "entry": "main start server app index manage setup bin bootstrap package",
}
_REFERENCES = set("that this those these it its they their them same".split())
_FOLLOW_UP_WORDS = _STOP.union(
    _REFERENCES,
    "who else call calls calling called callers define defined located run runs reference references "
    "referenced invoked imported tests tested cover covered depends dependencies change changes "
    "fail fails failing happen happens together more again please explain details".split(),
)


def is_follow_up(text: str) -> bool:
    """A pronoun in a new topic such as 'this project' does not imply continuity."""
    words = _WORD.findall(text.casefold())
    return (
        len(words) <= 14
        and not _PROJECT.intersection(words)
        and bool(_REFERENCES.intersection(words))
        and _FOLLOW_UP_WORDS.issuperset(words)
    )


def _focus(text: str) -> str | None:
    # Only a question about the repository as a whole can bypass topical grounding.
    # Preserve unknown words, paths and symbols as specific retrieval targets.
    words = set(_WORD.findall(text.casefold()))
    if not words or not words <= _SCOPE_WORDS or "/" in text or "_" in text:
        return None
    matched = [facet for facet, cues in _FACETS.items() if words & cues]
    if matched:
        return matched[0] if len(matched) == 1 else "overview"
    if words & _PROJECT and words & {
        "what",
        "how",
        "tell",
        "walk",
        "explain",
        "describe",
        "summarize",
        "summarise",
    }:
        return "overview"
    return None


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
    focus: str | None = None


def rewrite(text: str, previous: str | None = None) -> Query:
    """Resolve short follow-ups conservatively and bound the vocabulary of noisy logs."""
    follow_up = previous and is_follow_up(text)
    focus = None if follow_up else _focus(text)
    if follow_up:
        text = text + "\n" + previous[:500]
    counts = Counter(word for word in tokens(text) if word not in _STOP)
    terms = tuple(term for term, _ in counts.most_common(18))
    extras = dict.fromkeys(_EXPAND.get(focus, "").split())
    for word in terms:
        extras.update(dict.fromkeys(_SYNONYMS.get(word, [])))
    expanded = tuple(term for term in extras if term not in terms and term not in _STOP)[:24]
    return Query(text[:1500], terms, expanded, focus is not None, focus)
