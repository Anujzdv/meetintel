"use strict";

const meetings = [
  {title: "Release planning", date: "2026-06-01", notes: [
    ["Decision", "Launch the dashboard to a pilot group before the broader rollout."],
    ["Action", "Mira will confirm the pilot list by June 4."],
    ["Blocker", "Monitoring alerts are missing. They must be ready before rollout."]
  ]},
  {title: "Release review", date: "2026-06-05", notes: [
    ["Decision", "Keep the rollout limited to the pilot group until monitoring is ready."],
    ["Action", "Dev will configure monitoring alerts by June 9."],
    ["Blocker", "Monitoring alerts are still missing."]
  ]},
  {title: "Pilot retrospective", date: "2026-06-12", notes: [
    ["Decision", "Expand the dashboard rollout to all teams after the pilot passed its stability checks."],
    ["Action", "Mira will publish the rollout notes by June 15."],
    ["Update", "Dev confirmed that the monitoring alerts are active."]
  ]}
];

const byId = (id) => document.getElementById(id);
function add(parent, tag, content) {
  const child = document.createElement(tag);
  if (content !== undefined) child.textContent = content;
  parent.append(child);
  return child;
}

const excerpts = meetings.flatMap((meeting, index) => {
  const filter = add(byId("meeting"), "option", meeting.title);
  filter.value = String(index);
  const transcript = add(byId("transcripts"), "details");
  add(transcript, "summary", meeting.title + " · " + meeting.date);
  return meeting.notes.map(([kind, quote], line) => {
    const id = "source-" + (index + 1) + "-" + (line + 1);
    const excerpt = add(transcript, "p", kind + " · " + quote);
    excerpt.id = id;
    if (kind === "Decision") {
      const item = add(byId("timeline"), "li");
      add(item, "time", meeting.date).dateTime = meeting.date;
      add(item, "span", quote);
    }
    if (kind === "Action") add(byId("commitments"), "li", quote);
    return { id, index, kind, quote, meeting, transcript };
  });
});

const stop = new Set("a an are about and before did for in is it of on the to was were what who will with".split(" "));
const equivalent = {decide:"decision", decisions:"decision", decided:"decision", blocked:"blocker", blockers:"blocker", launch:"rollout", owns:"owner", commitments:"owner", actions:"owner"};
function keywords(text) {
  return [...new Set((text.toLowerCase().match(/[a-z0-9]+/g) || [])
    .filter(word => !stop.has(word))
    .map(word => equivalent[word] || word))];
}

function search(question, scope) {
  const terms = keywords(question);
  const available = excerpts.filter(item => !scope || String(item.index) === scope);
  if (/\b(compare|changed|change)\b/i.test(question) && terms.some(term => ["rollout", "decision"].includes(term))) {
    return available.filter(item => item.kind === "Decision");
  }
  const specific = new Set(terms.filter(term => !["owner", "decision", "blocker", "update"].includes(term)));
  return available.map(item => {
    const words = new Set(keywords(item.quote));
    const overlap = [...specific].filter(term => words.has(term)).length;
    const category = item.kind === "Action" ? "owner" : item.kind.toLowerCase();
    const matchesCategory = terms.includes(category);
    return {item, score: (overlap || !specific.size) ? overlap + (matchesCategory ? 2 : 0) : 0};
  }).filter(hit => hit.score > 0)
    .sort((a, b) => b.score - a.score || b.item.index - a.item.index).slice(0, 3).map(hit => hit.item);
}

byId("search").addEventListener("submit", event => {
  event.preventDefault();
  const results = byId("results");
  results.replaceChildren();
  const matches = search(byId("question").value, byId("meeting").value);
  if (!matches.length) {
    add(results, "p", "No matching evidence in the selected meetings.");
    return;
  }
  add(results, "strong", matches.length === 1 ? "1 matching excerpt" : matches.length + " matching excerpts");
  for (const item of matches) {
    const card = add(results, "blockquote");
    add(card, "small", item.kind + " · " + item.meeting.date);
    add(card, "p", item.quote);
    const citation = add(card, "a", "Open source · " + item.meeting.title);
    citation.href = "#" + item.id;
    citation.addEventListener("click", () => { item.transcript.open = true; });
  }
});

document.querySelectorAll(".prompts button").forEach(button => {
  button.addEventListener("click", () => {
    byId("question").value = button.textContent;
    byId("search").requestSubmit();
  });
});
