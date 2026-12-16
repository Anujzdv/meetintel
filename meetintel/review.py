"""Conservative review suggestions. Only a person can confirm a revision or status."""

import re

from meetintel.retrieval import cosine, tokens


def related(a, b, threshold=0.72):
    left, right = set(tokens(a.text)), set(tokens(b.text))
    overlap = len(left & right) / max(1, len(left | right))
    return overlap >= 0.5 or (overlap >= 0.15 and cosine(a.embedding, b.embedding) >= threshold)


def contradiction_hint(left, right):
    """Flag explicit wording changes for review; never resolve a decision automatically."""
    polarity = r"\b(?:not|never|no|cannot|disallow(?:ed)?|disabled|reject(?:ed)?)\b|n['’]t\b"
    ignored = {"decision", "revision", "instead", "not", "never", "no", "will", "cannot", "t"}
    a, b = set(tokens(left)) - ignored, set(tokens(right)) - ignored
    if len(a & b) < 2 or len(a & b) / max(1, len(a | b)) < 0.5:
        return None
    if bool(re.search(polarity, left, re.I)) != bool(re.search(polarity, right, re.I)):
        return "Explicit negation differs"
    units = r"\b(\d+(?:\.\d+)?)\s*(minutes?|hours?|days?|seconds?|percent)\b"

    def values(text):
        result = {}
        for number, unit in re.findall(units, text, re.I):
            result.setdefault(unit.lower().rstrip("s"), set()).add(number)
        return result

    av, bv = values(left), values(right)
    if any(av[unit] != bv[unit] for unit in av.keys() & bv.keys()):
        return "A numeric value changed"
    return None


def suggestions(decisions, actions, docs):
    decision_pairs, deadline_pairs, recurring = [], [], []
    # Bound comparisons on large workspaces; the dashboard is a review surface.
    for i, a in enumerate(decisions[:200]):
        for b in decisions[i + 1 : 200]:
            if a["meeting_id"] == b["meeting_id"] or a["decision_id"] == b["decision_id"]:
                continue
            if a["statement"] == b["statement"]:
                continue
            if a["topic"].casefold() == b["topic"].casefold() or related(
                docs[a["segment_id"]], docs[b["segment_id"]]
            ):
                decision_pairs.append([a, b])
    for i, a in enumerate(actions[:200]):
        for b in actions[i + 1 : 200]:
            if (
                a["meeting_id"] != b["meeting_id"]
                and a["owner"]
                and a["owner"].casefold() == b["owner"].casefold()
                and a["due_date"]
                and b["due_date"]
                and a["due_date"] != b["due_date"]
                and related(docs[a["segment_id"]], docs[b["segment_id"]])
            ):
                deadline_pairs.append([a, b])
    blockers = [d for d in docs.values() if re.search(r"\b(blocker|blocked|blocking)\b", d.text, re.I)]
    for i, a in enumerate(blockers[:200]):
        for b in blockers[i + 1 : 200]:
            if a.meeting != b.meeting and related(a, b):
                recurring.append([a.id, b.id])
    contradictions = []
    for earlier, later in decision_pairs:
        reason = contradiction_hint(earlier["statement"], later["statement"])
        if reason:
            contradictions.append({"earlier": earlier, "later": later, "reason": reason})
    return {
        "decision_pairs": decision_pairs,
        "contradiction_candidates": contradictions,
        "deadline_pairs": deadline_pairs,
        "recurring_blockers": recurring,
    }
