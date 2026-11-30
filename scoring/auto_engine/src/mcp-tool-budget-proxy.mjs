import { spawn } from "node:child_process";
import path from "node:path";
import process from "node:process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

export const MCP_INITIAL_TOOL_CALL_LIMIT = 20;
export const MCP_REPAIR_TOOL_CALL_LIMIT = 4;
export const MCP_TOOL_BUDGET_ERROR_CODE = -32042;
export const BROWSER_HOLD_KEY_TOOL_NAME = "browser_hold_key";

const BROWSER_RUN_CODE_TOOL_NAME = "browser_run_code_unsafe";
const BROWSER_HOLD_KEY_MIN_DURATION_MS = 100;
const BROWSER_HOLD_KEY_MAX_DURATION_MS = 4000;
const BROWSER_HOLD_KEY_NAMED_KEYS = new Set([
  "Alt",
  "ArrowDown",
  "ArrowLeft",
  "ArrowRight",
  "ArrowUp",
  "Backspace",
  "CapsLock",
  "Control",
  "Delete",
  "End",
  "Enter",
  "Escape",
  "Home",
  "Insert",
  "Meta",
  "PageDown",
  "PageUp",
  "Shift",
  "Space",
  "Tab",
]);

export const BROWSER_HOLD_KEY_TOOL = Object.freeze({
  name: BROWSER_HOLD_KEY_TOOL_NAME,
  title: "Hold a keyboard key",
  description:
    "Hold one keyboard key for 100-4000 ms, then always release it. Use this for frame-polled game controls, especially at low FPS.",
  inputSchema: {
    type: "object",
    properties: {
      key: {
        type: "string",
        description:
          "A single ASCII letter/digit or a supported keyboard key such as W, Space, Enter, or ArrowLeft.",
      },
      duration_ms: {
        type: "integer",
        minimum: BROWSER_HOLD_KEY_MIN_DURATION_MS,
        maximum: BROWSER_HOLD_KEY_MAX_DURATION_MS,
        description: "How long to hold the key before releasing it, in milliseconds.",
      },
    },
    required: ["key", "duration_ms"],
    additionalProperties: false,
  },
});

function isAllowedBrowserHoldKey(key) {
  return (
    typeof key === "string" &&
    (/^[A-Za-z0-9]$/.test(key) ||
      /^(?:Key[A-Z]|Digit[0-9]|Numpad[0-9]|F(?:[1-9]|1[0-2]))$/.test(key) ||
      BROWSER_HOLD_KEY_NAMED_KEYS.has(key))
  );
}

function jsonRpcError(id, code, message) {
  return {
    jsonrpc: "2.0",
    id,
    error: { code, message },
  };
}

export function rewriteBrowserHoldKeyCall(message) {
  if (
    message?.method !== "tools/call" ||
    message?.params?.name !== BROWSER_HOLD_KEY_TOOL_NAME
  ) {
    return { message };
  }

  const toolArguments = message.params.arguments;
  const argumentNames =
    toolArguments && typeof toolArguments === "object" && !Array.isArray(toolArguments)
      ? Object.keys(toolArguments)
      : [];
  const validArguments =
    argumentNames.length === 2 &&
    argumentNames.every((name) => name === "key" || name === "duration_ms") &&
    isAllowedBrowserHoldKey(toolArguments?.key) &&
    Number.isInteger(toolArguments?.duration_ms) &&
    toolArguments.duration_ms >= BROWSER_HOLD_KEY_MIN_DURATION_MS &&
    toolArguments.duration_ms <= BROWSER_HOLD_KEY_MAX_DURATION_MS;
  if (!validArguments) {
    return {
      error: jsonRpcError(
        message.id,
        -32602,
        "Invalid browser_hold_key arguments: use a supported key and integer duration_ms from 100 through 4000.",
      ),
    };
  }

  const keyLiteral = JSON.stringify(toolArguments.key);
  const durationMs = toolArguments.duration_ms;
  const code = `async (page) => {
  const key = ${keyLiteral};
  await page.keyboard.down(key);
  try {
    await page.waitForTimeout(${durationMs});
  } finally {
    await page.keyboard.up(key);
  }
  return { held_key: key, duration_ms: ${durationMs} };
}`;
  return {
    message: {
      ...message,
      params: {
        ...message.params,
        name: BROWSER_RUN_CODE_TOOL_NAME,
        arguments: { code },
      },
    },
  };
}

