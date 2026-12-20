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
    return { id, index, kind, quote, meeting, transcript, words: new Set(keywords(quote)) };
  });
}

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

const excerpts = meetings.flatMap(renderMeeting);
const sampleExcerpts = [...excerpts];

function search(question, terms, available) {
  if (/\b(compare|changed|change)\b/i.test(question) && terms.some(term => ["rollout", "decision"].includes(term))) {
    const decisions = available.filter(item => item.kind === "Decision");
    if (decisions.length) return decisions;
  }
  const specific = new Set(terms.filter(term => !["owner", "decision", "blocker", "update"].includes(term)));
  return available.map(item => {
    const overlap = [...specific].filter(term => item.words.has(term)).length;
    const category = item.kind === "Action" ? "owner" : item.kind.toLowerCase();
    const matchesCategory = terms.includes(category);
    return {item, score: (overlap || !specific.size) ? overlap + (matchesCategory ? 2 : 0) : 0};
  }).filter(hit => hit.score > 0)
    .sort((a, b) => b.score - a.score || b.item.index - a.item.index).slice(0, 3).map(hit => hit.item);
}

function showMatches(matches) {
  const results = byId("results");
  results.replaceChildren();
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
}

byId("search").addEventListener("submit", event => {
  event.preventDefault();
  const question = byId("question").value;
  const scope = byId("meeting").value;
  const available = excerpts.filter(item => !scope || String(item.index) === scope);
  showMatches(search(question, keywords(question), available));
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
  byId("open-intake").setAttribute("aria-expanded", "true");
  intakeStatus("");
  syncIntake();
  byId("intake-title").focus();
});
byId("close-intake").addEventListener("click", () => {
  byId("intake").hidden = true;
  byId("open-intake").setAttribute("aria-expanded", "false");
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
  const controls = [...intakeForm.elements, byId("run-sample")];
  controls.forEach(control => { control.disabled = true; });
  const textOnly = kind === "text" || Boolean(transcript);
  const flow = startFlow(textOnly ? "Add transcript" : "Transcribe recording", textOnly ? [
    ["Validate input", "Check the transcript and any reference URL."],
    ["Build search index", "Split excerpts and index their keywords."]
  ] : [
    ["Read recording", "Read bounded media bytes from the file or link."],
    ["Prepare audio", "Decode the track and mix it to 16 kHz mono."],
    ["Transcribe speech", "Run the local English Whisper model."],
    ["Build search index", "Split excerpts and index their keywords."]
  ]);
  try {
    const url = kind === "link" ? meetingUrl() : null;
    if (kind === "text" || transcript) {
      if (!transcript) throw new Error("Paste some transcript text first.");
      flow.advance("Transcript accepted. Indexing excerpts…");
      displayMeeting(transcript, url, url?.hostname);
      flow.advance("Transcript indexed and ready to search.");
      return;
    }
    const file = kind === "file" ? intakeFile.files[0] : null;
    if (file && file.size > maxRecordingBytes) throw new Error("Choose a recording under 25 MB.");
    const bytes = file ? await file.arrayBuffer() : await readPublicRecording(url);
    flow.advance("Recording read. Preparing the audio track…");
    const {transcribe} = await import("./speech.mjs");
    const text = await transcribe(bytes, message => {
      intakeStatus(message);
      flow.message(message);
    }, () => flow.advance("Audio decoded. Starting speech recognition…"));
    flow.advance("Transcript ready. Indexing excerpts…");
    displayMeeting(text, url, file?.name.replace(/\.[^.]+$/, "") || url?.hostname);
    flow.advance("Recording indexed and ready to search.");
  } catch (error) {
    const message = error.name === "TimeoutError"
      ? "The recording took too long to load. Try uploading the file or pasting a transcript."
      : error.message || "Unable to add this meeting.";
    intakeStatus(message);
    flow.fail(message);
  } finally {
    controls.forEach(control => { control.disabled = false; });
  }
});
syncIntake();

