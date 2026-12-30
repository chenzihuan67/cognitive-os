"use strict";

// Synthetic protocol tests only. No subprocess, filesystem or sample data.
const {recover} = require("./resume_checks.cjs");
const evidence = require("./SAMPLING-CHANGES.json");
const paths = ["/fake public/data", "/fake public/checkpoints"];
const previous = evidence.source_seal, seal = "f".repeat(64);
const marker = {previous, seal};
const observed = {falseOrderToWitness: 3, falseOrderToGap: 0,
  gapToWitness: 0, missingToFalseOrder: 0, persistentFalseOrder: 21};
const replay = {pairs: 354, seal, observed};
const unit = {ran: 1, skipped: 0, passed: true};
const lines = ["公开复核 · 118 题", "范围", "普通   29/9   17/6   10/2",
  "严格   13/7   10/6   5/2", "范围不可相加"];
let checks = 0;
function expect(ok) {
  checks++;
  if (!ok) throw new Error("failed synthetic check " + checks);
}

function attempt(opts = {}, args = paths) {
  const files = [], calls = [];
  function exists(root, name) {
    files.push([paths.indexOf(root), name]);
    return !opts.missing?.includes(name);
  }
  function run(runtime, argv) {
    calls.push([runtime, ...argv]);
    if (runtime === "node") {
      const [script, flag] = argv;
      if (script === "project_lab/test_sampling_changes.cjs") {
        if (opts.timeout) throw Object.assign(new Error(paths[0]), {code: "ETIMEDOUT"});
        return JSON.stringify(opts.sampling ?? evidence.test);
      }
      if (script === "project_lab/sampling_changes.cjs") return JSON.stringify(evidence.counts_only);
      if (script === "project_lab/test_agreement_review.cjs") return "{ checks: 51 }\n";
      if (script === "project_lab/agreement_review.cjs" && flag === "--stability") {
        return (opts.lines ?? lines).join("\n");
      }
      throw new Error("unexpected Node command");
    }
    if (runtime !== "python3" || argv.slice(0, 3).join(" ") !== "-I -B -c") {
      throw new Error("unexpected interpreter");
    }
    if (opts.noPython) throw Object.assign(new Error(paths[1]), {code: "ENOENT"});
    const [, , , program, arg] = argv;
    if (program.includes("unittest")) {
      if (arg.endsWith(".test_false_order_may_turn_into_a_gap_not_a_witness")) {
        return JSON.stringify(opts.transition ?? unit);
      }
      if (arg.endsWith(".test_same_clip_sound_and_speech_have_separate_rights_after_reopen")) {
        return JSON.stringify(opts.grants ?? unit);
      }
    }
    if (program.includes("project_lab.sampling_replay") && arg === paths[0] &&
        argv[5] === paths[1]) {
      if (argv.length === 6) return JSON.stringify(opts.marker ?? marker);
      if (argv.length === 8 && argv[6] === "--seal" && argv[7] === seal) {
        return JSON.stringify(opts.replay ?? replay);
      }
    }
    throw new Error("unexpected Python command");
  }
  const report = recover(args, run, exists);
  return {report, files, calls};
}

const full = attempt();
expect(full.report.status === "pass" && full.calls.length === 8);
expect(full.files.length === 69 && new Set(full.files.map(x => x.join("/"))).size === 69);
expect(full.files.filter(([k, n]) => k === 0 && n.startsWith("state-ref/")).length === 34);
expect(full.files.filter(([k, n]) => k === 1 && n !== "video_981.json").length === 33);
expect(full.files.some(([k, n]) => k === 0 && n === "state-ref/video_981.json"));
expect(!JSON.stringify(full.report).includes("fake public"));
expect(!JSON.stringify(full.report).includes(seal));
for (const args of [["--only=all"], [paths[0]], ["relative", paths[1]], [...paths, "--seal"]]) {
  const r = attempt({}, args);
  expect(r.report.status === "invalid_arguments" && !r.calls.length && !r.files.length);
}
const absent = attempt({}, []);
expect(absent.report.status === "incomplete" && absent.calls.length === 6 && !absent.files.length);
expect(absent.report.results.replay.status === "needs_public_cache");
const missing = attempt({missing: ["challenge_sound_localisation_valid_annotations.json",
  "state-ref/video_981.json", full.files.find(([k]) => k === 1)[1]]});
expect(missing.calls.length === 6 && missing.report.results.replay.status === "incomplete_cache");
expect(Object.values(missing.report.results.replay.missing).join() === "1,1,1");
const partial = attempt({timeout: true, transition: {...unit, ran: 0},
  grants: {...unit, skipped: 1}});
expect(partial.report.status === "incomplete");
expect(partial.report.results.sampling.status === "timeout");
expect(partial.report.results.agreement.status === "pass");
expect(partial.report.results.transition.status === "failed");
expect(partial.report.results.grants.status === "skipped");
expect(partial.report.results.replay.status === "pass");
expect(!JSON.stringify(partial.report).includes("fake public"));
expect(attempt({noPython: true}).report.results.grants.status === "missing_runtime");
expect(attempt({grants: {...unit, passed: false}}).report.results.grants.status === "failed");
expect(attempt({lines: lines.slice(1)}).report.results.agreement.status === "failed");
expect(attempt({sampling: {...evidence.test, nested: 0}}).report.results.sampling.status === "failed");
const only = ["--only=replay", ...paths];
expect(attempt({}, only).report.status === "selected_pass");
const grants = attempt({}, ["--only=grants"]);
expect(grants.calls.length === 1 && !grants.files.length && grants.report.status === "selected_pass");
for (const bad of [{seal}, {previous}, {previous, seal: previous}, {previous, seal: "abc"}]) {
  const r = attempt({marker: bad}, only);
  expect(r.calls.length === 1 && r.report.results.replay.status === "failed");
}
for (const bad of [{...replay, seal: previous}, {...replay, pairs: 353},
  ...[{note: paths[0]}, {gapToWitness: 3}, {falseOrderToGap: 1, falseOrderToWitness: 2},
    {persistentFalseOrder: 20}, {falseOrderToWitness: "3"}, {gapToWitness: 0.5}]
    .map(x => ({...replay, observed: {...observed, ...x}}))]) {
  const r = attempt({replay: bad}, only);
  expect(r.report.results.replay.status === "failed" && !JSON.stringify(r.report).includes(paths[0]));
}
console.log(JSON.stringify({synthetic: true, checks}));
