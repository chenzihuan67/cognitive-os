"use strict";
const { count, request, boundaries } = require("./reel_reference.cjs");
const { parts, cuts_through_cues, covered_control, partial_control } = require("./REEL-FIXTURES.json");
let checks = 0;
function expect(ok) {
  if (!ok) throw new Error("Unexpected tick coverage");
  checks++;
}
const all = [[0, 32]], both = [[[0, 16]], [[0, 16]]];

// Hand-enumerated control: split either boundary frame in two and the
// outer cue in that source loses a witness. The opposite part cannot help.
const grid = [[4, 3, 3, 2], [3, 3, 2, 2], [3, 2, 3, 2], [2, 2, 2, 2]];
for (const [i, sample] of boundaries().entries()) {
  const r = sample.expected;
  expect(r.interior_gap_cues === grid[Math.floor(i / 4)][i % 4] &&
         r.indexed_cues === 4 && r.unobserved_cues === 4 &&
         !r.partial_frame_cues && !r.frame_covered_cues);
}

// Check one gap, neither gap, and two gaps incl. a split across a cue.
for (let a = 0; a < 16; a++) {
  for (let b = 0; b < 16; b++) {
    const marks = [...(a ? [a] : []), ...(b ? [16 + b] : [])];
    const ref = request(marks, []);
    const viaGrants = request([], marks);
    const repeated = request(marks, marks);
    const expected = JSON.stringify(ref.expected);
    expect(expected === JSON.stringify(viaGrants.expected) &&
           expected === JSON.stringify(repeated.expected));
    const left = count(parts, [[0, 16]], viaGrants.grants);
    const right = count(parts, [[16, 32]], viaGrants.grants);
    expect(Object.keys(ref.expected).every(k => left[k] + right[k] === ref.expected[k]));
    expect(ref.expected.indexed_cues === 4 - marks.filter(x => cuts_through_cues.includes(x)).length);
  }
}

// Force a physical join and a split exactly at the same instant.
expect(JSON.stringify(request([16], []).expected) === JSON.stringify(request([], []).expected));
const onlyRight = count(parts, [[16, 32]], [[[0, 1]], both[1]]);
expect(onlyRight.indexed_cues === 2 && onlyRight.interior_gap_cues === 2);
const touching = count(parts, [[0, 15], [15, 17], [17, 32]], both);
expect(touching.indexed_cues === 4 && touching.interior_gap_cues === 2);

const mixed = [{ ...parts[0], cues: [...covered_control, ...partial_control] }, parts[1]];
const control = count(mixed, all, both);
expect(control.indexed_cues === 6 && control.frame_covered_cues === 2 &&
       control.partial_frame_cues === 2 && control.interior_gap_cues === 2);
for (const grants of [[[[0, 15]], both[1]], [both[0], [[1, 16]]],
                     [[[0, 12], [13, 16]], both[1]], [both[0], [[0, 7], [6, 16]]]]) {
  let refused = false;
  try { count(parts, all, grants); } catch (e) { refused = e.message === "Invalid synthetic fixture"; }
  expect(refused);
}
console.log({ checks, seamPairs: 16, placements: 256 });
