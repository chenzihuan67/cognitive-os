"use strict";

// Fixed public studies only. No Studio requests, sample rows, model calls or new scores.
const {stability} = require("./agreement_review.cjs");

function check(ok) {
  if (!ok) throw new Error("Inconsistent public scope counts");
}

function count(x, n) {
  check(Number.isSafeInteger(x) && x >= 0 && x <= n);
  return x;
}

// A strict answer is the regular answer or a hold on the SAME question.
// No question switches between two labels in these archived predictions.
// Hence strict held-to-wrong questions can only come from regular
// held-to-wrong questions or from regular full-set errors newly withheld.
function errors(archive, audit) {
  const {rows, totals} = stability(archive, audit);
  const groups = {};
  let shared = 0, returned = 0, regularOnly = 0;
  for (const [name, row] of Object.entries(rows)) {
    const {regular: r, strict: s} = audit.retrospective.groups[name];
    const withheldWrong = r.full_wrong - s.full_wrong;
    const withheldRight = r.full_correct - s.full_correct;
    check(s.full_held - r.full_held === withheldWrong + withheldRight);
    const lo = Math.max(0, s.held_to_wrong - withheldWrong);
    const hi = Math.min(r.held_to_wrong, s.held_to_wrong);
    // Never pick one joint table if the published margins are insufficient.
    check(lo === hi);
    const reappeared = s.held_to_wrong - lo;
    const regularEverWrong = row.regular.fullWrong + r.held_to_wrong;
    const strictEverWrong = row.strict.fullWrong + s.held_to_wrong;
    check(strictEverWrong <= regularEverWrong);
    groups[name] = {withheldRight, withheldWrong, reappeared,
      regularEverWrong, strictEverWrong};
    shared += lo;
    returned += reappeared;
    regularOnly += r.held_to_wrong - lo;
  }
  const joint = audit.independent.per_case_overlap;
  const n = audit.retrospective.questions;
  check(joint.both_held_to_wrong === shared && joint.strict_only_held_to_wrong === returned);
  check(joint.regular_only_held_to_wrong === regularOnly &&
    joint.neither_held_to_wrong === n - shared - returned - regularOnly);
  check(joint.both_wrong_throughout === totals.strict.nineWrong);
  const total = {};
  for (const key of Object.keys(groups.original)) {
    total[key] = Object.values(groups).reduce((v, g) => v + g[key], 0);
  }
  return {questions: n, groups, total};
}

function windows(g) {
  const n = count(g.all.pairs, 33);
  check(g.all.both === n && g.all.first === n && g.all.second === n);
  function occupancy(x) {
    check(x.pairs === n);
    const both = count(x.both, n);
    const firstOnly = count(x.first, n) - both;
    const secondOnly = count(x.second, n) - both;
    const neither = n - both - firstOnly - secondOnly;
    check(Math.min(firstOnly, secondOnly, neither) >= 0);
    return {both, firstOnly, secondOnly, neither};
  }
  const before = occupancy(g.periodic), after = occupancy(g.marked);
  // First and second windows are fixed, and retained frames are nested.
  // With no change in the count of empty clips, no empty clip moved.
  check(before.neither === after.neither);
  const gainedFirst = before.secondOnly - after.secondOnly;
  const gainedSecond = before.firstOnly - after.firstOnly;
  check(gainedFirst >= 0 && gainedSecond >= 0);
  return {n, emptyBothTimes: before.neither, completeBefore: before.both,
    completeAfter: after.both, gainedFirst, gainedSecond};
}

