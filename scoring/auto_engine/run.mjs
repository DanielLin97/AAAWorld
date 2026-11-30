import { spawn } from "node:child_process";
import { createWriteStream } from "node:fs";
import { access, mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { once } from "node:events";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { buildEvaluatorPrompt } from "./src/prompt.mjs";
import { normalizeCandidateStatusFields, validateModelCandidate, validateModelCandidateSchema } from "./src/candidate.mjs";
import { CodexInvocationError, extractCodexFailure, listReusableEvidenceRefs, PLAYWRIGHT_TOOL_ALLOWLIST,
  summarizePersistedPlaywrightEvidence, summarizeReusablePlaywrightEvidence } from "./src/evidence.mjs";
import { chromium } from "playwright";
import { runPreflight } from "./src/preflight.mjs";
import { startStaticServer } from "./src/static-server.mjs";
import { loadRubric, blockedScores } from "./src/rubric.mjs";
import { readJson, writeJsonAtomic } from "./src/fs-utils.mjs";
import { mcpToolBudgetProxyPath, modelSchemaPath, playwrightMcpCliPath } from "./src/paths.mjs";
import { mcpToolCallLimitForAttempt } from "./src/mcp-tool-budget-proxy.mjs";

const gateNames = ["page_reachable", "runtime_initialized", "render_surface_present",
  "effective_render", "playable_state_reached", "blocking_runtime_error_absent"];
export function summarize(items) {
  const applicable = Object.values(items).filter(item => item.status !== "not_applicable");
  const raw = applicable.reduce((sum, item) => sum + item.score, 0);
  const max = applicable.reduce((sum, item) => sum + item.max_score, 0);
  return { raw_score: raw, applicable_max_score: max, total_score: Math.round(raw * 1000 / max) / 10 };
}

async function play({ game, directory, model, attempt, prompt, existingPlaywrightEvidence }) {
  const url = game.entry_url;
  const evidence = path.join(directory, "evidence", "attempt-" + attempt);
  const logs = path.join(directory, "logs");
  const prefix = path.join(logs, "attempt-" + attempt);
  const budget = mcpToolCallLimitForAttempt(attempt, {reuseExistingEvidence: existingPlaywrightEvidence?.reusable === true});
  await mkdir(evidence, {recursive:true});
  const args = [mcpToolBudgetProxyPath, String(budget), process.execPath,
    playwrightMcpCliPath, "--headless", "--isolated", "--caps", "vision", "--save-session",
    "--executable-path", process.env.AAAWORLD_CHROMIUM || chromium.executablePath(), "--viewport-size", "1280x720",
    "--allowed-origins", new URL(url).origin, "--output-dir", evidence];
  const output = prefix + "-candidate.json";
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
    "-c", "mcp_servers.playwright.enabled_tools=" + JSON.stringify(PLAYWRIGHT_TOOL_ALLOWLIST)];
  if (process.env.AAAWORLD_AUTO_PROVIDER === "openrouter") {
    cli.push("-c", 'model_provider="openrouter"',
      "-c", 'model_providers.openrouter.name="OpenRouter"',
      "-c", 'model_providers.openrouter.base_url="https://openrouter.ai/api/v1"',
      "-c", 'model_providers.openrouter.wire_api="responses"',
      "-c", 'model_providers.openrouter.env_key="OPENROUTER_API_KEY"');
  }
  if (model) cli.push("-m", model);
  cli.push("-");
  const child = spawn(process.env.CODEX_BIN || "codex", cli, {
    stdio:["pipe", "pipe", "pipe"], timeout:15 * 60 * 1000,
  });
  const transcript = createWriteStream(prefix + "-events.jsonl");
  const errors = createWriteStream(prefix + "-stderr.log");
  child.stdout.pipe(transcript);
  child.stderr.pipe(errors);
  const completion = Promise.all([once(child, "close"), once(transcript, "finish"), once(errors, "finish")]);
  child.stdin.end(prompt);
  const [[code, signal]] = await completion;
  const events = await readFile(prefix + "-events.jsonl", "utf8");
  const refs = await listReusableEvidenceRefs(evidence, directory, attempt);
  const observationRef = "evidence/attempt-" + attempt + "/playwright-observations.json";
  const context = {gameUrl:url, attempt, evidenceRefs:[observationRef, ...refs]};
  const observed = summarizeReusablePlaywrightEvidence(events, context);
  if (observed.successful_calls.length) {
    await writeJsonAtomic(path.join(directory, observationRef), summarizePersistedPlaywrightEvidence(events, context));
  }
  if (code !== 0) {
    throw extractCodexFailure(events, await readFile(prefix + "-stderr.log", "utf8"), code, signal, undefined, observed);
  }
  if (!existingPlaywrightEvidence?.reusable && !observed.successful_calls.some(call => call.tool === "browser_navigate")) {
    throw new CodexInvocationError("No successful browser navigation in this attempt", {playwrightEvidence:observed});
  }
  try {
    return {candidate:await readJson(output), playwrightEvidence:observed};
  } catch (error) {
    throw new CodexInvocationError("Invalid candidate JSON: " + error.message, {playwrightEvidence:observed});
  }
}

