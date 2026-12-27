"use strict";

const { cell, review, display } = require("./agreement_review.cjs");
const fixed = require("./OWNER-CONTROLS.json").initial.votes;
const clone = x => JSON.parse(JSON.stringify(x));
let checks = 0;
function expect(test) {
  if (!test) throw new Error("Agreement review check failed");
  checks++;
}

const report = review(fixed);
const table = [
  [report.totals.before.regular, 15, 13, 64, 2],
  [report.totals.before.strict, 9, 6, 77, 0],
  [report.totals.after.regular, 21, 6, 65, 13],
  [report.totals.after.strict, 10, 6, 76, 10],
];
for (const [row, correct, wrong, held, conflict] of table) {
  expect(row.correct === correct && row.sameWrong === wrong &&
         row.held === held && row.conflicts === conflict);
}
expect(report.possiblePersistent.strict.min === 0 && report.possiblePersistent.strict.max === 4);
const shown = display(fixed);
expect(shown.includes("全部暂缓，无法计算") && !shown.includes("0/0"));
expect(shown.includes("（32 题）  5/6"));
expect(!shown.includes(fixed.seal) && !shown.includes(fixed.prior));

// Positive control: both encoders were wrong on five cases, but on one
// they proposed different labels. That case must not become an answer.
const custom = clone(fixed.scores.single.after.strict);
custom.same_wrong--;
custom.different_wrong++;
custom.nonempty_conflicts++;
custom.agreement.wrong--;
custom.agreement.held++;
const changed = cell(custom, 32);
expect(changed.sameWrong === 4 && changed.conflicts === 6 && changed.held === 27);

for (const mutate of [
  v => { v.seal = ""; },
  v => { v.prior = ""; },
  v => { v.order.reverse(); },
  v => { v.committed = true; },
  v => { v.scores.single.after.strict.same_wrong++; },
  v => { v.scores.pairs.after.regular.different_wrong = -1; },
  v => { v.scores.pairs.before.strict.paired.wrong_wrong = true; },
  v => { v.scores.single.after.strict.nonempty_conflicts++; },
  v => { v.scores.patterns.before.regular.per_encoder.siglip.correct++; },
  v => { v.scores.transfer.before.strict.agreement.held--; },
  v => { v.scores.single.before.withheld_by.both.correct++; },
  v => { v.scores.single.after.strict.raw_text = "do not echo"; },
  v => { delete v.scores.transfer; },
]) {
  const copy = clone(fixed);
  mutate(copy);
  let failed = false;
  try { display(copy); } catch (error) {
    failed = error.message === "Inconsistent public vote evidence";
  }
  expect(failed);
}
const archive = require("./CUE-TRANSFER.json");
const linked = display(fixed, archive);
expect(linked.includes("严格  两次都错 3，错转对 0，错转暂缓 3，暂缓转错 3，对转错 0"));
expect(linked.includes("普通  两次都错 5，错转对 0，错转暂缓 8，暂缓转错 1，对转错 0"));
expect(!shown.includes("两次都错"));
for (const mutate of [
  a => { a.transfer.seals.single = ""; },
  a => { a.extra_totals.strict.held_to_wrong++; },
  a => { a.extra_totals.regular.held_to_correct = null; },
  a => { a.extra_totals.regular.text = "not an outcome"; },
  a => { a.private_data = true; },
  a => {
    // Preserve all row and column sums, but contradict the per-group bound.
    const r = a.extra_totals.strict;
    r.wrong_to_wrong += 2;
    r.held_to_held += 2;
    r.held_to_wrong -= 2;
    r.wrong_to_held -= 2;
  },
]) {
  const copy = clone(archive);
  mutate(copy);
  let failed = false;
  try { display(fixed, copy); } catch (error) {
    failed = error.message === "Inconsistent public vote evidence";
  }
  expect(failed);
}
const { stability, stabilityDisplay } = require("./agreement_review.cjs");
const wide = require("./PROJECT-REVIEW.json"), narrow = require("./OMISSION-REVIEW.json");
const rollup = stability(wide, narrow);
for (const [name, expected] of Object.entries({
  original: [6,1,2,1, 1,1,0,1],
  pairs:    [6,1,5,0, 6,1,3,0],
  patterns: [1,0,1,0, 0,0,0,0],
  single:   [1,4,0,1, 1,4,0,1],
  transfer: [3,0,2,0, 2,0,2,0],
})) {
  const observed = ["regular", "strict"].flatMap(rule => {
    const r = rollup.rows[name][rule];
    return [r.nineRight, r.nineWrong, r.alwaysRight, r.alwaysWrong];
  });
  expect(observed.join(",") === expected.join(","));
}
const screen = stabilityDisplay(wide, narrow);
expect(screen.includes("普通   29/9   17/6   10/2"));
expect(screen.includes("严格   13/7   10/6   5/2"));
expect(!screen.includes("0/0") && !screen.includes(narrow.retrospective.seal));
for (const change of [
  (a, b) => { b.private_material = true; },
  (a, b) => { b.retrospective.seal = ""; },
  a => { a.checkpoint.review.seal = ""; },
  a => { a.checkpoint.review.combinations--; },
  (a, b) => { b.retrospective.groups.single.strict.full_wrong = true; },
  a => { a.checkpoint.review.groups.pairs.regular.changed_label = 1;
         a.checkpoint.review.groups.pairs.regular.intermittent--; },
  a => { a.checkpoint.review.scores.pairs.regular.gained = 8; },
  (a, b) => { b.retrospective.groups.original.regular.fragile_gain--; },
  (a, b) => { b.retrospective.groups.pairs.regular.wrong_once_corrected = 1; },
  (a, b) => { b.independent.totals.strict.full_held++; },
  (a, b) => { b.retrospective.groups.original.strict.comment = "not a count"; },
  (a, b) => {
    // Preserve the aggregate and all group sizes. Strict cannot keep a
    // correct answer that the regular rule withheld in any of the trials.
    b.retrospective.groups.pairs.regular.retained_correct_at_risk++;
    b.retrospective.groups.single.regular.retained_correct_at_risk--;
  },
]) {
  const a = clone(wide), b = clone(narrow);
  change(a, b);
  let failed = false;
  try { stabilityDisplay(a, b); } catch (e) {
    failed = e.message === "Inconsistent public vote evidence";
  }
  expect(failed);
}
console.log({ checks });