export function exposeBrowserHoldKeyTool(message) {
  if (!Array.isArray(message?.result?.tools)) return message;
  return {
    ...message,
    result: {
      ...message.result,
      tools: [
        ...message.result.tools.filter(
          (tool) =>
            tool?.name !== BROWSER_HOLD_KEY_TOOL_NAME &&
            tool?.name !== BROWSER_RUN_CODE_TOOL_NAME,
        ),
        BROWSER_HOLD_KEY_TOOL,
      ],
    },
  };
}

export function mcpToolCallLimitForAttempt(
  attempt,
  { reuseExistingEvidence = attempt > 1 } = {},
) {
  if (!Number.isSafeInteger(attempt) || attempt < 1) {
    throw new Error("MCP attempt must be a positive integer");
  }
  return reuseExistingEvidence
    ? MCP_REPAIR_TOOL_CALL_LIMIT
    : MCP_INITIAL_TOOL_CALL_LIMIT;
}

export function createMcpToolBudgetGuard(maxToolCalls) {
  if (!Number.isSafeInteger(maxToolCalls) || maxToolCalls < 1) {
    throw new Error("MCP tool-call budget must be a positive integer");
  }

  let toolCalls = 0;
  return {
    inspect(message) {
      if (message?.method !== "tools/call" || message.id === undefined) {
        return null;
      }

      toolCalls += 1;
      if (toolCalls <= maxToolCalls) return null;
      return {
        jsonrpc: "2.0",
        id: message.id,
        error: {
          code: MCP_TOOL_BUDGET_ERROR_CODE,
          message:
            `Playwright tool-call budget exhausted after ${maxToolCalls} calls. ` +
            "Do not retry or call another tool; return the final schema JSON now using existing evidence.",
        },
      };
    },
    get toolCalls() {
      return toolCalls;
    },
  };
}

function writeJsonLine(stream, value) {
  stream.write(`${JSON.stringify(value)}\n`);
}

export async function runMcpToolBudgetProxy(argv = process.argv.slice(2)) {
  const [limitText, command, ...args] = argv;
  const maxToolCalls = Number(limitText);
  if (!command) {
    throw new Error("MCP tool-budget proxy requires a server command");
  }

  const guard = createMcpToolBudgetGuard(maxToolCalls);
  const child = spawn(command, args, { stdio: ["pipe", "pipe", "pipe"] });
  child.stdin.on("error", () => {});
  child.stderr.pipe(process.stderr);

  const clientLines = createInterface({
    input: process.stdin,
    crlfDelay: Infinity,
  });
  const toolsListRequestIds = new Set();
  const forwardToServer = (line) => {
    if (child.stdin.write(`${line}\n`)) return;
    clientLines.pause();
    child.stdin.once("drain", () => clientLines.resume());
  };

  clientLines.on("line", (line) => {
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      forwardToServer(line);
      return;
    }

    const rejection = guard.inspect(message);
    if (rejection) {
      writeJsonLine(process.stdout, rejection);
      return;
    }
    if (
      message.method === "tools/call" &&
      message.params?.name === BROWSER_RUN_CODE_TOOL_NAME
    ) {
      writeJsonLine(
        process.stdout,
        jsonRpcError(message.id, -32601, "Tool not found"),
      );
      return;
    }
    if (message.method === "tools/list" && message.id !== undefined) {
      toolsListRequestIds.add(JSON.stringify(message.id));
    }
    const rewritten = rewriteBrowserHoldKeyCall(message);
    if (rewritten.error) writeJsonLine(process.stdout, rewritten.error);
    else forwardToServer(JSON.stringify(rewritten.message));
  });
  clientLines.on("close", () => child.stdin.end());

  const serverLines = createInterface({
    input: child.stdout,
    crlfDelay: Infinity,
  });
  serverLines.on("line", (line) => {
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      process.stdout.write(`${line}\n`);
      return;
    }
    const requestId =
      message.id === undefined ? null : JSON.stringify(message.id);
    if (requestId !== null && toolsListRequestIds.delete(requestId)) {
      message = exposeBrowserHoldKeyTool(message);
    }
    writeJsonLine(process.stdout, message);
  });

  return new Promise((resolve, reject) => {
    child.once("error", reject);
    child.once("close", (code, signal) => {
      if (signal) {
        reject(new Error(`MCP server exited with signal ${signal}`));
      } else {
        resolve(code ?? 1);
      }
    });
  });
}

const invokedDirectly =
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (invokedDirectly) {
  runMcpToolBudgetProxy()
    .then((exitCode) => {
      process.exitCode = exitCode;
    })
    .catch((error) => {
      process.stderr.write(`${error.message}\n`);
      process.exitCode = 1;
    });
}
