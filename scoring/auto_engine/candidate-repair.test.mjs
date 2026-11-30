import assert from "node:assert/strict";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { validatedReview } from "./run.mjs";
import { loadRubric } from "./src/rubric.mjs";
import { CodexInvocationError, summarizeReusablePlaywrightEvidence } from "./src/evidence.mjs";
import { mcpToolCallLimitForAttempt } from "./src/mcp-tool-budget-proxy.mjs";

const url = "http://127.0.0.1:4173/";
const reference = "evidence/attempt-1/playwright-observations.json";
const observation = "The game accepted the first jump and then stopped following a runtime error.";

function event(tool, args) {
  return JSON.stringify({type:"item.completed", item:{type:"mcp_tool_call", server:"playwright", status:"completed",
    tool, arguments:args, result:{content:[{type:"text", text:observation}]}}});
}

test("repairs a candidate using the first playthrough and the original tool budgets", async t => {
  const directory = await mkdtemp(path.join(tmpdir(), "aaaworld-candidate-"));
  t.after(() => rm(directory, {recursive:true, force:true}));
  await mkdir(path.join(directory, "evidence", "attempt-1"), {recursive:true});
  const events = [event("browser_navigate", {url}), event("browser_press_key", {key:"Space"}),
    event("browser_snapshot", {})].join("\n");
  const evidence = summarizeReusablePlaywrightEvidence(events, {gameUrl:url, attempt:1, evidenceRefs:[reference]});
  assert.equal(evidence.reusable, true);
  await writeFile(path.join(directory, reference), JSON.stringify(evidence));
  const rubric = await loadRubric();
  const scores = Object.fromEntries(rubric.items.map(item => [item.id, {
    id:item.id, applicable:null, status:"blocked_by_gate", score:0, actions:[],
    expected:item.criterion, observed:observation, evidence_summary:observation,
    evidence_refs:[reference], confidence:"high",
  }]));
  const gate = (id, name, status) => ({id, name, status, evidence_summary:observation, evidence_refs:[reference]});
  const candidate = {scores, player_guide:"跳过障碍到达出口，按空格键跳跃。",
    adaptive_gate:{passed:false, first_failed_check_id:"G6", failure_reason:observation,
      checks:{G5:gate("G5","playable_state_reached","passed"), G6:gate("G6","blocking_runtime_error_absent","failed")}},
    final_summary:observation};
  const input = {game:{game_id:"example", entry_url:url}, rubric, preflight:{}, directory};
  const repaired = await validatedReview(input, async ({attempt, existingPlaywrightEvidence, prompt}) => {
    assert.equal(mcpToolCallLimitForAttempt(attempt, {reuseExistingEvidence:!!existingPlaywrightEvidence}), attempt === 1 ? 20 : 4);
    if (attempt === 1) {
      const invalid = structuredClone(candidate);
      invalid.adaptive_gate.first_failed_check_id = "G5";
      return {candidate:invalid, playwrightEvidence:evidence};
    }
    assert.match(prompt, /short-circuit sequence/);
    assert.ok(prompt.includes(reference) && prompt.includes("BEGIN_UNTRUSTED_PLAYWRIGHT_EVIDENCE"));
    return {candidate};
  });
  assert.equal(repaired.attempts, 2);
  assert.equal(repaired.candidate.adaptive_gate.first_failed_check_id, "G6");

  let calls = 0;
  await assert.rejects(validatedReview(input, async () => {
    calls++;
    throw new CodexInvocationError("transport interrupted", {retryable:true, playwrightEvidence:evidence});
  }), /transport interrupted/);
  assert.equal(calls, 6);
});
