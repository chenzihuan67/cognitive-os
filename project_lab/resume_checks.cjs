"use strict";

// Offline Linux recovery. Only fixed project programs run; no installation,
// repository writes, environment discovery or persistent task state.
const reference = require("./SAMPLING-CHANGES.json");
const split = require("./state_split.json");
const stages = ["sampling", "agreement", "transition", "grants", "replay"];
const tests = {
  transition: "project_lab.test_event_paths.SamplingReplay." +
    "test_false_order_may_turn_into_a_gap_not_a_witness",
  grants: "project_lab.test_studio_review.Sound." +
    "test_same_clip_sound_and_speech_have_separate_rights_after_reopen",
};

const unittest = [
  "import json,sys,unittest",
  "from pathlib import Path",
  "sys.path.insert(0,str(Path.cwd()))",
  "loader = unittest.TestLoader()",
  "suite = loader.loadTestsFromName(sys.argv[1])",
  "result = unittest.TextTestRunner(verbosity=0).run(suite)",
  "print(json.dumps(dict(ran=result.testsRun, skipped=len(result.skipped),",
  "      passed=result.wasSuccessful() and not loader.errors and not result.expectedFailures)))",
].join("\n");

function valid(ok) {
  if (!ok) throw new Error("invalid_result");
}

function missingInputs(paths, exists) {
  const [data, clocks] = paths;
  const ids = Object.keys(split).filter(k => split[k].group !== "learn");
  valid(ids.length === 34 && ids.includes("video_981") &&
        ids.every(k => /^video_[0-9]+$/.test(k)));
  const missing = (base, names) => names.filter(name => !exists(base, name)).length;
  return {
    reference: missing(data, ids.map(k => "state-ref/" + k + ".json")),
    checkpoints: missing(clocks, ids.filter(k => k !== "video_981").map(k => k + ".json")),
    annotations: missing(data, ["action", "sound"].map(k =>
      "challenge_" + k + "_localisation_valid_annotations.json")),
  };
}

function verifyReplay(record, seal) {
  valid(record.seal === seal && record.pairs === reference.counts_only.pairs);
  const row = record.observed, ranges = reference.counts_only.delta.ranges;
  valid(row && Object.keys(row).length === Object.keys(ranges).length);
  for (const [key, [min, max]] of Object.entries(ranges)) {
    valid(Number.isSafeInteger(row[key]) && row[key] >= min && row[key] <= max);
  }
  // The published marginal bounds are not independently selectable.
  const {falseOrderToGap: gap, falseOrderToWitness: hit, gapToWitness: recovered,
    persistentFalseOrder: same, missingToFalseOrder: added} = row;
  valid(same + gap + hit === 24 && same + added === 21);
  const missingToWitness = 5 - hit - recovered;
  const missingToGap = recovered - gap;
  valid(missingToWitness >= 0 && missingToGap >= 0 &&
        added + missingToWitness + missingToGap === 2);
  return {status: "pass", pairs: record.pairs, observed: row};
}

function check(stage, paths, run, exists) {
  const node = (...args) => run("node", args);
  const python = (...args) => JSON.parse(run("python3", ["-I", "-B", ...args]));
  if (stage === "sampling") {
    const checks = JSON.parse(node("project_lab/test_sampling_changes.cjs"));
    const result = JSON.parse(node("project_lab/sampling_changes.cjs"));
    valid(checks.nested === 8100 && checks.tables === 80 && checks.assertions === 8209);
    valid(result.pairs === 354 && result.delta.tables === 80);
    for (const [k, expected] of Object.entries(reference.counts_only.delta.ranges)) {
      valid(JSON.stringify(result.delta.ranges[k]) === JSON.stringify(expected));
    }
    for (const mode of ["periodic", "marked", "all"]) {
      for (const rule of ["envelope", "noHit"]) {
        const expected = reference.counts_only.rules[mode][rule];
        for (const key of Object.keys(expected)) {
          valid(result.rules[mode][rule][key] === expected[key]);
        }
      }
    }
    return {status: "pass", assertions: checks.assertions};
  }
  if (stage === "agreement") {
    valid(/^\{\s*checks:\s*51\s*\}$/.test(node("project_lab/test_agreement_review.cjs").trim()));
    const report = node("project_lab/agreement_review.cjs", "--stability");
    const rows = report.trim().split(/\r?\n/);
    valid(rows.length === 5 && rows[0].includes("118 题") &&
          rows[2] === "普通   29/9   17/6   10/2" && rows[3] === "严格   13/7   10/6   5/2");
    return {status: "pass", assertions: 51};
  }
  if (Object.hasOwn(tests, stage)) {
    const outcome = python("-c", unittest, tests[stage]);
    valid(outcome.ran === 1 && outcome.passed === true && [0, 1].includes(outcome.skipped));
    return {status: outcome.skipped ? "skipped" : "pass"};
  }
  valid(stage === "replay");
  if (!paths.length) return {status: "needs_public_cache"};
  const missing = missingInputs(paths, exists);
  if (Object.values(missing).some(n => n)) return {status: "incomplete_cache", missing};
  const program = "import os,runpy,sys;sys.path.insert(0,os.getcwd());" +
    "runpy.run_module('project_lab.sampling_replay',run_name='__main__')";
  const invoke = (...args) => python("-c", program, ...paths, ...args);
  const marker = invoke();
  valid(marker.previous === reference.source_seal && marker.seal !== marker.previous &&
    typeof marker.seal === "string" && /^[a-f0-9]{64}$/.test(marker.seal));
  return verifyReplay(invoke("--seal", marker.seal), marker.seal);
}

function recover(argv, run, exists) {
  const args = argv.slice();
  const only = args[0]?.startsWith("--only=") ? args.shift().slice(7) : null;
  if ((only !== null && !stages.includes(only)) ||
      (args.length && (args.length !== 2 || !args.every(x => x.startsWith("/"))))) {
    return {status: "invalid_arguments"};
  }
  const selected = only === null ? stages : [only];
  const results = {};
  for (const stage of selected) {
    try {
      results[stage] = check(stage, args, run, exists);
    } catch (error) {
      const status = error.code === "ENOENT" ? "missing_runtime" :
        error.code === "ETIMEDOUT" ? "timeout" : "failed";
      results[stage] = {status};
    }
  }
  const passed = selected.every(k => results[k].status === "pass");
  return {status: passed ? (only ? "selected_pass" : "pass") : "incomplete", results};
}

module.exports = {recover};
if (require.main === module) {
  const {spawnSync} = require("node:child_process");
  const path = require("node:path");
  const fs = require("node:fs");
  const cwd = path.resolve(__dirname, "..");
  function run(runtime, args) {
    const command = runtime === "node" ? process.execPath : "python3";
    const result = spawnSync(command, args, {cwd, shell: false, encoding: "utf8",
      timeout: 180000, maxBuffer: 1024 * 1024, stdio: ["ignore", "pipe", "pipe"]});
    if (result.error) throw result.error;
    valid(result.status === 0 && !result.signal);
    return result.stdout;
  }
  function exists(root, name) {
    return fs.lstatSync(path.join(root, name), {throwIfNoEntry: false})?.isFile() === true;
  }
  const report = process.platform === "linux" ? recover(process.argv.slice(2), run, exists) :
    {status: "unsupported_platform"};
  console.log(JSON.stringify(report));
  process.exitCode = {pass: 0, selected_pass: 0, invalid_arguments: 2}[report.status] ?? 1;
}
