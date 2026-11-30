import { spawn } from "node:child_process";
import { createWriteStream } from "node:fs";
import { access, mkdir, mkdtemp, readFile, stat } from "node:fs/promises";
import { once } from "node:events";
import path from "node:path";
import { pathToFileURL } from "node:url";
import Ajv from "ajv/dist/2020.js";
import { chromium } from "playwright";
import { runPreflight } from "./src/preflight.mjs";
import { startStaticServer } from "./src/static-server.mjs";
import { loadRubric, blockedScores } from "./src/rubric.mjs";
import { isPathInside, readJson, writeJsonAtomic } from "./src/fs-utils.mjs";
import { mcpToolBudgetProxyPath, modelSchemaPath, playwrightMcpCliPath } from "./src/paths.mjs";
import { MCP_INITIAL_TOOL_CALL_LIMIT } from "./src/mcp-tool-budget-proxy.mjs";

const gateNames = ["page_reachable", "runtime_initialized", "render_surface_present",
  "effective_render", "playable_state_reached", "blocking_runtime_error_absent"];
const tools = ["navigate", "snapshot", "take_screenshot", "console_messages", "click", "hover",
  "drag", "press_key", "hold_key", "mouse_click_xy", "mouse_move_xy", "mouse_drag_xy", "mouse_wheel",
  "resize", "wait_for", "select_option", "type", "handle_dialog"].map(name => "browser_" + name);

export function summarize(items) {
  const applicable = Object.values(items).filter(item => item.status !== "not_applicable");
  const raw = applicable.reduce((sum, item) => sum + item.score, 0);
  const max = applicable.reduce((sum, item) => sum + item.max_score, 0);
  return { raw_score: raw, applicable_max_score: max, total_score: Math.round(raw * 1000 / max) / 10 };
}

async function play(url, task, rubric, preflight, directory, model) {
  const evidence = path.join(directory, "evidence/play");
  await mkdir(evidence, {recursive:true});
  const args = [mcpToolBudgetProxyPath, String(MCP_INITIAL_TOOL_CALL_LIMIT), process.execPath,
    playwrightMcpCliPath, "--headless", "--isolated", "--caps", "vision", "--save-session",
    "--executable-path", process.env.AAAWORLD_CHROMIUM || chromium.executablePath(), "--viewport-size", "1280x720",
    "--allowed-origins", new URL(url).origin, "--output-dir", evidence];
  const output = path.join(directory, "candidate.json");
  const cli = ["exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
    "-C", directory, "-s", "read-only", "--json", "--output-schema", modelSchemaPath,
    "--output-last-message", output, "-c", "features.shell_tool=false",
    "-c", "web_search=\"disabled\"", "-c", "features.multi_agent=false",
    "-c", "features.browser_use=false", "-c", "features.apps=false", "-c", "features.plugins=false",
    "-c", "features.unified_exec=false", "-c", "features.image_generation=false",
    "-c", "project_doc_max_bytes=0", "-c", "mcp_servers.playwright.command=" + JSON.stringify(process.execPath),
    "-c", "mcp_servers.playwright.args=" + JSON.stringify(args),
    "-c", "mcp_servers.playwright.cwd=" + JSON.stringify(evidence),
    "-c", 'mcp_servers.playwright.default_tools_approval_mode="approve"',
    "-c", "mcp_servers.playwright.enabled_tools=" + JSON.stringify(tools)];
  if (process.env.AAAWORLD_AUTO_PROVIDER === "openrouter") {
    cli.push("-c", 'model_provider="openrouter"',
      "-c", 'model_providers.openrouter.name="OpenRouter"',
      "-c", 'model_providers.openrouter.base_url="https://openrouter.ai/api/v1"',
      "-c", 'model_providers.openrouter.wire_api="responses"',
      "-c", 'model_providers.openrouter.env_key="OPENROUTER_API_KEY"');
  }
  if (model) cli.push("-m", model);
  cli.push("-");
  const child = spawn(process.env.CODEX_BIN || "codex", cli, {stdio:["pipe", "pipe", "inherit"], timeout:15 * 60 * 1000});
  const transcript = createWriteStream(path.join(directory, "events.jsonl"));
  child.stdout.pipe(transcript);
  const transcriptDone = once(transcript, "finish");
  const completion = once(child, "close");
  const instructions = await readFile(new URL("./instructions.txt", import.meta.url), "utf8");
  const context = {game_id:task, folder_name:"game", name:task, entry_url:url, declared_hints:[]};
  const template = {
    ATTEMPT_PREFIX:"play",
    GAME_CONTEXT_JSON:JSON.stringify(context),
    PREFLIGHT_JSON:JSON.stringify({checks:preflight.checks, metrics:preflight.metrics,
      browser_version:preflight.browser_version, observation_limits:preflight.observation_limits}),
    RUBRIC_JSON:JSON.stringify(rubric),
    VALIDATION_FEEDBACK:"首次评分。宿主将本轮 Playwright 工具的文字回执保存至 evidence/play/observations.json，可作为证据引用。",
    PREVIOUS_CANDIDATE_JSON:"null",
  };
  child.stdin.end(instructions.replace(/\{\{(\w+)\}\}/g, (_, field) => template[field]));
  const [code, signal] = await completion;
  await transcriptDone;
  if (code !== 0) throw Error("Codex evaluation failed (" + (signal || code) + ")");
  const calls = (await readFile(path.join(directory, "events.jsonl"), "utf8")).trim().split("\n")
    .map(line => JSON.parse(line)).filter(e => e.type === "item.completed")
    .map(e => e.item).filter(i => i?.type === "mcp_tool_call" && i.server === "playwright" &&
      i.status === "completed" && !i.error && !i.result?.isError);
  // A zero from G5 still needs a real browser visit.
  if (!calls.some(i => i.tool === "browser_navigate" && i.arguments?.url === url))
    throw Error("Reviewer did not visit the game with Playwright");
  await writeJsonAtomic(path.join(evidence, "observations.json"), calls.map(i =>
    ({tool:i.tool, arguments:i.arguments, observation:i.result?.content?.filter(x => x.type === "text")})));
  const candidate = await readJson(output);
  const validate = new Ajv({strict:false}).compile(await readJson(modelSchemaPath));
  if (!validate(candidate)) throw Error("Invalid Auto report: " + JSON.stringify(validate.errors));
  if (candidate.adaptive_gate.passed && !calls.some(i =>
    /click|press_key|hold_key|drag|select_option|type|mouse_(down|up|wheel)/.test(i.tool)))
    throw Error("Passing G5 requires observed gameplay input");
  return candidate;
}