function video(owner, lifecycle, native) {
  check(owner.private_material === false && lifecycle.public_and_synthetic_only === true &&
    native.private_material === false && native.format === "cos-native-results/1");
  const clock = owner.initial.action_clock, study = lifecycle.overlap.study;
  const replay = native.baseline.native.results.replay;
  check(clock.seal === "7bfc78e8945a219d6755a0558d579cc99d97769d31536d44275eec88f9c42b86");
  check(study.seal === "257ea8920ddc7c7eef917c91baf65fafb542bd607f5867f890f483d0aba83a43" &&
    native.baseline.source_seal === study.seal && native.baseline.native.status === "pass");
  check(clock.model_calls === 0 && study.model_calls === 0 && native.model_calls === 0);
  check(native.baseline.replay_seal === "1d4d2d95930f00df67877b00efde9b4752281cd1801af79fbb3d7bfb8e437c34");
  check(replay.status === "pass" && replay.pairs === 354);
  const clips = windows(clock.groups.combined);
  const test = windows(clock.groups.test), uncommon = windows(clock.groups.uncommon);
  for (const k of Object.keys(clips)) check(clips[k] === test[k] + uncommon[k]);
  const {n, completeBefore, completeAfter, emptyBothTimes} = clips;
  const {sources_total: size, pairs, sources} = native.clock_cross_check;
  const {periodic: before, marked: after, all} = study.sources_with_status;
  check(n === 33 && n === size && all.witnessed === n && all.separate === n);
  check(study.counts.all.witnessed === 76 && study.counts.all.separate === 278);
  check(replay.observed.falseOrderToGap === 0 && replay.observed.gapToWitness === 0 &&
    replay.observed.missingToFalseOrder === 0);
  // Every clip has a sound event. Pairing every sound with BOTH action
  // windows makes "at least one missing frame window" a clip count.
  const kinds = ["interior_gap", "looks_before", "looks_after", "missing_overlap",
    "missing_separate", "separate", "witnessed"];
  const allowed = new Set(kinds.map(k => k + "->" + k));
  for (const key of ["looks_before->witnessed", "looks_after->witnessed",
    "missing_overlap->witnessed", "missing_separate->separate"]) allowed.add(key);
  check(Object.keys(pairs).length === allowed.size && Object.keys(sources).length === allowed.size);
  const sum = (keys, row) => keys.reduce((v, k) => v + row[k], 0);
  for (const k of allowed) {
    const amount = count(pairs[k], 354);
    check(count(sources[k], Math.min(n, amount)) > 0);
  }
  check(sum([...allowed], pairs) === 354);
  for (const k of kinds) {
    for (const [mode, index] of [["periodic", 0], ["marked", 1]]) {
      const keys = [...allowed].filter(key => key.split("->")[index] === k);
      check(sum(keys, pairs) === study.counts[mode][k]);
      const support = count(study.sources_with_status[mode][k], n);
      check(support >= Math.max(...keys.map(key => sources[key])) &&
        support <= sum(keys, sources));
    }
  }
  for (const mode of ["periodic", "marked"]) {
    const c = study.counts[mode];
    check(c.separate + c.missing_separate === study.counts.all.separate);
    check(sum(kinds, c) === replay.pairs);
  }
  const improved = completeAfter - completeBefore;
  // Each of these transitions needs a newly occupied action window.
  // In this cohort the number of affected clips equals the number
  // gaining a second occupied window. The two source counts can overlap.
  const gainedSeparate = sources["missing_separate->separate"];
  const gainedOverlap = sources["missing_overlap->witnessed"];
  check(gainedSeparate === improved && gainedOverlap <= improved);
  const missingResolved = pairs["missing_overlap->witnessed"] +
    pairs["missing_separate->separate"];
  const gaps = sources["interior_gap->interior_gap"];
  const covered = n - emptyBothTimes;
  check(before.missing_separate === n - completeBefore &&
    after.missing_separate === n - completeAfter);
  const minMistakes = Math.max(after.looks_before, after.looks_after);
  const maxMistakes = Math.min(covered, after.looks_before + after.looks_after);
  check(after.witnessed >= before.witnessed && after.witnessed <= covered);
  check(replay.observed.falseOrderToWitness ===
    pairs["looks_before->witnessed"] + pairs["looks_after->witnessed"]);
  check(replay.observed.persistentFalseOrder ===
    pairs["looks_before->looks_before"] + pairs["looks_after->looks_after"]);
  // A persistent internal gap needs at least one retained frame, so it
  // cannot occur in the clips with neither window. Locations are unknown.
  const stillMissingOne = covered - completeAfter;
  check(gaps <= covered && minMistakes <= maxMistakes);
  const releasedMin = improved - Math.min(improved, gaps);
  const releasedMax = improved - Math.max(0, gaps - completeBefore - stillMissingOne);
  return {clips, test, uncommon, missingResolved, newlyComplete: improved,
    firstWitness: after.witnessed - before.witnessed,
    clipsWithFalseOrder: [minMistakes, maxMistakes],
    witnessAndFalseOrderAtLeast: Math.max(0, after.witnessed + minMistakes - covered),
    clipsLeavingHoldIncludingGaps: [releasedMin, releasedMax]};
}

module.exports = {errors, video};
if (require.main === module) {
  const learning = errors(require("./PROJECT-REVIEW.json"), require("./OMISSION-REVIEW.json"));
  const timing = video(require("./OWNER-CONTROLS.json"), require("./REVIEW-LIFECYCLE.json"),
    require("./NATIVE-RESULTS.json"));
  console.log(JSON.stringify({learning, timing}, null, 2));
}
