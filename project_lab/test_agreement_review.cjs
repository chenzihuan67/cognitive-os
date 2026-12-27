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
console.log({ checks });
