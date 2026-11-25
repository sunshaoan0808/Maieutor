"""Bounded, explicitly discontinuous source excerpts; never generated summaries."""
from app.services.context_policy import query_terms


def source_excerpt(text, query, max_chars):
    """Retain bookends plus a query window, with original character offsets."""
    if len(text) <= max_chars:
        return text, [(0, len(text))]
    if max_chars <= 0:
        return "", []
    edge = max_chars // 4
    focus = max_chars - edge * 2
    folded = text.casefold()
    matches = [(folded.find(term.casefold()), term) for term in query_terms(query)]
    matches = [(p, term) for p, term in matches if p >= 0]
    candidates = [max(0, min(len(text)-focus, p-focus//3)) for p, _ in matches] or [edge]
    def score(start):
        window = folded[start:start+focus]
        return sum(min(len(term), 8) / max(1, folded.count(term.casefold()))
                   * (4 if term.isascii() else 1) for _, term in matches if term.casefold() in window)
    start = max(candidates, key=score)
    spans = [(0, edge), (start, min(len(text), start+focus)), (len(text)-edge, len(text))]
    merged = []
    for left, right in sorted(spans):
        if right <= left:
            continue
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    return "…".join(text[left:right] for left, right in merged), merged
