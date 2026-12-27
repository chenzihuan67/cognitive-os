"use strict";

// Offline review of public counters. No predictions, example selection or model calls.
const groups = { pairs: 32, patterns: 12, single: 32, transfer: 16 };
const labels = { pairs: "成对场景", patterns: "模式", single: "单个场景", transfer: "迁移" };
const encoders = ["openclip32", "siglip"];
const outcomes = ["correct", "wrong", "held"];
const phases = ["before", "after"];
const rules = ["regular", "strict"];

function check(ok) {
  if (!ok) throw new Error("Inconsistent public vote evidence");
}

function exact(row, keys) {
  check(row && typeof row === "object" && !Array.isArray(row));
  check(Object.keys(row).length === keys.length && keys.every(k => Object.hasOwn(row, k)));
}

function counts(row, keys, n) {
  exact(row, keys);
  for (const value of Object.values(row)) {
    check(Number.isSafeInteger(value) && value >= 0 && value <= n);
  }
}

function sum(items) {
  return items.reduce((total, n) => total + n, 0);
}

function cell(row, n) {
  check(Number.isSafeInteger(n) && n > 0 && n <= 32);
  exact(row, ["agreement", "different_wrong", "nonempty_conflicts", "paired",
              "per_encoder", "questions", "same_wrong"]);
  check(row.questions === n);
  counts(row.agreement, outcomes, n);
  const pairs = row.paired;
  counts(pairs, outcomes.flatMap(a => outcomes.map(b => a + "_" + b)), n);
  check(sum(Object.values(pairs)) === n);
  exact(row.per_encoder, encoders);
  for (const [index, key] of encoders.entries()) {
    const side = row.per_encoder[key];
    counts(side, outcomes, n);
    for (const a of outcomes) {
      const marginal = sum(outcomes.map(b => pairs[index ? b + "_" + a : a + "_" + b]));
      check(side[a] === marginal);
    }
  }

  // Two incorrect answers may disagree. Only equal nonempty labels are returned.
  const { correct, wrong, held } = row.agreement;
  const different = row.different_wrong;
  check(Number.isSafeInteger(different) && different >= 0);
  check(row.same_wrong === wrong && wrong + different === pairs.wrong_wrong);
  check(correct === pairs.correct_correct && correct + wrong + held === n);
  const conflicts = pairs.correct_wrong + pairs.wrong_correct + different;
  check(conflicts === row.nonempty_conflicts && conflicts <= held);
  return { correct, sameWrong: wrong, held, conflicts };
}

function phase(row, n) {
  exact(row, [...rules, "withheld_by"]);
  const regular = cell(row.regular, n);
  const strict = cell(row.strict, n);
  const reasons = row.withheld_by;
  exact(reasons, [...encoders, "both"]);
  for (const source of Object.values(reasons)) counts(source, ["correct", "wrong"], n);
  const lost = key => sum(Object.values(reasons).map(r => r[key]));
  check(regular.correct - strict.correct === lost("correct"));
  check(regular.sameWrong - strict.sameWrong === lost("wrong"));
  check(strict.held - regular.held === lost("correct") + lost("wrong"));
  return { regular, strict };
}

function review(votes) {
  exact(votes, ["committed", "model_calls", "order", "prior", "questions", "scores", "seal"]);
  check(votes.questions === 92 && votes.committed === false && votes.model_calls === 0);
  check(Array.isArray(votes.order) && votes.order.length === 2 &&
        encoders.every((e, i) => votes.order[i] === e));
  check(votes.seal === "ac09e3b146235e5586afde4726575910f764a3cfd5deaa454fb867bb3c2568f8");
  check(votes.prior === "1073fafe060a770a7dae7f9f664f1a57fe0236edcd859a6b95344c63bd9de7a3");
  exact(votes.scores, Object.keys(groups));
  const rows = {};
  for (const [name, n] of Object.entries(groups)) {
    const record = votes.scores[name];
    exact(record, phases);
    rows[name] = { n, before: phase(record.before, n), after: phase(record.after, n) };
  }
  const totals = {};
  for (const when of phases) {
    totals[when] = {};
    for (const rule of rules) {
      const total = totals[when][rule] = {};
      for (const key of ["correct", "sameWrong", "held", "conflicts"]) {
        total[key] = sum(Object.values(rows).map(row => row[when][rule][key]));
      }
    }
  }
  // Within a fixed group the sets of wrong answers can overlap only this much.
  // Totals alone never identify the actual questions that changed.
  const possiblePersistent = {};
  for (const rule of rules) {
    let min = 0, max = 0;
    for (const row of Object.values(rows)) {
      const x = row.before[rule].sameWrong, y = row.after[rule].sameWrong;
      min += Math.max(0, x + y - row.n);
      max += Math.min(x, y);
    }
    possiblePersistent[rule] = { min, max };
  }
  return { rows, totals, possiblePersistent };
}

function display(votes) {
  const { rows, totals, possiblePersistent } = review(votes);
  const lines = ["公开复核 · 同一组 92 题 · 两个编码器答得一样也可能都错"];
  for (const when of phases) {
    lines.push(when === "before" ? "增补前" : "增补后");
    for (const rule of rules) {
      const { correct, sameWrong, held, conflicts } = totals[when][rule];
      lines.push("  " + (rule === "regular" ? "普通" : "严格") +
        "  作答 " + (correct + sameWrong) + "/92，同答却错 " + sameWrong +
        "，暂缓 " + held + "，其中双侧有答案但冲突 " + conflicts);
    }
  }
  lines.push("增补后，严格规则下同答却错的题数 / 已作答数");
  for (const [name, row] of Object.entries(rows)) {
    const { correct, sameWrong } = row.after.strict;
    const answered = correct + sameWrong;
    const result = answered ? sameWrong + "/" + answered : "全部暂缓，无法计算已答错误率";
    lines.push("  " + labels[name] + "（" + row.n + " 题）  " + result);
  }
  const { min, max } = possiblePersistent.strict;
  lines.push("仅凭分组总数，严格规则前后均错的题数只能限定在 " + min + " 至 " + max + " 之间。");
  lines.push("不同阶段和规则使用同一批题，不能相加。此工具仅读取公开计数，不采纳答案。");
  return lines.join("\n");
}

module.exports = { cell, review, display };
if (require.main === module) {
  console.log(display(require("./OWNER-CONTROLS.json").initial.votes));
}
