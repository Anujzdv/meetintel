const stop = new Set("a an are about and before did for in is it of on the to was were what who will with when why how should can still now currently current latest original originally initially final".split(" "));
const aliases = {
  decide: "decision", decisions: "decision", decided: "decision",
  blocked: "blocker", blockers: "blocker", blocking: "blocker",
  launch: "launch", launches: "launch", launched: "launch", launching: "launch",
  rollout: "launch", rollouts: "launch", owns: "owner", actions: "owner",
  commitments: "owner", changed: "change", changes: "change", moving: "move", moves: "move"
};

export function keywords(text) {
  return [...new Set((text.toLowerCase().match(/[a-z0-9]+/g) || [])
    .filter(word => !stop.has(word)).map(word => aliases[word] || word))];
}

export function parseTranscript(transcript) {
  const lines = transcript.trim().match(/[^\n.!?]+(?:[.!?]+|(?=\n|$))|[^\n.!?]+/g) || [];
  return lines.flatMap(line => {
    const match = line.trim().match(/^(Decision|Action|Blocker|Update):\s*(.+)/i);
    const kind = match ? match[1][0].toUpperCase() + match[1].slice(1).toLowerCase() : "Transcript";
    const quote = (match ? match[2] : line).trim();
    return quote ? [[kind, quote]] : [];
  });
}

function sourceOrder(a, b) {
  return b.meeting.date.localeCompare(a.meeting.date) || b.index - a.index || b.line - a.line;
}

function evidenceKey(quote) {
  return quote.replace(/^[\p{L}][\p{L} .'-]{0,40}:\s*/u, "")
    .toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

export function search(question, terms, available) {
  const status = /\b(still|current(?:ly)?|latest|now|pending|available|resolved|status|active)\b/i.test(question);
  const historical = /\b(original|originally|initially|first)\b/i.test(question);
  const temporal = status || /\b(when|date|scheduled|schedule|launching)\b/i.test(question);
  const cause = /\bwhy\b/i.test(question);
  const categoryWords = new Set(["owner", "decision", "blocker", "update"]);
  const ignored = new Set(categoryWords);
  if (status) for (const word of ["pending", "available", "resolved", "status", "active"]) ignored.add(word);
  if (cause) for (const word of ["date", "change", "move"]) ignored.add(word);
  const topic = terms.filter(term => !ignored.has(term));
  const hits = available.map(item => {
    const overlap = topic.filter(term => item.words.has(term)).length;
    const category = item.kind === "Action" ? "owner" : item.kind.toLowerCase();
    const categoryMatch = terms.includes(category);
    const reason = cause && /\b(because|due to|due to the|since|reason|delayed)\b/i.test(item.quote);
    return {item, overlap, categoryMatch, reason};
  }).filter(hit => hit.overlap > 0 || (!topic.length && hit.categoryMatch));
  if (!hits.length) return [];
  const best = Math.max(...hits.map(hit => hit.overlap));
  const minimum = status ? best : Math.max(topic.length ? 1 : 0, best - 1);
  const relevant = hits.filter(hit => hit.overlap >= minimum);
  relevant.sort((a, b) => {
    if (cause && a.reason !== b.reason) return Number(b.reason) - Number(a.reason);
    if (a.categoryMatch !== b.categoryMatch) return Number(b.categoryMatch) - Number(a.categoryMatch);
    if (temporal || historical) return (historical ? -1 : 1) * sourceOrder(a.item, b.item) || b.overlap - a.overlap;
    return b.overlap - a.overlap || sourceOrder(a.item, b.item);
  });
  const seen = new Set();
  return relevant.filter(({item}) => {
    const key = evidenceKey(item.quote);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, 3).map(hit => hit.item);
}
