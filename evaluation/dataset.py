from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Segment:
    id: str
    meeting: str
    date: str
    text: str


@dataclass(frozen=True)
class Question:
    id: str
    kind: str
    text: str
    evidence: tuple[str, ...]
    split: str


def load_dataset():
    segments = []
    meeting = date = ""
    for line in (ROOT / "corpus.txt").read_text().splitlines():
        if line.startswith("@"):
            meeting, date, _ = line[1:].split("|", 2)
        elif line.strip():
            index, text = line.split("|", 1)
            segments.append(Segment(f"{meeting}.{index}", meeting, date, text))
    ids = {s.id for s in segments}
    questions = []
    for line in (ROOT / "questions.txt").read_text().splitlines():
        if not line.strip():
            continue
        kind, text, refs = line.split("|")
        evidence = tuple(refs.split(",")) if refs else ()
        if not set(evidence) <= ids:
            raise ValueError(f"Unknown evidence: {evidence}")
        index = len(questions)
        project = chr(65 + index // 20)
        questions.append(
            Question(f"Q{index + 1:03}", kind, text, evidence, "dev" if project <= "F" else "heldout")
        )
    return segments, questions
