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

function renderMeeting(meeting, index) {
  const filter = add(byId("meeting"), "option", meeting.title);
  filter.value = String(index);
  const transcript = add(byId("transcripts"), "details");
  add(transcript, "summary", meeting.title + " · " + meeting.date);
  if (meeting.url) {
    const source = add(transcript, "a", "Open meeting link");
    source.href = meeting.url;
    source.target = "_blank";
    source.rel = "noopener noreferrer";
  }
  if (!meeting.notes.length) add(transcript, "p", "Link saved. A transcript is needed to search this meeting.");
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
}

const excerpts = meetings.flatMap(renderMeeting);

function addUserMeeting(title, transcript, url) {
  const notes = transcript.trim().match(/[^\n.!?]+(?:[.!?]+|(?=\n|$))|[^\n.!?]+/g) || [];
  const meeting = {
    title, url, date: new Date().toISOString().slice(0, 10),
    notes: notes.flatMap(line => {
      const match = line.trim().match(/^(Decision|Action|Blocker|Update):\s*(.+)/i);
      const kind = match ? match[1][0].toUpperCase() + match[1].slice(1).toLowerCase() : "Transcript";
      const quote = (match ? match[2] : line).trim();
      return quote ? [[kind, quote]] : [];
    })
  };
  const index = meetings.length;
  meetings.push(meeting);
  excerpts.push(...renderMeeting(meeting, index));
  if (meeting.notes.length) byId("meeting").value = String(index);
  return meeting.notes.length;
}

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
    const decisions = available.filter(item => item.kind === "Decision");
    if (decisions.length) return decisions;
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

const maxRecordingBytes = 25 * 1024 * 1024;
const intakeKind = byId("intake-kind");
const intakeForm = byId("intake-form");
const intakeStatus = (message) => { byId("intake-status").textContent = message; };
const intakeFile = byId("intake-file");
const intakeUrl = byId("intake-link");
const intakeText = byId("intake-text");
const intakeSubmit = byId("intake-submit");

function syncIntake() {
  const kind = intakeKind.value;
  byId("intake-file-box").hidden = kind !== "file";
  byId("intake-link-box").hidden = kind !== "link";
  byId("intake-text-box").hidden = kind === "file";
  byId("save-reference").hidden = kind !== "link";
  intakeFile.required = kind === "file";
  intakeUrl.required = kind === "link";
  intakeText.required = kind === "text";
  intakeSubmit.textContent = kind === "text" || (kind === "link" && intakeText.value.trim())
    ? "Add searchable meeting" : "Transcribe recording";
}

function meetingUrl() {
  let url;
  try { url = new URL(intakeUrl.value.trim()); } catch {}
  if (!url || url.protocol !== "https:" || url.username || url.password) {
    throw new Error("Enter an HTTPS meeting or recording link without embedded credentials.");
  }
  return url;
}

async function readPublicRecording(url) {
  intakeStatus("Checking whether the link provides a recording…");
  let response;
  try {
    response = await fetch(url, {credentials: "omit", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(60000)});
  } catch {
    throw new Error("This recording is unavailable to the browser. Upload the file, add a transcript, or select Save link only.");
  }
  const contentType = response.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase();
  const mediaType = /^(audio|video)\//.test(contentType || "");
  const binaryRecording = contentType === "application/octet-stream"
    && /\.(mp3|wav|m4a|ogg|flac|mp4|mov|webm)$/i.test(url.pathname);
  if (!response.ok || !(mediaType || binaryRecording) || !response.body) {
    await response.body?.cancel();
    throw new Error("This URL does not provide a direct recording. Add a transcript, upload a recording, or select Save link only.");
  }
  if (Number(response.headers.get("Content-Length")) > maxRecordingBytes) {
    await response.body.cancel();
    throw new Error("The recording is larger than 25 MB.");
  }
  const reader = response.body.getReader();
  try {
    const chunks = [];
    let size = 0;
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maxRecordingBytes) {
        await reader.cancel();
        throw new Error("The recording is larger than 25 MB.");
      }
      chunks.push(value);
    }
    return await new Blob(chunks).arrayBuffer();
  } finally {
    reader.releaseLock();
  }
}

function displayMeeting(transcript, url, fallback) {
  const title = byId("intake-title").value.trim() || fallback || "New meeting";
  const count = addUserMeeting(title, transcript, url?.href);
  intakeForm.reset();
  syncIntake();
  if (count) {
    byId("results").replaceChildren();
    add(byId("results"), "p", "Ask a question to search the meeting you just added.");
    intakeStatus("Meeting added. Its transcript is selected in Ask across meetings.");
  } else {
    intakeStatus("Link saved under Meeting transcripts.");
  }
}

byId("open-intake").addEventListener("click", () => {
  byId("intake").hidden = false;
  intakeStatus("");
  syncIntake();
  byId("intake-title").focus();
});
byId("close-intake").addEventListener("click", () => {
  byId("intake").hidden = true;
  byId("open-intake").focus();
});
intakeKind.addEventListener("change", () => { intakeStatus(""); syncIntake(); });
intakeText.addEventListener("input", syncIntake);
byId("save-reference").addEventListener("click", () => {
  try {
    const url = meetingUrl();
    displayMeeting("", url, url.hostname);
  } catch (error) {
    intakeStatus(error.message);
  }
});

intakeForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const kind = intakeKind.value;
  const transcript = kind === "file" ? "" : intakeText.value.trim();
  const controls = Array.from(intakeForm.elements);
  controls.forEach(control => { control.disabled = true; });
  try {
    const url = kind === "link" ? meetingUrl() : null;
    if (kind === "text" || transcript) {
      if (!transcript) throw new Error("Paste some transcript text first.");
      displayMeeting(transcript, url, url?.hostname);
      return;
    }
    const file = kind === "file" ? intakeFile.files[0] : null;
    if (file && file.size > maxRecordingBytes) throw new Error("Choose a recording under 25 MB.");
    const bytes = file ? await file.arrayBuffer() : await readPublicRecording(url);
    const {transcribe} = await import("./speech.mjs");
    const text = await transcribe(bytes, intakeStatus);
    displayMeeting(text, url, file?.name.replace(/\.[^.]+$/, "") || url?.hostname);
  } catch (error) {
    intakeStatus(error.name === "TimeoutError"
      ? "The recording took too long to load. Try uploading the file or pasting a transcript."
      : error.message || "Unable to add this meeting.");
  } finally {
    controls.forEach(control => { control.disabled = false; });
  }
});
syncIntake();
