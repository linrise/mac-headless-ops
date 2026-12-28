/*
 * mac-headless-ops — static demo logic (browser only, no dependencies).
 *
 * The doctor samples and the sanitize rules are embedded in index.html as
 * JSON data blocks; this file renders them. Nothing here talks to the network.
 *
 * The scanning functions mirror `mac_headless_ops.sanitize` rule for rule and
 * are exercised against the Python implementation by tests/test_pages_demo.py.
 */
(function (root) {
  "use strict";

  var SUMMARY_KEYS = ["ok", "warn", "fail", "skip"];
  var STATUS_LABELS = { ok: "OK", warn: "WARN", fail: "FAIL", skip: "SKIP" };
  var STATUS_RANK = { skip: 0, ok: 1, warn: 2, fail: 3 };
  var EXCERPT_WIDTH = 24;

  // ------------------------------------------------------------------
  // text helpers (mirroring mac_headless_ops.sanitize)
  // ------------------------------------------------------------------

  function splitLines(text) {
    if (text === undefined || text === null) return [];
    var normalized = String(text)
      .replace(/\r\n/g, "\n")
      .replace(/[\r\v\f\u2028\u2029]/g, "\n");
    var lines = normalized.split("\n");
    if (lines.length && lines[lines.length - 1] === "") lines.pop();
    return lines;
  }

  function padRight(value, width) {
    var text = String(value);
    while (text.length < width) text += " ";
    return text;
  }

  function excerpt(line, start, end, width) {
    var context = width || EXCERPT_WIDTH;
    var left = Math.max(0, start - context);
    var right = Math.min(line.length, end + context);
    var before = line.slice(left, start);
    var after = line.slice(end, right);
    var prefix = left > 0 ? "..." : "";
    var suffix = right < line.length ? "..." : "";
    return prefix + before.trim() + "***" + after.trim() + suffix;
  }

  function compileRules(ruleDefs) {
    return (ruleDefs || []).map(function (def) {
      return {
        id: def.id,
        description: def.description,
        pattern: new RegExp(def.source, def.flags || "g"),
      };
    });
  }

  function parseDenylist(text) {
    var terms = [];
    splitLines(text || "").forEach(function (raw) {
      var line = raw.trim();
      if (!line || line.charAt(0) === "#") return;
      terms.push(line);
    });
    return terms;
  }

  function scanText(text, rules, denylist) {
    var compiled = rules || [];
    var terms = (denylist || []).map(function (term) {
      return { lower: term.toLowerCase(), term: term };
    });
    var findings = [];
    splitLines(text).forEach(function (line, index) {
      var number = index + 1;
      compiled.forEach(function (rule) {
        var pattern = rule.pattern;
        pattern.lastIndex = 0;
        var match;
        while ((match = pattern.exec(line)) !== null) {
          var length = match[0].length;
          findings.push({
            path: "pasted.txt",
            line: number,
            rule: rule.id,
            message: rule.description,
            excerpt: excerpt(line, match.index, match.index + length),
          });
          if (length === 0) pattern.lastIndex += 1;
        }
      });
      var lowered = line.toLowerCase();
      terms.forEach(function (item) {
        var at = lowered.indexOf(item.lower);
        if (at >= 0) {
          findings.push({
            path: "pasted.txt",
            line: number,
            rule: "denylist",
            message: "reserved project term",
            excerpt: excerpt(line, at, at + item.term.length),
          });
        }
      });
    });
    return findings;
  }

  function countFindings(findings) {
    var counts = {};
    findings.forEach(function (finding) {
      counts[finding.rule] = (counts[finding.rule] || 0) + 1;
    });
    return counts;
  }

  function summaryLine(findings) {
    var files = "1 file(s)";
    if (!findings.length) return "no findings in " + files;
    var counts = countFindings(findings);
    var parts = Object.keys(counts)
      .sort()
      .map(function (rule) {
        return rule + " " + counts[rule];
      });
    return findings.length + " finding(s) in " + files + "  (" + parts.join(", ") + ")";
  }

  function renderScanText(findings) {
    var lines = ["macops sanitize  (paste: pasted.txt, 1 files)", ""];
    var locations = findings.map(function (finding) {
      return finding.path + ":" + finding.line;
    });
    var widthLocation = locations.reduce(function (widest, value) {
      return Math.max(widest, value.length);
    }, 0);
    var widthRule = findings.reduce(function (widest, finding) {
      return Math.max(widest, finding.rule.length);
    }, 0);
    findings.forEach(function (finding, index) {
      lines.push(
        "FAIL  " +
          padRight(locations[index], widthLocation) +
          "  " +
          padRight(finding.rule, widthRule) +
          "  " +
          finding.message +
          "  [" +
          finding.excerpt +
          "]"
      );
    });
    lines.push("");
    lines.push("Summary: " + summaryLine(findings));
    return lines.join("\n");
  }

  // ------------------------------------------------------------------
  // doctor reports
  // ------------------------------------------------------------------

  function worstOf(counts) {
    if (counts.fail > 0) return "fail";
    if (counts.warn > 0) return "warn";
    if (counts.ok > 0) return "ok";
    return "skip";
  }

  function normalizeReport(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      throw new Error("expected a JSON object");
    }
    if (!Array.isArray(raw.checks) || raw.checks.length === 0) {
      throw new Error("expected a non-empty 'checks' array");
    }
    var counts = { ok: 0, warn: 0, fail: 0, skip: 0 };
    var checks = raw.checks.map(function (check, index) {
      if (!check || typeof check !== "object") {
        throw new Error("check #" + (index + 1) + " is not an object");
      }
      if (typeof check.id !== "string" || !check.id) {
        throw new Error("check #" + (index + 1) + " has no 'id'");
      }
      var status = String(check.status || "").toLowerCase();
      if (!Object.prototype.hasOwnProperty.call(counts, status)) {
        throw new Error("check '" + check.id + "' has an unknown status: " + check.status);
      }
      counts[status] += 1;
      return {
        id: check.id,
        title: typeof check.title === "string" ? check.title : "",
        status: status,
        detail: typeof check.detail === "string" ? check.detail : "",
        hint: typeof check.hint === "string" ? check.hint : "",
        data: check.data && typeof check.data === "object" ? check.data : null,
      };
    });
    var worst =
      typeof raw.worst === "string" && STATUS_RANK[raw.worst] !== undefined
        ? raw.worst
        : worstOf(counts);
    var exitCode = typeof raw.exit_code === "number" ? raw.exit_code : worst === "fail" ? 1 : 0;
    return {
      tool: typeof raw.tool === "string" ? raw.tool : "macops",
      version: typeof raw.version === "string" ? raw.version : "",
      generated_at: typeof raw.generated_at === "string" ? raw.generated_at : "",
      platform: typeof raw.platform === "string" ? raw.platform : "",
      hardware: typeof raw.hardware === "string" ? raw.hardware : "",
      summary: counts,
      worst: worst,
      exit_code: exitCode,
      checks: checks,
    };
  }

  // ------------------------------------------------------------------
  // synthetic sample for the sanitize scanner
  // ------------------------------------------------------------------

  /**
   * Assemble a deliberately leaky sample at runtime.
   *
   * Building the fake values out of pieces keeps this file clean under the
   * scanner it demonstrates: the patterns match the joined text, not source.
   */
  function syntheticSample() {
    var fakeToken = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2";
    var fakeIp = ["10", "4", "5", "6"].join(".");
    var fakeEmail = "ops" + "@" + "example.invalid";
    var fakePhone = ["010", "1234", "5678"].join("-");
    var fakeRrn = ["900101", "1234567"].join("-");
    var fakeHome = ["", "Users", "demo", "Library", "Logs", "server.log"].join("/");
    var fakeTunnel = "quick" + "-" + "tunnel." + "serveo" + ".net";
    var fakeKey = "-----BEGIN " + "PRIVATE KEY-----";
    return [
      "# Synthetic deployment notes — every value below is fake",
      "",
      "token = " + fakeToken,
      "host is " + fakeIp,
      "mail " + fakeEmail,
      "call " + fakePhone,
      "resident id " + fakeRrn,
      "logs in " + fakeHome,
      "share https://" + fakeTunnel + "/demo",
      "api key: " + fakeKey,
      "",
      "# These are safe and stay clean:",
      "bind 127.0.0.1 and 0.0.0.0",
      "docs may use 198.51.100.9",
      "end of sample",
    ].join("\n");
  }

  // ------------------------------------------------------------------
  // DOM (browser only)
  // ------------------------------------------------------------------

  function element(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function readJsonBlock(id) {
    var block = document.getElementById(id);
    if (!block) throw new Error("missing JSON block: #" + id);
    return JSON.parse(block.textContent);
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    return Promise.reject(new Error("clipboard unavailable"));
  }

  function renderDoctorSummary(container, report) {
    clear(container);

    var top = element("div", "summary-top");
    top.appendChild(
      element("span", "pill worst-" + report.worst, "worst: " + STATUS_LABELS[report.worst])
    );
    top.appendChild(
      element(
        "span",
        "pill exit-" + (report.exit_code === 0 ? "0" : "1"),
        "exit code " + report.exit_code
      )
    );
    var context = [report.platform, report.hardware].filter(Boolean).join(" · ");
    if (context) top.appendChild(element("span", "meta", context));
    if (report.generated_at) {
      top.appendChild(element("span", "meta", "generated " + report.generated_at));
    }
    container.appendChild(top);

    var counts = element("div", "counts");
    SUMMARY_KEYS.forEach(function (key) {
      var item = element("span", "count count-" + key);
      item.appendChild(element("strong", null, report.summary[key]));
      item.appendChild(document.createTextNode(" " + key));
      counts.appendChild(item);
    });
    container.appendChild(counts);
  }

  function renderDoctorChecks(list, report) {
    clear(list);
    report.checks.forEach(function (check) {
      var item = element("li", "check check-" + check.status);

      var head = element("div", "check-head");
      head.appendChild(element("span", "badge badge-" + check.status, STATUS_LABELS[check.status]));
      head.appendChild(element("code", "check-id", check.id));
      if (check.title) head.appendChild(element("span", "check-title", check.title));
      item.appendChild(head);

      if (check.detail) item.appendChild(element("p", "check-detail", check.detail));

      if (check.hint) {
        var hint = element("p", "check-hint");
        hint.appendChild(element("span", "hint-label", "hint"));
        hint.appendChild(element("code", "hint-code", check.hint));
        var button = element("button", "copy-btn", "Copy");
        button.type = "button";
        button.addEventListener("click", function () {
          copyText(check.hint).then(
            function () {
              button.textContent = "Copied";
              window.setTimeout(function () {
                button.textContent = "Copy";
              }, 1400);
            },
            function () {
              button.textContent = "Copy failed";
            }
          );
        });
        hint.appendChild(button);
        item.appendChild(hint);
      }

      if (check.data) {
        var details = element("details", "check-data");
        details.appendChild(element("summary", null, "data"));
        details.appendChild(element("pre", "check-data-pre", JSON.stringify(check.data)));
        item.appendChild(details);
      }

      list.appendChild(item);
    });
  }

  function renderSanitizeResult(findings, output, summary) {
    clear(summary);
    var clean = findings.length === 0;
    summary.appendChild(
      element(
        "span",
        "pill " + (clean ? "worst-ok" : "worst-fail"),
        clean ? "clean · exit 0" : "findings · exit 1"
      )
    );
    var counts = countFindings(findings);
    Object.keys(counts)
      .sort()
      .forEach(function (rule) {
        summary.appendChild(element("span", "chip", rule + " " + counts[rule]));
      });
    output.textContent = renderScanText(findings);
    output.className = "raw " + (clean ? "raw-clean" : "raw-fail");
  }

  function renderRuleReference(list, ruleDefs) {
    clear(list);
    (ruleDefs || []).forEach(function (def) {
      var item = element("li", "rule-item");
      item.appendChild(element("code", "rule-id", def.id));
      item.appendChild(element("span", "rule-desc", def.description));
      item.appendChild(element("code", "rule-pattern", def.source));
      list.appendChild(item);
    });
    var custom = element("li", "rule-item");
    custom.appendChild(element("code", "rule-id", "denylist"));
    custom.appendChild(
      element("span", "rule-desc", "your own terms, one per line, matched case-insensitively")
    );
    list.appendChild(custom);
  }

  function init() {
    var samplesBlock = readJsonBlock("macops-doctor-samples");
    var ruleDefs = readJsonBlock("macops-sanitize-rules");
    var compiledRules = compileRules(ruleDefs);

    var summaryEl = document.getElementById("doctor-summary");
    var checksEl = document.getElementById("doctor-checks");
    var rawEl = document.getElementById("doctor-raw");
    var jsonInput = document.getElementById("doctor-json-input");
    var jsonError = document.getElementById("doctor-json-error");
    var scenarioButtons = Array.prototype.slice.call(
      document.querySelectorAll("[data-scenario]")
    );

    function showReport(report, scenarioKey) {
      renderDoctorSummary(summaryEl, report);
      renderDoctorChecks(checksEl, report);
      rawEl.textContent = JSON.stringify(report, null, 2);
      scenarioButtons.forEach(function (button) {
        var active = button.getAttribute("data-scenario") === scenarioKey;
        button.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }

    function showScenario(key) {
      var raw = samplesBlock[key];
      if (!raw) return;
      jsonError.textContent = "";
      showReport(normalizeReport(raw), key);
    }

    scenarioButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        showScenario(button.getAttribute("data-scenario"));
      });
    });

    document.getElementById("doctor-json-run").addEventListener("click", function () {
      var text = jsonInput.value.trim();
      if (!text) {
        jsonError.textContent = "Paste the output of `macops doctor --json` first.";
        return;
      }
      try {
        showReport(normalizeReport(JSON.parse(text)), null);
        jsonError.textContent = "";
      } catch (error) {
        jsonError.textContent = "Could not render: " + error.message;
      }
    });

    document.getElementById("doctor-json-clear").addEventListener("click", function () {
      jsonInput.value = "";
      jsonError.textContent = "";
    });

    // -------- sanitize --------

    var sanitizeInput = document.getElementById("sanitize-input");
    var denyInput = document.getElementById("sanitize-denylist");
    var sanitizeOutput = document.getElementById("sanitize-output");
    var sanitizeSummary = document.getElementById("sanitize-summary");

    function runScan() {
      var text = sanitizeInput.value;
      if (!text.trim()) {
        clear(sanitizeSummary);
        sanitizeSummary.appendChild(element("span", "pill worst-skip", "nothing to scan"));
        sanitizeOutput.textContent =
          "macops sanitize  (paste: pasted.txt, 1 files)\n\nSummary: no findings in 1 file(s)";
        sanitizeOutput.className = "raw";
        return;
      }
      var findings = scanText(text, compiledRules, parseDenylist(denyInput.value));
      renderSanitizeResult(findings, sanitizeOutput, sanitizeSummary);
    }

    document.getElementById("sanitize-run").addEventListener("click", runScan);
    document.getElementById("sanitize-sample").addEventListener("click", function () {
      sanitizeInput.value = syntheticSample();
      denyInput.value = "";
      runScan();
    });
    document.getElementById("sanitize-clear").addEventListener("click", function () {
      sanitizeInput.value = "";
      denyInput.value = "";
      clear(sanitizeSummary);
      sanitizeOutput.textContent = "";
      sanitizeOutput.className = "raw";
    });
    sanitizeInput.addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        runScan();
      }
    });

    renderRuleReference(document.getElementById("sanitize-rules"), ruleDefs);
    showScenario("healthy");
  }

  // ------------------------------------------------------------------
  // exports (browser global + Node for the parity test)
  // ------------------------------------------------------------------

  var api = {
    compileRules: compileRules,
    countFindings: countFindings,
    excerpt: excerpt,
    normalizeReport: normalizeReport,
    padRight: padRight,
    parseDenylist: parseDenylist,
    renderScanText: renderScanText,
    scanText: scanText,
    splitLines: splitLines,
    summaryLine: summaryLine,
    syntheticSample: syntheticSample,
  };

  if (root) root.MacopsDemo = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }
})(typeof window !== "undefined" ? window : null);
