import { readJson } from "./fs-utils.mjs";
import { rubricPath } from "./paths.mjs";

let cachedRubric;

export async function loadRubric() {
  if (!cachedRubric) {
    cachedRubric = await readJson(rubricPath);
    validateRubric(cachedRubric);
  }
  return cachedRubric;
}

export function validateRubric(rubric) {
  if (rubric.rubric_version !== "threejs-objective-v1" || !Array.isArray(rubric.items)) {
    throw new Error("Invalid rubric metadata");
  }
  const protocol = rubric.evaluation_protocol;
  const requiredProtocolFields = [
    "viewport_width", "viewport_height", "device_scale_factor",
    "navigation_timeout_ms_default", "interactive_time_max_ms",
    "continuous_play_min_ms", "continuous_play_target_ms",
    "resize_test_width", "resize_test_height", "rapid_input_count_min",
    "fps_sample_min_ms", "fps_pass_average_min",
    "fps_sustained_low_window_ms", "fps_sustained_low_threshold",
    "long_task_fail_threshold_ms", "visible_stall_fail_threshold_ms",
    "memory_sample_min_ms", "memory_growth_fail_bytes",
    "memory_growth_fail_ratio"
  ];
  if (!protocol || typeof protocol !== "object") {
    throw new Error("Rubric is missing evaluation_protocol");
  }
  for (const field of requiredProtocolFields) {
    if (typeof protocol[field] !== "number" || !Number.isFinite(protocol[field]) || protocol[field] <= 0) {
      throw new Error(`Invalid evaluation protocol field: ${field}`);
    }
  }
  const ids = new Set();
  let total = 0;
  for (const item of rubric.items) {
    if (ids.has(item.id)) throw new Error(`Duplicate rubric id: ${item.id}`);
    ids.add(item.id);
    if (!Number.isInteger(item.max_score) || item.max_score <= 0) {
      throw new Error(`Invalid max score for ${item.id}`);
    }
    total += item.max_score;
  }
  if (total !== 100) throw new Error(`Rubric total must be 100, received ${total}`);
  if (rubric.items.length !== 41) throw new Error(`Rubric must contain 41 items, received ${rubric.items.length}`);
}

export function blockedScores(rubric, gateCheckId, reason, evidenceRefs = ["evidence/preflight.json"]) {
  return Object.fromEntries(rubric.items.map((item) => [item.id, {
    id: item.id,
    category: item.category,
    name: item.name,
    max_score: item.max_score,
    applicable: null,
    status: "blocked_by_gate",
    score: 0,
    actions: [],
    expected: item.criterion,
    observed: `前置门禁 ${gateCheckId} 失败，未执行此评分项。${reason}`,
    evidence_summary: `该项未评分：游戏未通过前置门禁 ${gateCheckId}。${reason}`,
    evidence_refs: evidenceRefs,
    confidence: "high"
  }]));
}