const themeChoice = byId("theme");
const deviceTheme = matchMedia("(prefers-color-scheme: dark)");
try {
  const savedTheme = localStorage.getItem("meetintel-theme");
  if (["system", "light", "dark"].includes(savedTheme)) themeChoice.value = savedTheme;
} catch {
  // The current theme still works if storage is disabled.
}
function applyTheme() {
  document.documentElement.dataset.theme = themeChoice.value === "system"
    ? (deviceTheme.matches ? "dark" : "light") : themeChoice.value;
}
themeChoice.addEventListener("change", () => {
  applyTheme();
  try { localStorage.setItem("meetintel-theme", themeChoice.value); } catch {}
});
deviceTheme.addEventListener("change", applyTheme);
applyTheme();

function startFlow(title, definitions) {
  const panel = byId("processing");
  const list = byId("flow-steps");
  const meter = byId("flow-meter");
  byId("processing-heading").textContent = title;
  list.replaceChildren();
  const steps = definitions.map(([label, explanation]) => {
    const step = add(list, "li");
    add(step, "strong", label);
    add(step, "small", explanation);
    return step;
  });
  const status = byId("flow-status");
  let completed = 0;
  function update(message, failed = false) {
    const percentage = Math.round(completed / steps.length * 100);
    byId("flow-percent").value = percentage + "%";
    meter.setAttribute("aria-valuenow", String(percentage));
    meter.setAttribute("aria-valuetext", completed + " of " + steps.length + " stages complete");
    meter.firstElementChild.style.width = percentage + "%";
    steps.forEach((step, index) => {
      step.dataset.state = index < completed ? "done" : index === completed ? (failed ? "error" : "running") : "pending";
      if (index === completed && !failed) step.setAttribute("aria-current", "step");
      else step.removeAttribute("aria-current");
    });
    status.textContent = message;
  }
  panel.hidden = false;
  update("Starting " + definitions[0][0].toLowerCase() + "…");
  panel.scrollIntoView({block: "nearest"});
  return {
    message: (message) => { status.textContent = message; },
    advance(message) {
      completed = Math.min(completed + 1, steps.length);
      update(message);
    },
    fail: message => update(message, true)
  };
}

const sampleCases = {
  rollout: "Compare rollout decisions",
  owner: "Who owns monitoring?",
  blocker: "What blocked the rollout?"
};
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const showSampleStep = () => reducedMotion.matches ? Promise.resolve()
  : new Promise(resolve => setTimeout(resolve, 440));

byId("run-sample").addEventListener("click", async () => {
  const runButton = byId("run-sample");
  const saveReference = byId("save-reference");
  const question = sampleCases[byId("sample-case").value];
  const controls = [runButton, intakeSubmit, saveReference, byId("sample-case")];
  controls.forEach(control => { control.disabled = true; });
  const flow = startFlow("Sample question", [
    ["Load sources", "Use the three fictional meeting transcripts."],
    ["Parse question", "Normalize words and match related terms."],
    ["Retrieve evidence", "Score excerpts or compare recorded decisions."],
    ["Show citations", "Link each excerpt to its original transcript."]
  ]);
  try {
    await showSampleStep();
    const available = sampleExcerpts;
    flow.advance(available.length + " excerpts loaded. Parsing the question…");
    await showSampleStep();
    const terms = keywords(question);
    flow.advance("Question parsed. Searching the sample transcripts…");
    await showSampleStep();
    const matches = search(question, terms, available);
    flow.advance(matches.length + " matches found. Opening cited results…");
    await showSampleStep();
    byId("question").value = question;
    byId("meeting").value = "";
    showMatches(matches);
    flow.advance("Done. Open a source in Ask across meetings to see the excerpt in context.");
    const jump = add(byId("flow-status"), "a", " View cited results");
    jump.href = "#results";
  } catch {
    flow.fail("The sample could not finish. Try another question.");
  } finally {
    controls.forEach(control => { control.disabled = false; });
  }
});
