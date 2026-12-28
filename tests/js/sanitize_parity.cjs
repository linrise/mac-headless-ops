/*
 * Run docs/assets/demo.js's sanitize scanner under Node for the Python parity
 * test (tests/test_pages_demo.py).
 *
 * stdin:  {"rules": [...], "cases": [{"id", "text", "denylist"?}, ...]}
 * stdout: {"results": [{"id", "findings": [...], "summary": "..."}, ...]}
 */
"use strict";

const path = require("path");

const demo = require(path.resolve(__dirname, "..", "..", "docs", "assets", "demo.js"));

let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => {
  input += chunk;
});
process.stdin.on("end", () => {
  const payload = JSON.parse(input);
  const rules = demo.compileRules(payload.rules);
  const results = payload.cases.map((item) => {
    const denylist = demo.parseDenylist(item.denylist || "");
    const findings = demo.scanText(item.text, rules, denylist).map((finding) => ({
      line: finding.line,
      rule: finding.rule,
      message: finding.message,
      excerpt: finding.excerpt,
    }));
    return {
      id: item.id,
      findings: findings,
      summary: demo.summaryLine(demo.scanText(item.text, rules, denylist)),
    };
  });
  process.stdout.write(JSON.stringify({ results: results }));
});