async function checkedItems(rubric, candidate, directory) {
  const items = {};
  for (const item of rubric.items) {
    const row = {...candidate.scores[item.id]};
    const status = row.status;
    // Applicability and fixed endpoints are determined by status in the deployed rubric.
    row.applicable = status !== "not_applicable";
    const expected = {passed:item.max_score, failed:0, not_observable:0, not_applicable:0};
    if (status in expected) row.score = expected[status];
    if (status === "not_applicable") row.actions = [];
    if (status === "blocked_by_gate" ||
        (status === "not_applicable" && item.applicability !== "conditional") ||
        (status === "partial" ? row.score <= 0 || row.score >= item.max_score : row.score !== expected[status]))
      throw Error("Inconsistent Auto item " + item.id);
    if (!row.evidence_refs.length) throw Error("Missing evidence for " + item.id);
    for (const ref of row.evidence_refs) {
      const asset = path.resolve(directory, ref);
      if (!isPathInside(path.join(directory, "evidence"), asset) || !(await stat(asset)).isFile())
        throw Error("Unknown evidence: " + ref);
    }
    items[item.id] = {...row, name:item.name, category:item.category, max_score:item.max_score};
  }
  return items;
}

export async function evaluate(entry, task, output, model) {
  await access(entry);
  await mkdir(path.dirname(output), {recursive:true});
  const directory = await mkdtemp(path.join(path.dirname(output), "auto-evidence-"));
  const rubric = await loadRubric();
  const server = await startStaticServer({static_root:path.dirname(entry), entry_name:path.basename(entry)});
  try {
    const preflight = await runPreflight({url:server.url, evidenceDir:path.join(directory,"evidence")});
    if (preflight.infrastructure_error) throw Error(preflight.infrastructure_error);
    const candidate = preflight.hard_gate_failed ? null : await play(server.url, task, rubric, preflight, directory, model);
    const adaptive = candidate?.adaptive_gate;
    const failed = preflight.first_failed_check_id || adaptive?.first_failed_check_id;
    if (adaptive && (adaptive.passed !== !failed || [adaptive.checks.G5.status, adaptive.checks.G6.status].join("/") !==
      ({G5:"failed/not_run", G6:"passed/failed"}[failed] || "passed/passed")))
      throw Error("Inconsistent adaptive gate results");
    const checks = [...preflight.checks, ...Object.values(adaptive?.checks || {})];
    const gates = gateNames.map((name, index) => {
      const id = "G" + (index + 1);
      return ((!failed || index + 1 <= Number(failed.slice(1))) && checks.find(check => check.id === id)) ||
        {id, name, status:"not_run"};
    });
    const summary = failed ? (preflight.failure_reason || adaptive.failure_reason) : candidate.final_summary;
    const items = failed ? blockedScores(rubric, failed, summary, gates.find(g => g.id === failed)?.evidence_refs) :
      await checkedItems(rubric, candidate, directory);
    const improvements = Object.values(items)
      .filter(item => item.applicable && item.score < item.max_score)
      .sort((a, b) => (b.max_score - b.score) - (a.max_score - a.score))
      .slice(0, 6)
      .map(item => item.id + " " + item.name + " (" + item.score + "/" + item.max_score +
        ", " + item.status + ") " + item.observed);
    const feedback = [summary, ...improvements].join("\n");
    const scores = failed ? {raw_score:0, applicable_max_score:0, total_score:0} : summarize(items);
    const report = {task_id:task, rubric:rubric.rubric_version, model:model || "codex-default",
      status:failed ? "gate_failed" : "completed", ...scores, summary, feedback, gates, items, evidence_root:path.basename(directory)};
    await writeJsonAtomic(output, report);
    return report;
  } finally {
    await server.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const result = await evaluate(...process.argv.slice(2));
  console.log(JSON.stringify({status:result.status, total_score:result.total_score}));
}
