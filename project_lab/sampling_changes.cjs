"use strict";

// Retrospective only. No media or label input, matches the pre-existing
// public action_sound plan. The two decision rules are counterfactual.
const seal = "257ea8920ddc7c7eef917c91baf65fafb542bd607f5867f890f483d0aba83a43";
const keys = ["witnessed", "interior_gap", "looks_before", "looks_after",
  "missing_overlap", "separate", "missing_separate"];

function check(ok) {
  if (!ok) throw new Error("Inconsistent public timing counts");
}
function sum(values) {
  return values.reduce((a, b) => a + b, 0);
}
function vector(row) {
  check(row && typeof row === "object" && !Array.isArray(row));
  check(Object.keys(row).every(k => keys.includes(k)));
  return keys.map(k => {
    const n = Object.hasOwn(row, k) ? row[k] : 0;
    check(Number.isSafeInteger(n) && n >= 0 && n <= 354);
    return n;
  });
}

function decisions(row) {
  const [hits, gap, before, after, missing, separate, absent] = vector(row);
  function rule(errors, held) {
    const calls = separate + errors;
    return { calls, errors, held, overlapSeen: hits };
  }
  return {
    envelope: rule(before + after, missing + absent + gap),
    noHit: rule(before + after + gap, missing + absent),
  };
}

// A previously witnessed overlap cannot disappear. Retaining a frame
// before (after) the sound forbids a reversal to after (before). Having
// frames on both sides without a hit can only persist or become a hit.
// These ranges use pair margins, not per-source incidence or hidden IDs.
function bounds(first, next) {
  const [w, g, b, a, m, s, n] = vector(first);
  const [W, G, B, A, M, S, N] = vector(next);
  check(w + g + b + a + m === 76 && W + G + B + A + M === 76);
  check(s + n === 278 && S + N === 278 && s <= S && w <= W && M <= m);
  const ranges = {};
  let tables = 0;
  function record(key, value) {
    const [lo, hi] = ranges[key] || [value, value];
    ranges[key] = [Math.min(lo, value), Math.max(hi, value)];
  }
  // Remaining formerly missing pairs can enter any nonmissing category.
  // Allocate them first, then split the two former false orders into
  // their unchanged, newly witnessed and newly interior outcomes.
  const available = m - M;
  for (let mb = Math.max(0, B - b); mb <= Math.min(available, B); mb++) {
    for (let ma = Math.max(0, A - a); ma <= Math.min(available - mb, A); ma++) {
      const left = available - mb - ma;
      const lostB = b - B + mb;
      const lostA = a - A + ma;
      for (let mg = Math.max(0, left - W + w); mg <= Math.min(left, G); mg++) {
        for (let bg = 0; bg <= Math.min(lostB, G - mg); bg++) {
          const room = G - mg - bg;
          for (let ag = Math.max(0, room - g); ag <= Math.min(room, lostA); ag++) {
            const gapToHit = g - (room - ag);
            const orderToHit = lostB + lostA - bg - ag;
            check(w + gapToHit + orderToHit + left - mg === W);
            record("falseOrderToWitness", orderToHit);
            record("falseOrderToGap", bg + ag);
            record("gapToWitness", gapToHit);
            record("missingToFalseOrder", mb + ma);
            record("persistentFalseOrder", B + A - mb - ma);
            tables++;
          }
        }
      }
    }
  }
  check(tables > 0);
  return { tables, ranges, newlyWitnessed: W - w, newlySeparate: S - s };
}

function review(study) {
  check(study && study.seal === seal && study.model_calls === 0);
  const {periodic, marked, all} = study.counts;
  check(vector(all).join(",") === "76,0,0,0,0,278,0");
  const rules = {};
  for (const name of ["periodic", "marked", "all"]) {
    const counts = vector(study.counts[name]);
    const sources = vector(study.sources_with_status[name]);
    check(sum(counts) === 354);
    check(sources.every((v, i) =>
      v <= Math.min(33, counts[i]) && !!v === !!counts[i]));
    rules[name] = decisions(study.counts[name]);
  }
  const delta = bounds(periodic, marked);
  return { pairs: 354, rules, delta };
}

module.exports = { decisions, bounds, review };
if (require.main === module) {
  console.log(JSON.stringify(review(require("./REVIEW-LIFECYCLE.json").overlap.study), null, 2));
}
