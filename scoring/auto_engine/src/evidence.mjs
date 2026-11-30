import { readdir } from "node:fs/promises";
import path from "node:path";

export const PLAYWRIGHT_TOOL_ALLOWLIST = Object.freeze([
  "browser_click",
  "browser_console_messages",
  "browser_drag",
  "browser_find",
  "browser_handle_dialog",
  "browser_hold_key",
  "browser_hover",
  "browser_mouse_click_xy",
  "browser_mouse_down",
  "browser_mouse_drag_xy",
  "browser_mouse_move_xy",
  "browser_mouse_up",
  "browser_mouse_wheel",
  "browser_navigate",
  "browser_press_key",
  "browser_resize",
  "browser_select_option",
  "browser_snapshot",
  "browser_take_screenshot",
  "browser_type",
  "browser_wait_for"
]);

const PLAYWRIGHT_INPUT_TOOLS = new Set([
  "browser_click",
  "browser_drag",
  "browser_hold_key",
  "browser_mouse_click_xy",
  "browser_mouse_down",
  "browser_mouse_drag_xy",
  "browser_mouse_up",
  "browser_mouse_wheel",
  "browser_press_key",
  "browser_select_option",
  "browser_type",
]);

const PLAYWRIGHT_OBSERVATION_TOOLS = new Set([
  "browser_console_messages",
  "browser_snapshot",
  "browser_take_screenshot",
  "browser_wait_for",
]);

const AUTHENTICATION_FAILURE_PATTERN = /(?:\b(?:401|403)\b|invalid_api_key|incorrect api key|unauthori[sz]ed|forbidden|authentication\s+(?:failed|error)|not authenticated|login required|(?:credential|token|api key)\s+(?:is\s+)?(?:expired|revoked)|(?:organization|project).{0,40}(?:access denied|not authorized))/i;
const MAX_CODEX_ERROR_SCAN_CHARS = 256 * 1024;
const MAX_REUSABLE_PLAYWRIGHT_CALLS = 20;
const MAX_REUSABLE_ARGUMENT_CHARS = 500;
const MAX_REUSABLE_RESULT_CHARS = 1000;
const MAX_REUSABLE_TEXT_CHARS = 8000;
const MAX_PERSISTED_RESULT_CHARS = 16 * 1024;
const MAX_PERSISTED_TEXT_CHARS = 256 * 1024;
const MAX_REUSABLE_EVIDENCE_REFS = 40;
const MAX_REUSABLE_EVIDENCE_DEPTH = 4;
const MAX_SAFE_OBJECT_KEYS = 30;
const MAX_SAFE_ARRAY_ITEMS = 20;
const MAX_SAFE_VALUE_DEPTH = 5;
function safePlaywrightToolCallSummary(value) {
  if (!value || typeof value !== "object") return null;
  const summary = {};
  for (const field of ["total", "succeeded", "failed"]) {
    const count = value[field];
    summary[field] = Number.isSafeInteger(count) && count >= 0 ? count : 0;
  }
  return Object.freeze(summary);
}

function safePlaywrightEvidence(value) {
  if (!value || typeof value !== "object") return null;
  const navigationSucceeded = value.navigation_succeeded === true;
  const inputSucceeded = value.input_succeeded === true;
  const postInputObservationSucceeded =
    value.post_input_observation_succeeded === true;
  return Object.freeze({
    attempt:
      Number.isSafeInteger(value.attempt) && value.attempt > 0
        ? value.attempt
        : null,
    reusable:
      value.reusable === true &&
      navigationSucceeded &&
      inputSucceeded &&
      postInputObservationSucceeded,
    navigation_succeeded: navigationSucceeded,
    input_succeeded: inputSucceeded,
    post_input_observation_succeeded: postInputObservationSucceeded,
    successful_calls: Object.freeze(
      Array.isArray(value.successful_calls)
        ? value.successful_calls.slice(0, MAX_REUSABLE_PLAYWRIGHT_CALLS)
        : [],
    ),
    evidence_refs: Object.freeze(
      Array.isArray(value.evidence_refs)
        ? value.evidence_refs.slice(0, MAX_REUSABLE_EVIDENCE_REFS)
        : [],
    ),
  });
}

export class CodexInvocationError extends Error {
  constructor(
    message,
    {
      retryable = true,
      exitCode = null,
      signal = null,
      playwrightToolCalls = null,
      playwrightEvidence = null,
    } = {},
  ) {
    super(message);
    this.name = "CodexInvocationError";
    this.retryable = retryable;
    this.exitCode = exitCode;
    this.signal = signal;
    this.playwrightToolCalls = safePlaywrightToolCallSummary(
      playwrightToolCalls,
    );
    this.playwrightEvidence = safePlaywrightEvidence(playwrightEvidence);
  }
}