// A revision uses the previous candidate, validator feedback, and the first verified play sequence.
export async function validatedReview({game, preflight, rubric, directory, model}, invoke = play) {
  const logs = path.join(directory, "logs");
  await mkdir(logs, {recursive:true});
  let validationFeedback = [];
  let previousCandidate = null;
  let existingPlaywrightEvidence = null;
  let lastError;
  let attemptLimit = 3;
  let transportRepairs = 0;
  for (let attempt = 1; attempt <= attemptLimit; attempt++) {
    const prompt = await buildEvaluatorPrompt({game, preflight, rubric, attempt, validationFeedback,
      previousCandidate, existingPlaywrightEvidence});
    await writeFile(path.join(logs, "attempt-" + attempt + "-prompt.md"), prompt);
    try {
      const result = await invoke({game, directory, model, attempt, prompt, existingPlaywrightEvidence});
      if (!existingPlaywrightEvidence && result.playwrightEvidence?.reusable) {
        existingPlaywrightEvidence = result.playwrightEvidence;
      }
      const candidate = normalizeCandidateStatusFields(result.candidate, rubric);
      validationFeedback = await validateModelCandidateSchema(candidate);
      if (!validationFeedback.length) validationFeedback = await validateModelCandidate(candidate, directory);
      if (!validationFeedback.length) return {candidate, attempts:attempt};
      await writeJsonAtomic(path.join(logs, "attempt-" + attempt + "-validation.json"), validationFeedback);
      previousCandidate = candidate;
      lastError = Error("Candidate validation failed: " + validationFeedback.join("\n"));
    } catch (error) {
      lastError = error;
      validationFeedback = [error.message];
      if (!existingPlaywrightEvidence && error.playwrightEvidence?.reusable) existingPlaywrightEvidence = error.playwrightEvidence;
      if (error.retryable === false || error.code === "ENOENT") throw error;
      if (error instanceof CodexInvocationError && existingPlaywrightEvidence && transportRepairs < 3) {
        attemptLimit++;
        transportRepairs++;
      }
    }
  }
  throw lastError;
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
    const game = {game_id:task, folder_name:"game", name:task, entry_url:server.url, declared_hints:[]};
    const {candidate, attempts} = preflight.hard_gate_failed ? {candidate:null, attempts:0} :
      await validatedReview({game, preflight, rubric, directory, model});
    const adaptive = candidate?.adaptive_gate;
    const failed = preflight.first_failed_check_id || adaptive?.first_failed_check_id;
    const checks = [...preflight.checks, ...Object.values(adaptive?.checks || {})];
    const gates = gateNames.map((name, index) => {
      const id = "G" + (index + 1);
      return ((!failed || index + 1 <= Number(failed.slice(1))) && checks.find(check => check.id === id)) ||
        {id, name, status:"not_run"};
    });
    const summary = failed ? (preflight.failure_reason || adaptive.failure_reason) : candidate.final_summary;
    const items = failed ? blockedScores(rubric, failed, summary, gates.find(g => g.id === failed)?.evidence_refs) :
      Object.fromEntries(rubric.items.map(item => [item.id, {...candidate.scores[item.id],
        name:item.name, category:item.category, max_score:item.max_score}]));
    const improvements = Object.values(items)
      .filter(item => item.applicable && item.score < item.max_score)
      .sort((a, b) => (b.max_score - b.score) - (a.max_score - a.score))
      .slice(0, 6)
      .map(item => item.id + " " + item.name + " (" + item.score + "/" + item.max_score +
        ", " + item.status + ") " + item.observed);
    const feedback = [summary, ...improvements].join("\n");
    const scores = failed ? {raw_score:0, applicable_max_score:0, total_score:0} : summarize(items);
    const report = {task_id:task, rubric:rubric.rubric_version, model:model || "codex-default",
      status:failed ? "gate_failed" : "completed", ...scores, attempts, summary, feedback, gates, items, evidence_root:path.basename(directory)};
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
