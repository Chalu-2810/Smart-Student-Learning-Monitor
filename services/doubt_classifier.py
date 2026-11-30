"""
Lightweight, dependency-free keyword-based doubt classification service.

This module is intentionally isolated so it can later be swapped out for a
real NLP/ML model (e.g. a scikit-learn classifier or an LLM call) without
touching the rest of the application. The public interface is a single
function: classify(text) -> (category, difficulty).
"""

import re

CATEGORY_KEYWORDS = {
    "Calculation": [
        "calculate", "calculation", "formula", "equation", "percentage",
        "compute", "sum", "value of", "solve", "numerical",
    ],
    "Programming": [
        "code", "python", "program", "programming", "error", "function",
        "syntax", "bug", "debug", "compile", "loop", "variable", "script",
    ],
    "Definition": [
        "what is", "define", "definition", "meaning", "meant by", "term",
    ],
    "Application": [
        "real world", "real-world", "use case", "application", "used for",
        "practical", "example of", "where is", "industry",
    ],
    "Conceptual": [
        "how does", "why", "difference", "understand", "concept", "confuse",
        "confusing", "relation between", "versus", " vs ", "explain",
    ],
}

# Order matters: checked top-to-bottom, first match wins for category.
CATEGORY_ORDER = ["Calculation", "Programming", "Definition", "Application", "Conceptual"]

DIFFICULT_HINTS = [
    "completely lost", "no idea", "very confusing", "extremely",
    "don't understand anything", "totally confused", "stuck", "impossible",
    "hardest", "very difficult", "really hard",
]

EASY_HINTS = [
    "just a small doubt", "quick question", "small doubt", "minor",
    "just confirming", "simple question", "one small thing",
]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def classify_category(text: str) -> str:
    norm = _normalize(text)
    for category in CATEGORY_ORDER:
        keywords = CATEGORY_KEYWORDS[category]
        for kw in keywords:
            if kw in norm:
                return category
    return "General"


def classify_difficulty(text: str) -> str:
    norm = _normalize(text)
    word_count = len(norm.split())

    for hint in DIFFICULT_HINTS:
        if hint in norm:
            return "Difficult"
    for hint in EASY_HINTS:
        if hint in norm:
            return "Easy"

    # Heuristic: longer, more elaborate doubts tend to indicate a deeper
    # (harder) sticking point; very short doubts tend to be simple.
    question_marks = norm.count("?")
    if word_count <= 8:
        return "Easy"
    if word_count >= 30 or question_marks >= 2:
        return "Difficult"
    return "Medium"


def classify(text: str):
    """Return (category, difficulty) for a given doubt text."""
    if not text or not text.strip():
        return "General", "Medium"
    return classify_category(text), classify_difficulty(text)
