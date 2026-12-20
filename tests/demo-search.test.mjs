import test from "node:test";
import assert from "node:assert/strict";
import {keywords, parseTranscript, search} from "../docs/search.mjs";

const rows = [
  ["2026-11-02", "Decision", "The Orion customer portal pilot will launch to 20 users on 2026-11-09."],
  ["2026-11-02", "Blocker", "Payment sandbox access is pending."],
  ["2026-11-05", "Decision", "The Orion customer portal pilot launch moves from 2026-11-09 to 2026-11-12 because payment sandbox access is delayed."],
  ["2026-11-05", "Blocker", "Payment sandbox access is still pending."],
  ["2026-11-10", "Transcript", "Dev: Payment sandbox access is now available."],
  ["2026-11-10", "Decision", "The Orion customer portal pilot remains scheduled for 2026-11-12 with 20 users."],
  ["2026-11-10", "Update", "Payment sandbox access is now available."]
];
const excerpts = rows.map(([date, kind, quote], index) => ({
  meeting: {date}, kind, quote, index, line: index, words: new Set(keywords(quote))
}));
const ask = (question, available = excerpts) => search(question, keywords(question), available);

test("pasted transcript preserves labels and source order", () => {
  assert.deepEqual(parseTranscript("Dev: Access is pending.\nBlocker: Access is pending.\nUpdate: Access is available."), [
    ["Transcript", "Dev: Access is pending."],
    ["Blocker", "Access is pending."],
    ["Update", "Access is available."]
  ]);
});

test("latest launch evidence precedes earlier plans", () => {
  assert.match(ask("When is the Orion pilot launching?")[0].quote, /2026-11-12/);
  assert.match(ask("What was the original pilot launch date?")[0].quote, /2026-11-09/);
});

test("a why question retrieves the recorded reason", () => {
  assert.match(ask("Why did the launch date change?")[0].quote, /because payment sandbox access is delayed/);
});

test("status searches show the latest update and deduplicate repeated text", () => {
  const matches = ask("Was payment sandbox access still pending?");
  assert.match(matches[0].quote, /now available/);
  assert.equal(matches.filter(hit => /now available/.test(hit.quote)).length, 1);
});

test("unsupported questions and scoped searches stay within their evidence", () => {
  assert.deepEqual(ask("What is the production hosting budget?"), []);
  assert.ok(ask("When is the Orion pilot launching?", excerpts.slice(0, 2))
    .every(hit => hit.meeting.date === "2026-11-02"));
});

test("same-date entries use input order as a tie-breaker", () => {
  const sameDate = excerpts.map(hit => ({...hit, meeting: {date: "2026-12-20"}}));
  assert.match(ask("Was payment sandbox access still pending?", sameDate)[0].quote, /now available/);
});
