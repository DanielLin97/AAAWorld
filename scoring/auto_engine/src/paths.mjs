import { fileURLToPath } from "node:url";
import path from "node:path";
import { createRequire } from "node:module";

export const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const rubricPath = path.join(projectRoot, "config", "rubric.json");
export const modelSchemaPath = path.join(projectRoot, "schemas", "model-evaluation.schema.json");
export const mcpToolBudgetProxyPath = path.join(projectRoot, "src", "mcp-tool-budget-proxy.mjs");
export const playwrightMcpCliPath = path.join(projectRoot, "node_modules", "@playwright", "mcp", "cli.js");
export const threeModulePath = path.join(path.dirname(createRequire(import.meta.url).resolve("three")), "three.module.js");
export const promptTemplatePath = path.join(projectRoot, "instructions.txt");
