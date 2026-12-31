"use strict";

// Independent finite checks on the published margins, not new observations.
const {errors, video} = require("./scope_counts.cjs");
const read = () => [
  require("./PROJECT-REVIEW.json"), require("./OMISSION-REVIEW.json"),
  require("./OWNER-CONTROLS.json"), require("./REVIEW-LIFECYCLE.json"),
  require("./NATIVE-RESULTS.json")
];
const [archive, audit, owner, study, receipt] = read();
let checks = 0;
function expect(ok) {
  if (!ok) throw new Error("failed scope check " + (checks + 1));
  checks++;
}

const learning = errors(archive, audit);
let regular = 0, strict = 0, withheld = 0;
for (const [name, row] of Object.entries(audit.retrospective.groups)) {
  // Partition strict held-to-wrong questions over the two possible
  // regular-rule origins. Count all solutions, not just one allocation.
  const a = row.regular, b = row.strict;
  const possible = [];
  for (let shared = 0; shared <= a.held_to_wrong; shared++) {
    for (let fromWrong = 0; fromWrong <= a.full_wrong - b.full_wrong; fromWrong++) {
      if (shared + fromWrong === b.held_to_wrong) possible.push(fromWrong);
    }
  }
  expect(possible.length === 1 && possible[0] === learning.groups[name].reappeared);
  regular += a.full_wrong + a.held_to_wrong;
  strict += b.full_wrong + b.held_to_wrong;
  withheld += b.full_held - a.full_held;
}
const {total} = learning;
expect(regular === total.regularEverWrong && regular === 12);
expect(strict === total.strictEverWrong && strict === 11);
expect(withheld === total.withheldRight + total.withheldWrong && withheld === 18);
expect(total.reappeared === 2 && learning.groups.original.reappeared === 2);
expect(total.withheldRight === 16 && total.withheldWrong === 2);

const timing = video(owner, study, receipt);
expect(timing.newlyComplete === 3 && timing.missingResolved === 15);
expect(timing.test.gainedFirst === 1 && timing.test.gainedSecond === 2);
expect(timing.uncommon.gainedFirst + timing.uncommon.gainedSecond === 0);
expect(timing.firstWitness === 1);
const {n, emptyBothTimes, completeBefore, completeAfter} = timing.clips;
const active = n - emptyBothTimes;
const support = study.overlap.study.sources_with_status.marked;
const coexist = new Set(), affected = new Set();
for (let shared = 0; shared <= Math.min(support.looks_before, support.looks_after); shared++) {
  const mistakes = support.looks_before + support.looks_after - shared;
  for (let both = 0; both <= Math.min(mistakes, support.witnessed); both++) {
    if (mistakes + support.witnessed - both <= active) {
      coexist.add(both);
      affected.add(mistakes);
    }
  }
}
expect(Math.min(...coexist) === timing.witnessAndFalseOrderAtLeast && Math.min(...coexist) === 5);
expect([Math.min(...affected), Math.max(...affected)].join() === timing.clipsWithFalseOrder.join());

// Number clips by whether both windows were complete before, only
// complete after sampling, or still incomplete. The empty clip is last.
let layouts = 0;
const released = new Set(), margins = new Set();
expect(support.interior_gap === 4);
for (let a = 0; a < active; a++)
for (let b = 0; b < a; b++)
for (let c = 0; c < b; c++)
for (let d = 0; d < c; d++) {
  const gaps = [a, b, c, d];
  const old = n - completeBefore + gaps.filter(k => k < completeBefore).length;
  const now = n - completeAfter + gaps.filter(k => k < completeAfter).length;
  margins.add(old + "/" + now);
  released.add(old - now);
  layouts++;
}
expect(layouts === 35960 && margins.size === 14);
expect([...released].sort().join() === "0,1,2,3");
expect([Math.min(...released), Math.max(...released)].join() ===
  timing.clipsLeavingHoldIncludingGaps.join());

function reject(change) {
  const data = JSON.parse(JSON.stringify(read()));
  change(...data);
  let failed = false;
  try {
    errors(data[0], data[1]);
    video(...data.slice(2));
  } catch (e) {
    failed = e.message.startsWith("Inconsistent public");
  }
  expect(failed);
}
reject((a, b) => { b.independent.per_case_overlap.both_held_to_wrong++; });
reject((a, b) => { b.independent.per_case_overlap.both_wrong_throughout--; });
reject((a, b) => {
  // Preserve the global totals but make a group-level origin ambiguous.
  b.retrospective.groups.original.regular.held_to_wrong++;
  b.retrospective.groups.single.regular.held_to_wrong--;
});
reject((a, b, c) => { c.initial.action_clock.seal = "other"; });
reject((a, b, c) => { c.initial.action_clock.groups.test.marked.both--; });
reject((a, b, c, d) => { d.overlap.study.sources_with_status.marked.looks_before--; });
reject((a, b, c, d) => { d.overlap.study.counts.periodic.missing_separate++; });
reject((a, b, c, d, e) => { e.private_material = true; });
reject((a, b, c, d, e) => { e.baseline.replay_seal = "other"; });
reject((a, b, c, d, e) => { e.clock_cross_check.sources["missing_separate->separate"]--; });
reject((a, b, c, d, e) => { e.clock_cross_check.pairs["witnessed->witnessed"] -= 1; });
reject((a, b, c, d, e) => { e.baseline.native.results.replay.observed.falseOrderToGap++; });
console.log(JSON.stringify({checks, layouts, margins: margins.size}));
