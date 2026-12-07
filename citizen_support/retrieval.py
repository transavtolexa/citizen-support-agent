"""Small in-memory lexical index over the approved sources of draft statements."""

import json
import math
import re
from collections import Counter
from pathlib import Path


_STOP = set("а в во для за и из или к как ли на не но о об от по под при про с со то у что это".split())


def _tokens(text: str) -> list[str]:
    # Prefix matching covers common Russian inflections in the small pilot corpus.
    return [word[:5] for word in re.findall(r"[а-яa-z]+", text.lower().replace("ё", "е"))
            if len(word) >= 3 and word not in _STOP]


class KnowledgeIndex:
    def __init__(self, path: Path):
        contents = json.loads(path.read_text(encoding="utf-8"))
        self.category_mapping = contents["category_mapping"]
        self.sections = contents["sections"]
        if not self.sections:
            raise ValueError("Поисковый индекс пустой.")
        self._terms = [Counter(_tokens(f"{row['keywords']} {row['section']} {row['text']}"))
                       for row in self.sections]
        frequencies = Counter(term for terms in self._terms for term in terms)
        size = len(self.sections)
        self._idf = {term: math.log1p((size - n + 0.5) / (n + 0.5))
                     for term, n in frequencies.items()}

    def search(self, text: str, intent: str | None, limit: int = 4) -> list[dict]:
        query = set(_tokens(text))
        results = []
        for row, terms in zip(self.sections, self._terms):
            weight = sum(self._idf[term] * (terms[term] / (0.5 + terms[term]))
                         for term in sorted(query & terms.keys()))
            if row["intent"] == intent:
                weight += 10
            if weight:
                results.append({**row, "score": round(weight, 4)})
        results.sort(key=lambda hit: (-hit["score"], hit["chunk_id"]))
        return results[:limit]