export function redactSensitiveText(value) {
  return String(value ?? "")
    .replace(
      /((?:["']?(?:(?:OPENAI|CODEX)_(?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN|TOKEN)|api[_-]?key|access[_-]?token|auth[_-]?token|authorization)["']?)\s*[:=]\s*)"[^"\r\n]*"/gi,
      '$1"[REDACTED]"'
    )
    .replace(
      /((?:["']?(?:(?:OPENAI|CODEX)_(?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN|TOKEN)|api[_-]?key|access[_-]?token|auth[_-]?token|authorization)["']?)\s*[:=]\s*)'[^'\r\n]*'/gi,
      "$1'[REDACTED]'"
    )
    .replace(/\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+/gi, "$1 [REDACTED]")
    .replace(/\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b/g, "[REDACTED]")
    .replace(/\b(?:sk|rk|pk|sess)-[A-Za-z0-9_*.-]{6,}(?![A-Za-z0-9_*.-])/gi, "[REDACTED]")
    .replace(
      /((?:["']?(?:(?:OPENAI|CODEX)_(?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN|TOKEN)|api[_-]?key|access[_-]?token|auth[_-]?token|authorization)["']?)\s*[:=]\s*)(?!["']|\[REDACTED\]|(?:Bearer|Basic)\s+\[REDACTED\])[^"'\\,\s;}\]]+/gi,
      "$1[REDACTED]"
    )
    .replace(/([?&](?:api_key|access_token|auth_token|token)=)[^&#\s"']+/gi, "$1[REDACTED]")
    .replace(/(^|\r?\n)((?:set-)?cookie\s*:\s*)[^\r\n]*/gi, "$1$2[REDACTED]");
}

function sanitizePlaywrightText(value, gameUrl, maxChars) {
  let safe = redactSensitiveText(value)
    .replace(/\bfile:\/\/\/[A-Za-z]:\/[^\s"'<>]*/gi, "[LOCAL_PATH_REDACTED]")
    .replace(/\bfile:\/\/\/[^\s"'<>]*/gi, "[LOCAL_PATH_REDACTED]")
    .replace(/\b[A-Za-z]:\\(?:[^\s"'<>\\]+\\)*[^\s"'<>\\]*/g, "[LOCAL_PATH_REDACTED]")
    .replace(
      /(^|[\s"'(=:])\/(?:home|root|tmp|var|etc|opt|Users|private|mnt|srv|usr)(?:\/[^\s"'<>)]*)?/g,
      "$1[LOCAL_PATH_REDACTED]",
    )
    .replace(/BEGIN_UNTRUSTED_PLAYWRIGHT_EVIDENCE/gi, "[BOUNDARY_REDACTED]")
    .replace(/END_UNTRUSTED_PLAYWRIGHT_EVIDENCE/gi, "[BOUNDARY_REDACTED]");
  try {
    const origin = new URL(gameUrl).origin;
    safe = safe.split(origin).join("[GAME_ORIGIN]");
  } catch {}
  if (maxChars <= 0) return "";
  if (safe.length <= maxChars) return safe;
  if (maxChars <= 15) return "[TRUNCATED]".slice(0, maxChars);
  return `${safe.slice(0, Math.max(0, maxChars - 15))}...[TRUNCATED]`;
}

function sanitizePlaywrightValue(value, gameUrl, depth = 0, key = "") {
  if (depth > MAX_SAFE_VALUE_DEPTH) return "[TRUNCATED]";
  if (value === null || typeof value === "boolean" || typeof value === "number") {
    return value;
  }
  if (typeof value === "string") {
    if (/(?:^|_)(?:path|filename|file|output_dir|downloads_dir)$/i.test(key)) {
      const normalized = value.replaceAll("\\", "/");
      if (
        normalized.startsWith("/") ||
        /^[A-Za-z]:\//.test(normalized) ||
        normalized.includes("../") ||
        normalized.startsWith("file://")
      ) {
        return "[LOCAL_PATH_REDACTED]";
      }
      return sanitizePlaywrightText(path.basename(normalized), gameUrl, 160);
    }
    return sanitizePlaywrightText(value, gameUrl, MAX_REUSABLE_ARGUMENT_CHARS);
  }
  if (Array.isArray(value)) {
    return value
      .slice(0, MAX_SAFE_ARRAY_ITEMS)
      .map((entry) => sanitizePlaywrightValue(entry, gameUrl, depth + 1, key));
  }
  if (typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value)
        .slice(0, MAX_SAFE_OBJECT_KEYS)
        .map(([entryKey, entryValue]) => [
          sanitizePlaywrightText(entryKey, gameUrl, 100),
          sanitizePlaywrightValue(entryValue, gameUrl, depth + 1, entryKey),
        ]),
    );
  }
  return String(value);
}

function playwrightResultText(result) {
  if (typeof result === "string") return result;
  if (!result || typeof result !== "object") return "";
  if (Array.isArray(result.content)) {
    return result.content
      .filter((entry) => entry?.type === "text" && typeof entry.text === "string")
      .map((entry) => entry.text)
      .join("\n");
  }
  if (typeof result.text === "string") return result.text;
  try {
    return JSON.stringify(result);
  } catch {
    return "";
  }
}

function boundedPlaywrightArguments(value, gameUrl, maxChars) {
  const sanitized = sanitizePlaywrightValue(value, gameUrl);
  let serialized;
  try {
    serialized = JSON.stringify(sanitized);
  } catch {
    return { summary: "[UNSERIALIZABLE]" };
  }
  if (serialized.length <= maxChars) return sanitized;
  return {
    truncated_json: sanitizePlaywrightText(
      serialized,
      gameUrl,
      Math.max(1, maxChars - 24),
    ),
  };
}

function matchesGameNavigationTarget(value, gameUrl) {
  if (typeof value !== "string" || typeof gameUrl !== "string") return false;
  try {
    const actual = new URL(value);
    const expected = new URL(gameUrl);
    return actual.href.split("#", 1)[0] === expected.href.split("#", 1)[0];
  } catch {
    return false;
  }
}

function summarizePlaywrightEvidence(
  events,
  {
    gameUrl,
    attempt,
    evidenceRefs = [],
    maxResultChars = MAX_REUSABLE_RESULT_CHARS,
    maxTextChars = MAX_REUSABLE_TEXT_CHARS,
  } = {},
) {
  const successfulCalls = [];
  let navigationSucceeded = false;
  let inputSucceeded = false;
  let postInputObservationSucceeded = false;
  let firstSuccessfulCallWasGameNavigation = null;
  let remainingResultTextChars = maxTextChars;
  for (const line of String(events ?? "").split(/\r?\n/)) {
    if (!line.trim()) continue;
    let event;
    try {
      event = JSON.parse(line);
    } catch {
      continue;
    }
    const item = event?.item;
    if (
      event.type !== "item.completed" ||
      item?.type !== "mcp_tool_call" ||
      item?.server !== "playwright" ||
      item.status !== "completed" ||
      item.error ||
      !PLAYWRIGHT_TOOL_ALLOWLIST.includes(item.tool)
    ) {
      continue;
    }
    const argumentsValue = boundedPlaywrightArguments(
      item.arguments ?? {},
      gameUrl,
      MAX_REUSABLE_ARGUMENT_CHARS,
    );
    const resultText = sanitizePlaywrightText(
      playwrightResultText(item.result),
      gameUrl,
      Math.min(maxResultChars, remainingResultTextChars),
    );
    remainingResultTextChars = Math.max(
      0,
      remainingResultTextChars - resultText.length,
    );
    const isGameNavigation =
      item.tool === "browser_navigate" &&
      matchesGameNavigationTarget(item.arguments?.url, gameUrl);
    if (firstSuccessfulCallWasGameNavigation === null) {
      firstSuccessfulCallWasGameNavigation = isGameNavigation;
    }
    successfulCalls.push({
      tool: item.tool,
      arguments: argumentsValue,
      result_text: resultText,
    });
    if (!firstSuccessfulCallWasGameNavigation) {
      continue;
    }
    if (item.tool === "browser_navigate") {
      if (!postInputObservationSucceeded) {
        navigationSucceeded = isGameNavigation;
        inputSucceeded = false;
      }
    } else if (
      navigationSucceeded &&
      !postInputObservationSucceeded &&
      PLAYWRIGHT_INPUT_TOOLS.has(item.tool)
    ) {
      inputSucceeded = true;
    } else if (
      navigationSucceeded &&
      inputSucceeded &&
      PLAYWRIGHT_OBSERVATION_TOOLS.has(item.tool)
    ) {
      postInputObservationSucceeded = true;
    }
    if (successfulCalls.length >= MAX_REUSABLE_PLAYWRIGHT_CALLS) break;
  }
  const safeEvidenceRefs = Array.isArray(evidenceRefs)
    ? [
        ...new Set(
          evidenceRefs.filter(
            (reference) =>
              typeof reference === "string" &&
              /^evidence\/attempt-[1-9]\d*\/[A-Za-z0-9._/-]+$/.test(reference) &&
              !reference.split("/").includes(".."),
          ),
        ),
      ].slice(0, MAX_REUSABLE_EVIDENCE_REFS)
    : [];
  return safePlaywrightEvidence({
    attempt,
    reusable:
      navigationSucceeded &&
      inputSucceeded &&
      postInputObservationSucceeded,
    navigation_succeeded: navigationSucceeded,
    input_succeeded: inputSucceeded,
    post_input_observation_succeeded: postInputObservationSucceeded,
    successful_calls: successfulCalls,
    evidence_refs: safeEvidenceRefs,
  });
}

export function summarizeReusablePlaywrightEvidence(events, options = {}) {
  return summarizePlaywrightEvidence(events, options);
}

export function summarizePersistedPlaywrightEvidence(events, options = {}) {
  return summarizePlaywrightEvidence(events, {
    ...options,
    maxResultChars: MAX_PERSISTED_RESULT_CHARS,
    maxTextChars: MAX_PERSISTED_TEXT_CHARS,
  });
}

export async function listReusableEvidenceRefs(evidenceAttemptDir, runRoot, attempt) {
  const references = [];
  const pending = [{ directory: evidenceAttemptDir, depth: 0 }];
  while (pending.length > 0 && references.length < MAX_REUSABLE_EVIDENCE_REFS) {
    const { directory, depth } = pending.pop();
    let entries;
    try {
      entries = await readdir(directory, { withFileTypes: true });
    } catch (error) {
      if (error.code === "ENOENT") continue;
      throw error;
    }
    for (const entry of entries.sort((left, right) => left.name.localeCompare(right.name))) {
      if (entry.isSymbolicLink()) continue;
      const entryPath = path.join(directory, entry.name);
      if (entry.isDirectory() && depth < MAX_REUSABLE_EVIDENCE_DEPTH) {
        pending.push({ directory: entryPath, depth: depth + 1 });
      } else if (entry.isFile()) {
        const relative = path.relative(runRoot, entryPath).split(path.sep).join("/");
        const expectedPrefix = `evidence/attempt-${attempt}/`;
        if (
          relative.startsWith(expectedPrefix) &&
          /^[A-Za-z0-9._/-]+$/.test(relative) &&
          !relative.split("/").includes("..")
        ) {
          references.push(relative);
          if (references.length >= MAX_REUSABLE_EVIDENCE_REFS) break;
        }
      }
    }
  }
  return references.sort();
}

function failureMessageFromValue(value) {
  if (typeof value === "string") return value;
  if (!value || typeof value !== "object") return null;
  const parts = [];
  for (const key of ["message", "detail", "code"]) {
    if (typeof value[key] === "string" && value[key].trim()) parts.push(value[key].trim());
  }
  return parts.length > 0 ? parts.join("; ") : null;
}

export function extractCodexFailure(
  stdout,
  stderr,
  exitCode,
  signal = null,
  playwrightToolCalls = summarizePlaywrightToolCalls(stdout),
  playwrightEvidence = null,
) {
  const safeStdout = redactSensitiveText(stdout);
  const safeStderr = redactSensitiveText(stderr);
  const structuredMessages = [];

  const scanWindow = safeStdout.slice(-MAX_CODEX_ERROR_SCAN_CHARS);
  for (const line of scanWindow.split(/\r?\n/)) {
    if (!line.trim()) continue;
    try {
      const event = JSON.parse(line);
      if (event?.type === "error") {
        const message = failureMessageFromValue(event.error) || failureMessageFromValue(event);
        if (message) structuredMessages.push(message);
      } else if (event?.type === "turn.failed") {
        const message = failureMessageFromValue(event.error) || failureMessageFromValue(event);
        if (message) structuredMessages.push(message);
      }
    } catch {
      // stdout is expected to be JSONL; malformed lines are retained only in the redacted log.
    }
  }

  const stderrTail = safeStderr.trim().slice(-1200);
  const reason = redactSensitiveText(
    structuredMessages.at(-1) || stderrTail || "Codex failed without a structured error message"
  ).trim();
  const classificationText = `${structuredMessages.join("\n")}\n${safeStderr}`;
  const retryable = !AUTHENTICATION_FAILURE_PATTERN.test(classificationText);
  const exitDescription = signal ? `signal ${signal}` : `code ${exitCode}`;
  return new CodexInvocationError(`Codex exited with ${exitDescription}: ${reason}`, {
    retryable,
    exitCode,
    signal,
    playwrightToolCalls,
    playwrightEvidence,
  });
}

export function summarizePlaywrightToolCalls(events) {
  const summary = { total: 0, succeeded: 0, failed: 0 };
  for (const line of String(events ?? "").split(/\r?\n/)) {
    if (!line.trim()) continue;
    try {
      const event = JSON.parse(line);
      const item = event?.item;
      if (
        event.type !== "item.completed" ||
        item?.type !== "mcp_tool_call" ||
        item?.server !== "playwright"
      ) {
        continue;
      }
      summary.total += 1;
      if (item.status === "completed" && !item.error) summary.succeeded += 1;
      else summary.failed += 1;
    } catch {}
  }
  return summary;
}
