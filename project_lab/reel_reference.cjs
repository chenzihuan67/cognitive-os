"use strict";

// Synthetic reference only. Integer ticks are tagged by source, cut and
// owner grant. No production data, media decoder or authorization interface.
const fixture = require("./REEL-FIXTURES.json");

function requireValid(ok) {
  if (!ok) throw new Error("Invalid synthetic fixture");
}

function tickRange(a, b) {
  requireValid(Number.isInteger(a) && Number.isInteger(b) && 0 <= a && a < b && b <= 32);
  return Array.from({ length: b - a }, (_, k) => a + k);
}

function split(points, length) {
  const edges = [0, ...points, length];
  return edges.slice(1).map((stop, i) => [edges[i], stop]);
}

function label(length, ranges) {
  requireValid(ranges.length >= 1 && ranges.length <= 32);
  const tags = Array(length).fill(-1);
  ranges.forEach(([start, stop], tag) => {
    for (const t of tickRange(start, stop)) {
      requireValid(t < length && tags[t] === -1);
      tags[t] = tag;
    }
  });
  return tags;
}

function count(parts, cuts, grants) {
  requireValid(parts.length === 2 && grants.length === 2);
  const windows = label(32, cuts);
  const totals = { indexed_cues: 0, frame_covered_cues: 0, partial_frame_cues: 0,
                   unobserved_cues: 0, interior_gap_cues: 0 };
  parts.forEach(({ frames, cues }, i) => {
    const local = label(16, grants[i]);
    const tags = local.map((permit, t) => {
      const cut = windows[i * 16 + t];
      if (cut < 0) return null;
      requireValid(permit >= 0);
      return cut + "/" + permit;
    });
    // Reset the raster at the physical join even if both local IDs are 0.
    const visible = Array(16).fill(false);
    function inside(ticks) {
      requireValid(ticks.at(-1) < 16);
      return tags[ticks[0]] !== null && ticks.every(t => tags[t] === tags[ticks[0]]);
    }
    for (const [a, b] of frames) {
      const ticks = tickRange(a, b);
      if (inside(ticks)) for (const t of ticks) visible[t] = true;
    }
    for (const [a, b] of cues) {
      const ticks = tickRange(a, b);
      if (!inside(ticks)) continue;
      totals.indexed_cues++;
      if (ticks.every(t => visible[t])) totals.frame_covered_cues++;
      else if (ticks.some(t => visible[t])) totals.partial_frame_cues++;
      else {
        totals.unobserved_cues++;
        const before = visible.some((v, t) => v && t < a && tags[t] === tags[a]);
        const after = visible.some((v, t) => v && t >= b && tags[t] === tags[a]);
        if (before && after) totals.interior_gap_cues++;
      }
    }
  });
  return totals;
}

// Each row is also a compact, deterministic fixture for a later Python
// comparison. Each part occupies 16 ticks. Grants use part-local ticks.
function request(cutPoints, grantPoints) {
  const cuts = split(cutPoints, 32);
  const grants = [split(grantPoints.filter(t => t < 16), 16),
                  split(grantPoints.filter(t => t > 16).map(t => t - 16), 16)];
  return { cuts, grants, expected: count(fixture.parts, cuts, grants) };
}

function boundaries() {
  return fixture.edge_cases.flatMap(left => fixture.edge_cases.map(right =>
    request(left.split, right.split)));
}

module.exports = { count, request, boundaries };
if (require.main === module) {
  console.log(JSON.stringify({ fixture, boundaries: boundaries() }));
}
