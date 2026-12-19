"""Offline CLI for labelled retrieval and answer checks. Never exposed as a web route."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from statistics import fmean
from time import perf_counter

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import Repository, User
from app.rag.generator import answer
from app.rag.insights import describe_matches
from app.rag.retriever import retrieve
from app.rag.routes import route_inventory


class Reference(BaseModel):
    path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)

    @model_validator(mode="after")
    def valid_span(self):
        if self.end_line < self.start_line:
            raise ValueError("Expected end_line >= start_line")
        return self

    def overlap(self, source: dict) -> int:
        if self.path != source["path"]:
            return 0
        first = max(self.start_line, source["start_line"])
        last = min(self.end_line, source["end_line"])
        return max(0, last - first + 1)


class Case(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    references: list[Reference]
    # Use several acceptable phrases per fact. This is a literal rubric,
    # independent of the generator and not a semantic correctness guarantee.
    required_facts: list[list[str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_rubric(self):
        if any(
            not options or any(not s.strip() for s in options) for options in self.required_facts
        ):
            raise ValueError("Each fact needs one or more non-empty accepted phrases")
        return self


def evaluate(
    db: Session, repo: Repository, owner: User, case: Case, generate: bool = False
) -> dict:
    if repo.user_id != owner.id:
        raise ValueError("Wrong repository owner")
    start = perf_counter()
    response = route_inventory(db, repo, owner.id, case.question)
    if response is None:
        context = retrieve(db, repo, owner.id, case.question)
        latency_ms = (perf_counter() - start) * 1000
        response = answer(
            context,
            case.question,
            provider=owner.provider if generate else "evidence",
            describe=describe_matches(db, repo, owner.id, case.question),
        )
        passages = [item.source() for item in context]
    else:
        latency_ms = (perf_counter() - start) * 1000
        passages = response.sources
    expected = case.references
    ranks = [i for i, s in enumerate(passages, 1) if any(r.overlap(s) for r in expected)]
    hits = sum(any(r.overlap(s) for s in passages) for r in expected)
    selected_lines = sum(s["end_line"] - s["start_line"] + 1 for s in passages)
    matched_lines = sum(
        len(
            {
                i
                for ref in expected
                if ref.path == source["path"]
                for i in range(
                    max(source["start_line"], ref.start_line),
                    min(source["end_line"], ref.end_line) + 1,
                )
            }
        )
        for source in passages
    )
    citations = response.sources
    correct_citations = sum(any(r.overlap(s) for r in expected) for s in citations)
    correct = None
    if not expected:
        correct = int(response.mode == "insufficient")
    elif case.required_facts:
        # Do not award points for text copied verbatim into fenced snippets.
        prose = re.sub(r"(?ms)^\x60{3,}.*?^\x60{3,}\s*$", "", response.answer).casefold()
        correct = int(
            response.mode != "insufficient"
            and all(
                any(phrase.casefold() in prose for phrase in options)
                for options in case.required_facts
            )
        )
    return {
        "retrieval_ms": round(latency_ms, 2),
        "reciprocal_rank": 1 / ranks[0] if ranks else (None if not expected else 0),
        "recall": hits / len(expected) if expected else float(not passages),
        "context_line_precision": matched_lines / selected_lines
        if selected_lines
        else float(not expected),
        "citation_precision": correct_citations / len(citations)
        if citations
        else float(not expected),
        "answer_rubric_pass": correct,
        "mode": response.mode,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "cases",
        type=Path,
        help="JSONL of Case objects. Empty references expect abstention.",
    )
    parser.add_argument("--user-id", type=int, required=True)
    parser.add_argument("--repository-id", type=int, required=True)
    parser.add_argument(
        "--generate",
        action="store_true",
        help="Allow configured LLM to receive excerpts",
    )
    args = parser.parse_args()
    cases = [
        Case.model_validate_json(line)
        for line in args.cases.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not cases:
        parser.error("Provide at least one labelled case")
    with SessionLocal() as db:
        owner = db.get(User, args.user_id)
        repo = db.scalar(
            select(Repository).where(
                Repository.id == args.repository_id,
                Repository.user_id == args.user_id,
                Repository.status == "ready",
            )
        )
        if not owner or not repo:
            parser.error("No ready repository for that user")
        rows = [evaluate(db, repo, owner, case, args.generate) for case in cases]
    summary = {}
    for key in rows[0]:
        if key != "mode":
            values = [row[key] for row in rows if row[key] is not None]
            summary[key] = round(fmean(values), 4) if values else None
    print(json.dumps({"cases": rows, "means": summary}, indent=2))


if __name__ == "__main__":
    main()
