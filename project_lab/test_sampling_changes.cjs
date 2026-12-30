"use strict";
const { review, bounds, decisions } = require("./sampling_changes.cjs");
const data = require("./REVIEW-LIFECYCLE.json").overlap.study;
let assertions = 0;
function expect(ok) {
  if (!ok) throw new Error("Unexpected timing comparison");
  assertions++;
}
function reject(change) {
  const copy = JSON.parse(JSON.stringify(data));
  change(copy);
  try { review(copy); } catch (err) {
    expect(err.message === "Inconsistent public timing counts");
    return;
  }
  throw new Error("Accepted invalid timing evidence");
}
const result = review(data);
for (const [mode, calls, wrong, gaps] of [
  ["periodic", 246, 24, 4], ["marked", 256, 21, 4], ["all", 278, 0, 0]
]) {
  const {envelope, noHit} = result.rules[mode];
  expect(envelope.calls === calls && envelope.errors === wrong);
  expect(noHit.calls === calls + gaps && noHit.errors === wrong + gaps);
  for (const policy of [envelope, noHit]) {
    expect(policy.calls + policy.held + policy.overlapSeen === 354);
  }
}
reject(x => { x.seal = ""; });
reject(x => { x.counts.periodic.looks_before = true; });
reject(x => { x.counts.marked.missing_overlap = null; });
reject(x => { x.counts.periodic.missing_overlap = 8.25; });
reject(x => { x.sources_with_status.periodic.interior_gap = 5; });
reject(x => { x.counts.marked.witnessed++; });
reject(x => { x.counts.all.separate--; x.counts.all.looks_before = 1; });
reject(x => { x.counts.marked.unknown = 0; });
reject(x => {
  x.counts.marked.looks_before += 4;
  x.counts.marked.looks_after -= 4;
  x.sources_with_status.marked.looks_after = 5;
});
expect(decisions({missing_separate: 3}).envelope.calls === 0);
expect(bounds(data.counts.periodic, data.counts.all).tables === 1);

// Independent enumeration in reverse. Split each of the five new
// witnesses among original states, then distribute the two formerly
// missing pairs. Remaining counts are determined by the margins.
let tables = 0;
const values = {};
function record(key, n) {
  (values[key] ||= []).push(n);
}
for (let gw = 0; gw <= 4; gw++) {
  for (let bw = 0; bw <= 5 - gw; bw++) {
    for (let aw = 0; aw <= 5 - gw - bw; aw++) {
      const mw = 5 - gw - bw - aw;
      for (let mb = 0; mb <= 2 - mw; mb++) {
        for (let ma = 0; ma <= 2 - mw - mb; ma++) {
          const mg = 2 - mw - mb - ma;
          const bg = 13 - bw - (12 - mb);
          const ag = 11 - aw - (9 - ma);
          if (bg < 0 || ag < 0) continue;
          expect(4 - gw + bg + ag + mg === 4);
          tables++;
          record("falseOrderToWitness", bw + aw);
          record("falseOrderToGap", bg + ag);
          record("gapToWitness", gw);
          record("missingToFalseOrder", mb + ma);
          record("persistentFalseOrder", 21 - mb - ma);
        }
      }
    }
  }
}
expect(result.delta.tables === tables);
for (const [key, list] of Object.entries(values)) {
  const [lo, hi] = result.delta.ranges[key];
  expect(lo === Math.min(...list) && hi === Math.max(...list));
}

// Check the transition assumptions on nested tick sets and every pair of
// nonempty half-open intervals, including contact without an intersection.
const next = {
  missing_overlap: ["missing_overlap", "looks_before", "looks_after", "interior_gap", "witnessed"],
  looks_before: ["looks_before", "interior_gap", "witnessed"],
  looks_after: ["looks_after", "interior_gap", "witnessed"],
  interior_gap: ["interior_gap", "witnessed"],
  witnessed: ["witnessed"], missing_separate: ["missing_separate", "separate"],
  separate: ["separate"],
};
const ticks = [0,1,2,3], intervals = [];
for (const i of ticks) for (const j of ticks)
  if (i <= j) intervals.push(ticks.slice(i, j + 1));
function outcome(action, sound, keep) {
  const seen = action.filter(k => keep.includes(k));
  if (!action.some(k => sound.includes(k))) return seen.length ? "separate" : "missing_separate";
  if (!seen.length) return "missing_overlap";
  if (seen.some(k => sound.includes(k))) return "witnessed";
  if (seen.every(k => k < sound[0])) return "looks_before";
  if (seen.every(k => k > sound.at(-1))) return "looks_after";
  return "interior_gap";
}
let nested = 0;
for (let code = 0; code < 81; code++) {
  const state = k => Math.floor(code / 3 ** k) % 3;
  const before = ticks.filter(k => state(k) === 2);
  const after = ticks.filter(k => state(k) !== 0);
  for (const action of intervals) for (const sound of intervals) {
    const old = outcome(action, sound, before), added = outcome(action, sound, after);
    expect(next[old].includes(added));
    nested++;
  }
}
console.log(JSON.stringify({ assertions, tables, nested }));
