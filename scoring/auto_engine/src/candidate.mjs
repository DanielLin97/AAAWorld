import { readFile, realpath, stat } from "node:fs/promises";
import path from "node:path";
import Ajv2020 from "ajv/dist/2020.js";
import { isPathInside, readJson } from "./fs-utils.mjs";
import { modelSchemaPath } from "./paths.mjs";
import { loadRubric } from "./rubric.mjs";

export const PLAYER_GUIDE_MAX_LENGTH = 140;

export function normalizePlayerGuide(value) {
  if (typeof value !== "string") return null;
  const compact = value.trim().replace(/\s+/g, " ");
  if (!compact || !/[\u3400-\u4dbf\u4e00-\u9fff]/u.test(compact)) return null;

  const withoutEnding = compact.replace(/[。！？!?]+$/u, "");
  if (
    withoutEnding.length < 8 ||
    withoutEnding.length >= PLAYER_GUIDE_MAX_LENGTH ||
    /[。！？!?]/u.test(withoutEnding)
  ) {
    return null;
  }
  return `${withoutEnding}。`;
}

export function normalizeCandidateStatusFields(candidate, rubric) {
  if (!candidate || typeof candidate !== "object" || !candidate.scores) {
    return candidate;
  }
  const normalized = structuredClone(candidate);
  if (Object.hasOwn(normalized, "player_guide")) {
    normalized.player_guide = normalizePlayerGuide(normalized.player_guide);
  }
  const rubricById = new Map(rubric.items.map((item) => [item.id, item]));
  for (const [id, score] of Object.entries(normalized.scores)) {
    const rubricItem = rubricById.get(id);
    if (!score || typeof score !== "object" || !rubricItem) continue;
    if (["passed", "partial", "failed", "not_observable"].includes(score.status)) {
      score.applicable = true;
    }
    if (score.status === "passed") score.score = rubricItem.max_score;
    if (["failed", "not_observable"].includes(score.status)) score.score = 0;
    if (score.status === "not_applicable") {
      score.applicable = false;
      score.score = 0;
      score.actions = [];
    }
    if (score.status === "blocked_by_gate") {
      score.applicable = null;
      score.score = 0;
      score.actions = [];
    }
  }
  return normalized;
}

function roundHalfUpOne(value) {
  return Math.round((value + Number.EPSILON) * 10) / 10;
}

const MAX_VALIDATION_EVIDENCE_TEXT_BYTES = 2 * 1024 * 1024;
const TEXT_EVIDENCE_EXTENSION_PATTERN = /\.(?:json|md|ya?ml|txt|log)$/i;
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

function hasText(value) {
  return typeof value === "string" && value.trim().length > 0;
}

function hasDuplicateStrings(values) {
  return Array.isArray(values) && new Set(values).size !== values.length;
}

function isSafeEvidenceReference(reference) {
  return (
    typeof reference === "string" &&
    /^[A-Za-z0-9._/-]+$/.test(reference) &&
    !reference.startsWith("/") &&
    !reference.split("/").includes("..")
  );
}

function isAttemptImageReference(reference) {
  return (
    typeof reference === "string" &&
    /^evidence\/attempt-[1-9]\d*\/[A-Za-z0-9._/-]+\.(?:png|jpe?g|webp)$/i.test(
      reference,
    ) &&
    !reference.split("/").includes("..")
  );
}

function performanceEvidenceText(item) {
  return [
    ...(Array.isArray(item.actions) ? item.actions : []),
    item.expected,
    item.observed,
    item.evidence_summary,
  ]
    .filter((value) => typeof value === "string")
    .join("\n");
}

function scoreEvidenceText(item) {
  return [
    ...(Array.isArray(item.actions) ? item.actions : []),
    item.expected,
    item.observed,
    item.evidence_summary,
  ]
    .filter((value) => typeof value === "string")
    .join("\n");
}

function scoreConclusionText(item) {
  return [item?.observed, item?.evidence_summary]
    .filter((value) => typeof value === "string")
    .join("\n");
}

function explicitlyLacksGameplayPointerFeedback(item) {
  const conclusionText = scoreConclusionText(item);
  return (
    /(?:没有|未能|未|无法|不能|缺少)[^。；;\n]{0,80}(?:游戏内|玩法|玩家|敌人|目标|射击|攻击|命中|弹药|挥砍|技能|拾取|拖拽|选择|反馈|in-game|gameplay|player|enemy|target|shot|attack|hit|ammo|drag|select|feedback)/i.test(
      conclusionText,
    ) ||
    /(?:游戏内|玩法|玩家|敌人|目标|射击|攻击|命中|弹药|挥砍|技能|拾取|拖拽|选择|反馈|in-game|gameplay|player|enemy|target|shot|attack|hit|ammo|drag|select|feedback)[^。；;\n]{0,80}(?:没有|未能|未|无法|不能|不足|缺少)/i.test(
      conclusionText,
    )
  );
}

function hasVerifiedViewportInteractionSequence(calls) {
  for (let resizeIndex = 0; resizeIndex < calls.length; resizeIndex += 1) {
    const resizeCall = calls[resizeIndex];
    if (
      resizeCall?.tool !== "browser_resize" ||
      !Number.isInteger(resizeCall?.arguments?.width) ||
      !Number.isInteger(resizeCall?.arguments?.height) ||
      (resizeCall.arguments.width === 1280 && resizeCall.arguments.height === 720)
    ) {
      continue;
    }
    const restoreIndex = calls.findIndex(
      (call, index) =>
        index > resizeIndex &&
        call?.tool === "browser_resize" &&
        call?.arguments?.width === 1280 &&
        call?.arguments?.height === 720,
    );
    if (restoreIndex === -1) continue;
    const inputIndex = calls.findIndex(
      (call, index) =>
        index > resizeIndex &&
        index < restoreIndex &&
        PLAYWRIGHT_INPUT_TOOLS.has(call?.tool),
    );
    if (inputIndex === -1) continue;
    const observationIndex = calls.findIndex(
      (call, index) =>
        index > inputIndex &&
        index < restoreIndex &&
        PLAYWRIGHT_OBSERVATION_TOOLS.has(call?.tool),
    );
    if (observationIndex === -1) continue;
    return true;
  }
  return false;
}

function uniqueVisibleRound(text) {
  const rounds = new Set(
    [...String(text || "").matchAll(/(?:回合|round)\s*[:：#-]?\s*(\d{1,4})\b/gi)]
      .map((match) => Number(match[1])),
  );
  return rounds.size === 1 ? [...rounds][0] : null;
}

function declaredEndTurnRoundAdvances(calls) {
  const advances = [];
  for (let inputIndex = 0; inputIndex < calls.length; inputIndex += 1) {
    const inputCall = calls[inputIndex];
    if (
      !["browser_press_key", "browser_hold_key"].includes(inputCall?.tool) ||
      !/^(?:Space| )$/i.test(String(inputCall?.arguments?.key || ""))
    ) {
      continue;
    }
    const beforeCall = calls
      .slice(0, inputIndex)
      .reverse()
      .find(
        (call) =>
          PLAYWRIGHT_OBSERVATION_TOOLS.has(call?.tool) &&
          uniqueVisibleRound(call?.result_text) !== null,
      );
    const beforeText = beforeCall?.result_text || "";
    if (
      !/(?:结束(?:本)?回合|end\s+(?:the\s+)?turn)[^\n]{0,80}(?:Space|空格)|(?:Space|空格)[^\n]{0,80}(?:结束(?:本)?回合|end\s+(?:the\s+)?turn)/i.test(
        beforeText,
      )
    ) {
      continue;
    }
    let afterCall = null;
    for (let index = inputIndex + 1; index < calls.length; index += 1) {
      const call = calls[index];
      if (PLAYWRIGHT_INPUT_TOOLS.has(call?.tool)) break;
      if (
        PLAYWRIGHT_OBSERVATION_TOOLS.has(call?.tool) &&
        uniqueVisibleRound(call?.result_text) !== null
      ) {
        afterCall = call;
        break;
      }
    }
    const beforeRound = uniqueVisibleRound(beforeText);
    const afterRound = uniqueVisibleRound(afterCall?.result_text);
    if (afterRound === beforeRound + 1) {
      advances.push({ inputCall, afterCall, beforeRound, afterRound });
    }
  }
  return advances;
}

function deniesSpaceKeyboardFeedback(text) {
  return (
    /(?:Space|空格)[^。；;\n]{0,100}(?:没有|未能|未|无法|不能|缺少|no|not|without)[^。；;\n]{0,80}(?:键盘|回合|变化|反馈|结果|响应|推进|keyboard|round|change|feedback|result|response|advance)/i.test(
      text,
    ) ||
    /(?:没有|未能|未|无法|不能|缺少|no|not|without)[^。；;\n]{0,80}(?:Space|空格)[^。；;\n]{0,80}(?:变化|反馈|结果|响应|推进|change|feedback|result|response|advance)/i.test(
      text,
    )
  );
}

function candidateScoreTotals(candidate, rubric) {
  let rawScore = 0;
  let applicableMax = 0;
  for (const rubricItem of rubric.items) {
    const score = candidate.scores?.[rubricItem.id];
    if (!score || score.status === "not_applicable") continue;
    applicableMax += rubricItem.max_score;
    if (Number.isFinite(score.score)) rawScore += score.score;
  }
  return {
    rawScore,
    applicableMax,
    normalizedScore:
      applicableMax > 0
        ? roundHalfUpOne((rawScore / applicableMax) * 100)
        : 0,
  };
}

function normalizedScoreClaims(summary) {
  if (!hasText(summary)) return [];
  return [
    ...summary.matchAll(
      /(?:总分|得分|评分|归一化|标准化|normalized(?:\s+(?:score|total))?|score|rating)[^。；;\n\d]{0,32}(\d+(?:\.\d+)?)\s*\/\s*100\b/gi,
    ),
  ].map((match) => ({
    value: Number(match[1]),
    text: match[1],
  }));
}

function rawScoreFractionClaims(summary) {
  if (!hasText(summary)) return [];
  return [
    ...summary.matchAll(
      /(?:原始(?:得分|分数|总分)?|raw(?:\s+(?:score|total))?)[^。；;\n\d]{0,24}(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)/gi,
    ),
  ].map((match) => ({ rawScore: match[1], applicableMax: match[2] }));
}

function numericTransitionValues(text) {
  const values = new Set();
  const patterns = [
    /(?:从|由|from)\s*[^\d\n]{0,30}(\d+(?:\.\d+)?)\s*(?:降至|降到|下降到|升至|升到|上升到|变为|变成|到|至|→|->|to)\s*(\d+(?:\.\d+)?)/gi,
    /(\d+(?:\.\d+)?)\s*(?:→|->)\s*(\d+(?:\.\d+)?)/g,
  ];
  for (const pattern of patterns) {
    for (const match of text.matchAll(pattern)) {
      values.add(match[1]);
      values.add(match[2]);
    }
  }
  return [...values];
}

function evidenceContainsNumber(text, value) {
  const escaped = value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|[^\\d.])${escaped}(?![\\d.])`).test(text);
}

function hasExplicitPlayerGameplayAction(actions) {
  if (!Array.isArray(actions)) return false;
  const gameplayContext =
    "(?:游戏(?:区域|内)?|玩法|核心|目标|对象|敌人|建筑|技能|策略|战术|路径|回合|一盘|结算|阶段|关卡|卡牌|模拟|推进|下一周|周报|周次|经营|生涯|营造|赛事|比赛|game(?:\s+area|play)?|core|target|object|enemy|building|skill|strategy|tactic|path|turn|round|phase|level|card|simulate|advance|next\s+week|weekly\s+report|career|management|season|match|game)";
  const pointerGameplayAction = new RegExp(
    `(?:点击|单击|选择|选中|确认|推进|模拟|操作|执行|触发|尝试|click|select|choose|confirm|advance|simulate|operate|execute|trigger|attempt)[^。；;\\n]{0,60}${gameplayContext}|${gameplayContext}[^。；;\\n]{0,60}(?:点击|单击|选择|选中|确认|推进|模拟|操作|执行|触发|尝试|click|select|choose|confirm|advance|simulate|operate|execute|trigger|attempt)`,
    "i",
  );
  return actions.some((action) => {
    if (!hasText(action)) return false;
    return /(?:按下|按住|长按|连按|按|使用)\s*(?:WASD|方向键|空格|Space|Shift|Ctrl|Alt|[WASDQERFC123])\b|(?:移动|转向|跳跃|攻击|射击|开火|挥砍|施法|冲刺|闪避|格挡|防御|瞄准|投掷|拾取|收集|驾驶|加速|刹车|切换武器|释放技能|放置|建造|铺设|部署|搭建|建构|安装|种植|采矿|采集|move|turn|jump|attack|shoot|fire|cast|dodge|dash|block|aim|throw|collect|pick\s*up|drive|accelerate|brake|place|build|construct|deploy|install|craft|mine|harvest|plant)/i.test(
      action,
    ) || pointerGameplayAction.test(action);
  });
}

function hasRapidInputSequence(calls, minimumCount) {
  for (let index = 0; index < calls.length; index += 1) {
    const call = calls[index];
    if (
      call?.tool !== "browser_mouse_click_xy" ||
      !Number.isInteger(call?.arguments?.clickCount) ||
      call.arguments.clickCount < minimumCount
    ) {
      continue;
    }
    if (
      calls
        .slice(index + 1)
        .some((laterCall) =>
          [
            "browser_console_messages",
            "browser_snapshot",
            "browser_take_screenshot",
            "browser_wait_for",
          ].includes(laterCall?.tool),
        )
    ) {
      return true;
    }
  }
  return false;
}

function isTutorialOverlayText(text) {
  if (!hasText(text)) return false;
  return (
    /(?:\b(?:SKIP|NEXT|GOT\s+IT|CLOSE)\b|继续|跳过|知道了|明白了)/i.test(
      text,
    ) &&
    /(?:tutorial|how\s+to|you\s+are|cards?\s+act|教程|教学|说明|引导)/i.test(
      text,
    )
  );
}

function claimsSkipAsCoreGameplay(text) {
  if (!/(?:\b(?:SKIP|NEXT|GOT\s+IT|CLOSE)\b|继续|跳过|知道了|明白了)/i.test(text)) {
    return false;
  }
  if (
    /(?:\b(?:SKIP|NEXT|GOT\s+IT|CLOSE)\b|继续|跳过|知道了|明白了)[^。；;\n]{0,80}(?:仅|只|只是|用于)[^。；;\n]{0,40}(?:关闭|移除|跳过)[^。；;\n]{0,40}(?:教程|教学|说明|引导|覆盖层)/i.test(
      text,
    )
  ) {
    return false;
  }
  return /(?:\b(?:SKIP|NEXT|GOT\s+IT|CLOSE)\b|继续|跳过|知道了|明白了)[^。；;\n]{0,60}(?:核心|玩法动作|回合(?:控制|操作)|规则动作)|(?:核心|玩法动作|回合(?:控制|操作)|规则动作)[^。；;\n]{0,60}(?:\b(?:SKIP|NEXT|GOT\s+IT|CLOSE)\b|继续|跳过|知道了|明白了)/i.test(
    text,
  );
}

function isInspectablePageObservation(call) {
  if (!PLAYWRIGHT_OBSERVATION_TOOLS.has(call?.tool) || !hasText(call?.result_text)) {
    return false;
  }
  if (call.tool === "browser_snapshot") return true;
  return (
    call.tool === "browser_wait_for" &&
    /(?:```ya?ml|\[box=|(?:^|\n)\s*-\s+(?:generic|button|heading|paragraph)\b|\b(?:ROUND|回合|HUD|health|生命)\b)/im.test(
      call.result_text,
    )
  );
}

function tutorialOverlayControlAttempts(calls) {
  const attempts = [];
  for (let index = 0; index < calls.length; index += 1) {
    const call = calls[index];
    if (!PLAYWRIGHT_INPUT_TOOLS.has(call?.tool)) continue;
    const callText = `${JSON.stringify(call?.arguments || {})}\n${call?.result_text || ""}`;
    if (!/(?:\b(?:SKIP|NEXT|GOT\s+IT|CLOSE)\b|继续|跳过|知道了|明白了)/i.test(callText)) {
      continue;
    }
    const beforeCall = calls
      .slice(0, index)
      .reverse()
      .find(isInspectablePageObservation);
    if (!isTutorialOverlayText(beforeCall?.result_text)) continue;
    let afterCall = null;
    let afterIndex = -1;
    for (let candidateIndex = index + 1; candidateIndex < calls.length; candidateIndex += 1) {
      const candidate = calls[candidateIndex];
      if (PLAYWRIGHT_INPUT_TOOLS.has(candidate?.tool)) break;
      if (isInspectablePageObservation(candidate)) {
        afterCall = candidate;
        afterIndex = candidateIndex;
        break;
      }
    }
    attempts.push({
      inputIndex: index,
      afterIndex,
      dismissed:
        afterCall !== null && !isTutorialOverlayText(afterCall.result_text),
    });
  }
  return attempts;
}

function hasTenSecondWaitEndingInTutorial(calls) {
  const invalidWaitIndices = [];
  for (let index = 0; index < calls.length; index += 1) {
    const call = calls[index];
    if (call?.tool !== "browser_wait_for" || Number(call?.arguments?.time) < 10) {
      continue;
    }
    const observation = calls.slice(index).find(isInspectablePageObservation);
    if (isTutorialOverlayText(observation?.result_text)) invalidWaitIndices.push(index);
  }
  if (invalidWaitIndices.length === 0) return false;
  const confirmedDismissals = tutorialOverlayControlAttempts(calls).filter(
    (attempt) => attempt.dismissed,
  );
  return invalidWaitIndices.some((waitIndex) => {
    const dismissal = confirmedDismissals.find(
      (attempt) => attempt.inputIndex > waitIndex,
    );
    if (!dismissal) return true;
    return !calls.slice(dismissal.afterIndex + 1).some(
      (call) =>
        call?.tool === "browser_wait_for" && Number(call?.arguments?.time) >= 10,
    );
  });
}

function hasDeclaredBlockGainSequence(calls) {
  for (let index = 0; index < calls.length; index += 1) {
    const call = calls[index];
    if (call?.tool !== "browser_click") continue;
    const beforeCall = calls
      .slice(0, index)
      .reverse()
      .find(isInspectablePageObservation);
    const beforeText = beforeCall?.result_text;
    if (!hasText(beforeText) || isTutorialOverlayText(beforeText)) continue;
    const inputText = JSON.stringify(call.arguments || {}).toLowerCase();
    const declarations = [
      ...beforeText.matchAll(/(?:Gain|获得)\s*(\d{1,4})\s*(?:Block|格挡|护盾)/gi),
    ];
    for (const declaration of declarations) {
      const gain = Number(declaration[1]);
      const declarationStart = Math.max(0, declaration.index - 80);
      const context = beforeText.slice(declarationStart, declaration.index).toLowerCase();
      const contextTokens = context.match(/[a-z][a-z0-9_-]{2,}|[\p{Script=Han}]{2,}/gu) || [];
      const identifiesAction =
        /(?:block|格挡|护盾)/i.test(inputText) ||
        contextTokens.some(
          (token) =>
            !["generic", "button", "round"].includes(token) &&
            inputText.replaceAll("-", " ").includes(token.replaceAll("-", " ")),
        );
      if (!identifiesAction) continue;
      const visibleBlockValues = (text) => [
        ...String(text || "").matchAll(
          /(?:▮|🛡)\s*(\d{1,4})\b|(?:BLOCK|格挡|护盾)\s*[:：]?\s*(\d{1,4})\b/gi,
        ),
      ].map((match) => Number(match[1] || match[2]));
      const beforeValues = visibleBlockValues(beforeText);
      let afterCall = null;
      for (let candidateIndex = index + 1; candidateIndex < calls.length; candidateIndex += 1) {
        const candidate = calls[candidateIndex];
        if (PLAYWRIGHT_INPUT_TOOLS.has(candidate?.tool)) break;
        if (isInspectablePageObservation(candidate)) {
          afterCall = candidate;
          break;
        }
      }
      if (!afterCall) continue;
      const afterValues = visibleBlockValues(afterCall.result_text);
      const expectedValues = beforeValues.length > 0
        ? beforeValues.map((value) => value + gain)
        : [gain];
      if (expectedValues.some((value) => afterValues.includes(value))) return true;
    }
  }
  return false;
}

function claimsSpeculativeTargetFailure(text) {
  return (
    /(?:疑似|猜测|推测|估计|大概)[^。；;\n]{0,60}(?:目标|对象|区域|棱晶|矿簇|按钮)/i.test(text) ||
    /(?:suspect(?:ed)?|speculative|guess(?:ed)?|approx(?:imate)?)[^.;\n]{0,60}(?:target|object|area|cluster|button)/i.test(text) ||
    /(?:点空|点击空白|空白区域|没有点中|未命中|missed\s+(?:the\s+)?target|clicked?\s+(?:empty|blank)\s+(?:space|area))/i.test(text)
  );
}

function isPreparationUiText(text) {
  if (!hasText(text)) return false;
  return /(?:选择(?:角色|人物|武者|英雄)|角色选择|人物选择|武者选择|英雄选择|主选单|主菜单|操作说明|比赛设置|车库|how\s+to\s+play|character\s+select|choose\s+(?:a\s+)?character|select\s+(?:a\s+)?character|main\s+menu|race\s+setup|garage|button\s+"(?:START(?:\s+RACE)?|PLAY|CONTINUE|BEGIN|ENTER\s+THE\s+GRID|DEPLOY)[^"\n]*")/i.test(
    text,
  );
}

function isTransientGameplayPhaseText(text) {
  if (!hasText(text)) return false;
  if (
    /(?:\b(?:COUNTDOWN|ROUND\s+START|BATTLE\s+START|COMBAT\s+START|RACE\s+START|STARTING\s+(?:IN|SOON)|GET\s+READY|WAIT(?:ING)?\s+FOR\s+(?:GO|START)|RED\s+LIGHTS?)\b|倒计时|回合(?:即将)?开始|战斗(?:即将)?开始|战斗开场|开战(?:倒计时|准备)|等待(?:比赛|回合|战斗)?开始|起跑红灯|[一二三四五1-5]\s*(?:盏|个)?红灯)/i.test(
      text,
    )
  ) {
    return true;
  }
  const hasRaceClockLabel = /(?:\bTIME\b|RACE\s*TIME|比赛时间|计时)/i.test(
    text,
  );
  const hasZeroRaceClock = /(?:^|[^\d])0{1,2}:00(?:\.0+)?\b/.test(text);
  if (!hasRaceClockLabel || !hasZeroRaceClock) return false;
  const racingSignals = [
    /\bLAP\s*\d+\s*\/\s*\d+\b|圈数?\s*[:：]?\s*\d+\s*\/\s*\d+/i,
    /\b(?:KM\/H|MPH)\b|(?:GEAR|挡位)\s*[:：]?\s*(?:N|\d+)/i,
    /\b(?:RACE|RACING|CIRCUIT|GRID)\b|比赛|赛道|起跑/i,
  ].filter((pattern) => pattern.test(text)).length;
  return racingSignals >= 2;
}

function gameplayInputSignature(call) {
  if (!PLAYWRIGHT_INPUT_TOOLS.has(call?.tool)) return null;
  if (["browser_press_key", "browser_hold_key"].includes(call.tool)) {
    const key = String(call?.arguments?.key || "").trim();
    if (!key || /^(?:Enter|NumpadEnter|Escape|Esc)$/i.test(key)) return null;
    return `key:${key.toUpperCase()}`;
  }
  if (call.tool === "browser_click") {
    const target = String(
      call?.arguments?.element || call?.arguments?.target || "",
    )
      .trim()
      .toLowerCase();
    return target ? `click:${target}` : "pointer:click";
  }
  if (call.tool === "browser_mouse_click_xy") return "pointer:click";
  if (["browser_drag", "browser_mouse_drag_xy"].includes(call.tool)) {
    return "pointer:drag";
  }
  if (["browser_mouse_down", "browser_mouse_up"].includes(call.tool)) {
    return "pointer:hold";
  }
  if (call.tool === "browser_mouse_wheel") return "pointer:wheel";
  return call.tool;
}

function observedGameplayFailureAttempts(calls) {
  const attempts = [];
  for (let index = 0; index < calls.length; index += 1) {
    const call = calls[index];
    const signature = gameplayInputSignature(call);
    if (!signature) continue;
    const beforeCall = calls
      .slice(0, index)
      .reverse()
      .find(isInspectablePageObservation);
    if (!beforeCall || isPreparationUiText(beforeCall.result_text)) continue;
    const afterCalls = [];
    for (let candidateIndex = index + 1; candidateIndex < calls.length; candidateIndex += 1) {
      const candidate = calls[candidateIndex];
      if (PLAYWRIGHT_INPUT_TOOLS.has(candidate?.tool)) break;
      if (
        PLAYWRIGHT_OBSERVATION_TOOLS.has(candidate?.tool) &&
        hasText(candidate?.result_text)
      ) {
        afterCalls.push(candidate);
      }
    }
    if (afterCalls.length === 0) continue;
    attempts.push({
      call,
      signature,
      transient:
        isTransientGameplayPhaseText(beforeCall.result_text) ||
        afterCalls.some((afterCall) =>
          isTransientGameplayPhaseText(afterCall.result_text),
        ),
    });
  }
  return attempts;
}

function namedHudStates(text) {
  if (!hasText(text)) return new Set();
  const labels = new Set(
    [...text.matchAll(/-\s+(?:generic|button)\s+"([^"\n]{2,80})"(?=\s+\[)/g)].map(
      (match) => match[1].trim().replace(/\s+/g, " ").toUpperCase(),
    ),
  );
  const states = new Set();
  for (const match of text.matchAll(
    /-\s+(?:generic|button)(?:\s+\[[^\]\n]*\])+\s*:\s*"?([^"\n]+?)"?\s*$/gm,
  )) {
    const value = match[1].trim().replace(/\s+/g, " ").toUpperCase();
    if (labels.has(value)) states.add(value);
  }
  return states;
}

function namedControlForNumericKey(text, key) {
  if (!hasText(text)) return null;
  const escapedKey = key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = text.match(
    new RegExp(
      `-\\s+(?:generic|button)\\s+"([^"\\n]{2,80})"[^\\n]*:\\s*"?${escapedKey}"?\\s*$`,
      "mi",
    ),
  );
  return match ? match[1].trim().replace(/\s+/g, " ").toUpperCase() : null;
}

function hasNumericKeyNamedStateTransition(calls) {
  for (let index = 1; index < calls.length - 1; index += 1) {
    const call = calls[index];
    const key = String(call?.arguments?.key || "");
    if (call?.tool !== "browser_press_key" || !/^[1-9]$/.test(key)) continue;
    const beforeText = calls[index - 1]?.result_text;
    const afterText = calls[index + 1]?.result_text;
    const selectedControl =
      namedControlForNumericKey(beforeText, key) ||
      namedControlForNumericKey(afterText, key);
    if (!selectedControl) continue;
    const beforeStates = namedHudStates(beforeText);
    const afterStates = namedHudStates(afterText);
    if (!beforeStates.has(selectedControl) && afterStates.has(selectedControl)) {
      return true;
    }
  }
  return false;
}

function normalizedKeyboardKey(value) {
  const key = String(value || "");
  if (/^Key[A-Z]$/i.test(key)) return key.slice(3).toUpperCase();
  if (/^Digit[0-9]$/i.test(key)) return key.slice(5);
  return /^[A-Z0-9]$/i.test(key) ? key.toUpperCase() : null;
}

function keyboardHudState(text, key) {
  if (!hasText(text) || !key) return null;
  const escapedKey = key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const keyMarker = new RegExp(
    `^${escapedKey}\\s*[·:：|—–-]\\s*(.+)$`,
    "i",
  );
  const states = new Set();
  for (const line of text.split(/\r?\n/)) {
    const match = line.match(
      /-\s+(?:generic|button)(?:\s+"[^"\n]*")?(?:\s+\[[^\]\n]*\])*\s*:\s*"?([^"\n]+?)"?\s*$/,
    );
    if (!match) continue;
    const value = match[1].trim().replace(/\s+/g, " ").toUpperCase();
    const stateMatch = value.match(keyMarker);
    if (!stateMatch) continue;
    const state = stateMatch[1].trim().replace(/\s+/g, " ");
    if (
      /(?:MAP|MENU|PAUSE|OVERLAY|INSTRUCTIONS?|INVENTORY|JOURNAL|地图|菜单|暂停|说明|背包|物品栏)/i.test(
        state,
      )
    ) {
      continue;
    }
    states.add(state);
  }
  return states.size === 1 ? [...states][0] : null;
}

function hasKeyboardHudStateTransition(calls) {
  for (let index = 1; index < calls.length - 1; index += 1) {
    const call = calls[index];
    if (call?.tool !== "browser_press_key") continue;
    const key = normalizedKeyboardKey(call?.arguments?.key);
    if (!key || ["I", "M", "P"].includes(key)) continue;
    if (
      calls[index - 1]?.tool !== "browser_snapshot" ||
      calls[index + 1]?.tool !== "browser_snapshot"
    ) {
      continue;
    }
    const beforeState = keyboardHudState(calls[index - 1]?.result_text, key);
    const afterState = keyboardHudState(calls[index + 1]?.result_text, key);
    if (!beforeState || !afterState || beforeState === afterState) continue;
    const beforeWithoutNumbers = beforeState
      .replace(/[-+]?\d+(?:[.,]\d+)?/g, "")
      .replace(/\s+/g, " ")
      .trim();
    const afterWithoutNumbers = afterState
      .replace(/[-+]?\d+(?:[.,]\d+)?/g, "")
      .replace(/\s+/g, " ")
      .trim();
    if (beforeWithoutNumbers === afterWithoutNumbers) continue;
    return true;
  }
  return false;
}

function successfulClickCountsFromSession(text) {
  const counts = new Set();
  const blocks = text.split(/(?=### Tool call: )/g);
  for (const block of blocks) {
    if (!block.startsWith("### Tool call: browser_mouse_click_xy")) continue;
    const count = block.match(/"clickCount"\s*:\s*(\d+)/)?.[1];
    if (!count) continue;
    if (
      /(?:"code"\s*:|### Ran Playwright code|"page"\s*:|"snapshot"\s*:)/.test(
        block,
      )
    ) {
      counts.add(Number(count));
    }
  }
  return counts;
}

async function referencedTextEvidence(root, references, cache) {
  const chunks = [];
  for (const reference of references) {
    if (
      !isSafeEvidenceReference(reference) ||
      !TEXT_EVIDENCE_EXTENSION_PATTERN.test(reference)
    ) {
      continue;
    }
    if (cache.has(reference)) {
      chunks.push(cache.get(reference));
      continue;
    }
    let text = "";
    try {
      const candidatePath = path.resolve(root, reference);
      const [resolvedRoot, resolvedCandidate] = await Promise.all([
        realpath(root),
        realpath(candidatePath),
      ]);
      if (isPathInside(resolvedRoot, resolvedCandidate)) {
        const fileStats = await stat(resolvedCandidate);
        if (
          fileStats.isFile() &&
          fileStats.size <= MAX_VALIDATION_EVIDENCE_TEXT_BYTES
        ) {
          text = await readFile(resolvedCandidate, "utf8");
        }
      }
    } catch {
      text = "";
    }
    cache.set(reference, text);
    chunks.push(text);
  }
  return chunks.join("\n");
}

async function referencedPlaywrightCallSequences(root, references, cache) {
  const sequences = [];
  for (const reference of references) {
    if (!reference.endsWith(".json")) continue;
    const text = await referencedTextEvidence(root, [reference], cache);
    try {
      const parsed = JSON.parse(text);
      if (Array.isArray(parsed?.successful_calls)) {
        sequences.push(parsed.successful_calls);
      }
    } catch {}
  }
  return sequences;
}

function measuredNumber(text, pattern) {
  const match = text.match(pattern);
  if (!match) return null;
  const value = Number(match[1]);
  return Number.isFinite(value) ? { value, unit: match[2]?.toLowerCase() } : null;
}

function timeInMilliseconds(measurement) {
  if (!measurement) return null;
  return ["s", "秒"].includes(measurement.unit)
    ? measurement.value * 1000
    : measurement.value;
}

function bytesFromMeasurement(measurement) {
  if (!measurement) return null;
  const factors = {
    byte: 1,
    bytes: 1,
    字节: 1,
    kb: 1000,
    kib: 1024,
    mb: 1000 ** 2,
    mib: 1024 ** 2,
    gb: 1000 ** 3,
    gib: 1024 ** 3,
  };
  return measurement.value * (factors[measurement.unit] || 1);
}

function mentionsThreshold(text, value, units, alternate = null) {
  const escapedUnits = units.join("|");
  const direct = new RegExp(`${String(value).replace(".", "\\.")}\\s*(?:${escapedUnits})`, "i");
  if (direct.test(text)) return true;
  if (!alternate) return false;
  const alternatePattern = new RegExp(
    `${String(alternate.value).replace(".", "\\.")}\\s*(?:${alternate.units.join("|")})`,
    "i",
  );
  return alternatePattern.test(text);
}

function validatePerformanceEvidence(item, protocol, errors) {
  if (!["10.1", "10.2", "10.3"].includes(item.id)) return;
  if (item.status === "not_observable") return;
  if (!["passed", "failed"].includes(item.status)) return;

  const text = performanceEvidenceText(item);
  if (!/(?:实测|测得|采样|measured|sampled)/i.test(text)) {
    errors.push(`${item.id}: performance evidence must label measured values`);
    return;
  }
  if (!/(?:阈值|标准|上限|下限|threshold|limit|minimum|maximum)/i.test(text)) {
    errors.push(`${item.id}: performance evidence must state protocol thresholds`);
    return;
  }

  let passesProtocol = null;
  if (item.id === "10.1") {
    const interactiveTime = timeInMilliseconds(
      measuredNumber(
        text,
        /(?:可交互时间|interactive\s*time)[^\d\n]{0,40}(\d+(?:\.\d+)?)\s*(ms|毫秒|s|秒)/i,
      ),
    );
    const thresholdPresent = mentionsThreshold(
      text,
      protocol.interactive_time_max_ms,
      ["ms", "毫秒"],
      {
        value: protocol.interactive_time_max_ms / 1000,
        units: ["s", "秒"],
      },
    );
    if (interactiveTime === null || !thresholdPresent) {
      errors.push(
        "10.1: requires measured interactive time and the configured threshold",
      );
      return;
    }
    passesProtocol = interactiveTime <= protocol.interactive_time_max_ms;
  } else if (item.id === "10.2") {
    const averageFps = measuredNumber(
      text,
      /(?:平均帧率|实测帧率|测得帧率|estimated_fps|average\s*fps)[^\d\n]{0,40}(\d+(?:\.\d+)?)\s*(fps|帧\/秒)/i,
    )?.value;
    const lowFpsDuration = timeInMilliseconds(
      measuredNumber(
        text,
        /(?:低于\s*\d+(?:\.\d+)?\s*(?:fps|帧\/秒)|低帧率)[^。；;\n]{0,100}?(\d+(?:\.\d+)?)\s*(ms|毫秒|s|秒)/i,
      ),
    );
    const thresholdsPresent =
      mentionsThreshold(text, protocol.fps_pass_average_min, ["fps", "帧\/秒"]) &&
      mentionsThreshold(text, protocol.fps_sustained_low_threshold, ["fps", "帧\/秒"]) &&
      mentionsThreshold(
        text,
        protocol.fps_sustained_low_window_ms,
        ["ms", "毫秒"],
        {
          value: protocol.fps_sustained_low_window_ms / 1000,
          units: ["s", "秒"],
        },
      );
    if (averageFps === undefined || lowFpsDuration === null || !thresholdsPresent) {
      errors.push(
        "10.2: requires measured average FPS, low-FPS duration, and all configured thresholds",
      );
      return;
    }
    passesProtocol =
      averageFps >= protocol.fps_pass_average_min &&
      lowFpsDuration < protocol.fps_sustained_low_window_ms;
  } else {
    const longestTask = timeInMilliseconds(
      measuredNumber(
        text,
        /(?:最长长任务|长任务耗时|long\s*task)[^\d\n]{0,40}(\d+(?:\.\d+)?)\s*(ms|毫秒|s|秒)/i,
      ),
    );
    const longestStall = timeInMilliseconds(
      measuredNumber(
        text,
        /(?:最长可见停顿|可见卡顿|visible\s*stall)[^\d\n]{0,40}(\d+(?:\.\d+)?)\s*(ms|毫秒|s|秒)/i,
      ),
    );
    const memoryGrowth = bytesFromMeasurement(
      measuredNumber(
        text,
        /(?:内存增长|内存增量|memory\s*growth)[^\d\n]{0,40}(\d+(?:\.\d+)?)\s*(bytes?|字节|kb|kib|mb|mib|gb|gib)/i,
      ),
    );
    const memoryRatio = measuredNumber(
      text,
      /(?:内存增长率|内存增幅|memory\s*growth\s*ratio)[^\d\n]{0,40}(\d+(?:\.\d+)?)\s*(%)/i,
    )?.value;
    const thresholdsPresent =
      mentionsThreshold(
        text,
        protocol.long_task_fail_threshold_ms,
        ["ms", "毫秒"],
      ) &&
      mentionsThreshold(
        text,
        protocol.visible_stall_fail_threshold_ms,
        ["ms", "毫秒"],
      ) &&
      (mentionsThreshold(
        text,
        protocol.memory_growth_fail_bytes,
        ["bytes?", "字节"],
      ) ||
        mentionsThreshold(text, protocol.memory_growth_fail_bytes / 1024 ** 2, ["mib", "mb"])) &&
      (mentionsThreshold(text, protocol.memory_growth_fail_ratio * 100, ["%"]) ||
        mentionsThreshold(text, protocol.memory_growth_fail_ratio, ["ratio", "比率"]));
    if (
      longestTask === null ||
      longestStall === null ||
      memoryGrowth === null ||
      memoryRatio === undefined ||
      !thresholdsPresent
    ) {
      errors.push(
        "10.3: requires measured long-task, visible-stall, and memory-growth values with all configured thresholds",
      );
      return;
    }
    passesProtocol =
      longestTask < protocol.long_task_fail_threshold_ms &&
      longestStall < protocol.visible_stall_fail_threshold_ms &&
      memoryGrowth < protocol.memory_growth_fail_bytes &&
      memoryRatio / 100 < protocol.memory_growth_fail_ratio;
  }

  if ((item.status === "passed") !== passesProtocol) {
    errors.push(
      `${item.id}: status is inconsistent with the measured values and configured thresholds`,
    );
  }
}

async function validateEvidencePath(root, reference, errors) {
  const candidatePath = path.resolve(root, reference);
  if (!isPathInside(root, candidatePath)) {
    errors.push(`Evidence path escapes run directory: ${reference}`);
    return;
  }
  try {
    const [resolvedRoot, resolvedCandidate] = await Promise.all([
      realpath(root),
      realpath(candidatePath),
    ]);
    if (!isPathInside(resolvedRoot, resolvedCandidate)) {
      errors.push(`Evidence symlink escapes run directory: ${reference}`);
      return;
    }
    const fileStats = await stat(resolvedCandidate);
    if (!fileStats.isFile())
      errors.push(`Evidence artifact is not a regular file: ${reference}`);
  } catch {
    errors.push(`Evidence artifact does not exist: ${reference}`);
  }
}

export async function validateModelCandidate(candidate, artifactsRoot) {
  const rubric = await loadRubric();
  const errors = [];
  if (
    !candidate ||
    typeof candidate !== "object" ||
    !candidate.adaptive_gate ||
    !candidate.adaptive_gate.checks ||
    !candidate.scores
  ) {
    return [
      "Candidate is missing adaptive_gate, adaptive_gate.checks, or scores",
    ];
  }
  const gatePassed = candidate.adaptive_gate.passed;
  const gateChecks = candidate.adaptive_gate.checks;
  const hasPlayerGuide = Object.hasOwn(candidate, "player_guide");
  if (hasPlayerGuide) {
    if (gateChecks.G5?.status === "passed") {
      if (normalizePlayerGuide(candidate.player_guide) !== candidate.player_guide) {
        errors.push(
          "player_guide must be one normalized Chinese sentence when G5 passed",
        );
      }
    } else if (candidate.player_guide !== null) {
      errors.push("player_guide must be null when G5 did not pass");
    }
  }
  const textEvidenceCache = new Map();
  let estimatedFps = null;
  try {
    const preflight = await readJson(
      path.join(artifactsRoot, "evidence", "preflight.json"),
    );
    if (Number.isFinite(preflight?.metrics?.estimated_fps)) {
      estimatedFps = preflight.metrics.estimated_fps;
    }
  } catch {
    estimatedFps = null;
  }
  for (const check of Object.values(gateChecks)) {
    if (hasDuplicateStrings(check.evidence_refs))
      errors.push(`${check.id}: duplicate evidence references are forbidden`);
    if (!check.evidence_refs.every(isSafeEvidenceReference))
      errors.push(`${check.id}: unsafe evidence reference`);
  }

  if (gatePassed) {
    if (
      candidate.adaptive_gate.first_failed_check_id !== null ||
      candidate.adaptive_gate.failure_reason !== null
    ) {
      errors.push("Adaptive gate passed but failure fields are not null");
    }
    if (
      gateChecks.G5?.status !== "passed" ||
      gateChecks.G6?.status !== "passed"
    ) {
      errors.push("Adaptive gate passed but G5/G6 are not both passed");
    }
    const g5Summary = gateChecks.G5?.evidence_summary || "";
    const coreGameplayConclusions = ["4.1", "6.1", "6.3", "7.1"]
      .map((id) => scoreConclusionText(candidate.scores[id]))
      .join("\n");
    const admitsNoCoreGameplayEffect =
      /(?:没有|未能|未|无法|不能|缺少)[^。；;\n]{0,100}(?:可归因|玩家|摄像机|移动|攻击|碰撞|拾取|直接玩法|核心(?:结果|动作)|动作状态)[^。；;\n]{0,80}(?:变化|结果|反馈|确认|捕获|证明)?/i.test(
        coreGameplayConclusions,
      ) ||
      /(?:玩家|摄像机|移动|攻击|碰撞|拾取|直接玩法|玩法结果|核心(?:结果|动作)|动作状态)[^。；;\n]{0,100}(?:没有|未能|未|无法|不能|不足|缺少)/i.test(
        coreGameplayConclusions,
      );
    const g5OnlyShowsLiveness =
      /(?:输入|操作|点击|按(?:下|住)|长按)[^。；;\n]{0,120}(?:后|之后)[^。；;\n]{0,50}(?:仍|继续)[^。；;\n]{0,50}(?:运行|进行|可交互|响应)/i.test(
        g5Summary,
      );
    const g5OnlyShowsAuxiliaryUi =
      /(?:打开|展开|切换|关闭|显示|出现)[^。；;\n]{0,60}(?:地图|全图|菜单|暂停|说明|覆盖层|map|menu|pause|instructions?|overlay)|(?:地图|全图|map)[^。；;\n]{0,60}(?:覆盖层|打开|展开|切换|关闭|overlay)/i.test(
        g5Summary,
      );
    if (
      admitsNoCoreGameplayEffect &&
      (g5OnlyShowsLiveness || g5OnlyShowsAuxiliaryUi)
    ) {
      errors.push(
        "G5 passed cannot rely on the game merely remaining responsive or on an auxiliary map/menu overlay when the score evidence admits that no attributable core gameplay effect was observed",
      );
    }
    const g5CallSequences = await referencedPlaywrightCallSequences(
      artifactsRoot,
      gateChecks.G5?.evidence_refs || [],
      textEvidenceCache,
    );
    const tutorialControlAttempted = g5CallSequences.some(
      (calls) => tutorialOverlayControlAttempts(calls).length > 0,
    );
    if (tutorialControlAttempted && claimsSkipAsCoreGameplay(g5Summary)) {
      errors.push(
        "G5 passed cannot describe a SKIP click that only dismisses a tutorial overlay as the attributable core gameplay input",
      );
    }
  } else {
    const failedId = candidate.adaptive_gate.first_failed_check_id;
    const expectedStatuses =
      failedId === "G5"
        ? { G5: "failed", G6: "not_run" }
        : failedId === "G6"
          ? { G5: "passed", G6: "failed" }
          : null;
    if (
      !failedId ||
      !expectedStatuses ||
      gateChecks.G5?.status !== expectedStatuses.G5 ||
      gateChecks.G6?.status !== expectedStatuses.G6 ||
      !hasText(candidate.adaptive_gate.failure_reason)
    ) {
      errors.push(
        "Adaptive gate failure does not follow the G5/G6 short-circuit sequence",
      );
    }
    if (
      failedId === "G5" &&
      !gateChecks.G5?.evidence_refs?.some(isAttemptImageReference)
    ) {
      errors.push(
        "G5 failure requires a successful post-input screenshot from a Playwright attempt; DOM or accessibility snapshots alone cannot prove that a Canvas game is unplayable",
      );
    }
    if (failedId === "G5") {
      const speculativeFailureText = [
        candidate.adaptive_gate.failure_reason,
        gateChecks.G5?.evidence_summary,
      ]
        .filter((value) => typeof value === "string")
        .join("\n");
      if (claimsSpeculativeTargetFailure(speculativeFailureText)) {
        errors.push(
          "G5 failure cannot rely on a suspected target, guessed coordinates, or an admitted empty-space click; positively relocate the declared target after any camera, zoom, drag, or viewport change before concluding that core input failed",
        );
      }
      const g5CallSequences = await referencedPlaywrightCallSequences(
        artifactsRoot,
        gateChecks.G5?.evidence_refs || [],
        textEvidenceCache,
      );
      const gameplayReachedBeforeFailure =
        /(?:进入|到达|显示|已在)[^。；;\n]{0,80}(?:真实)?(?:对战|战斗|游戏|关卡|进行态|赛车|驾驶|比赛|gameplay|battle|combat|race|racing|driving|in[- ]?progress)[^。；;\n]{0,40}(?:画面|状态|HUD)?/i.test(
          speculativeFailureText,
        );
      const observedAttemptGroups = g5CallSequences.map(
        observedGameplayFailureAttempts,
      );
      const hasTransientAttempts = observedAttemptGroups.some((attempts) =>
        attempts.some((attempt) => attempt.transient),
      );
      const postTransientAttempts = observedAttemptGroups.map((attempts) =>
        attempts.filter((attempt) => !attempt.transient),
      );
      if (
        hasTransientAttempts &&
        postTransientAttempts.every(
          (attempts) =>
            new Set(attempts.map((attempt) => attempt.signature)).size < 2,
        )
      ) {
        errors.push(
          "G5 failure cannot count inputs observed during a countdown, starting-light, round-start, battle-opening, or other transient phase; wait for the transient state to end, then perform two distinct reasonable core inputs with a post-input observation for each",
        );
      }
      if (gameplayReachedBeforeFailure) {
        const boundedAttempts = postTransientAttempts.map((attempts) =>
          attempts.map((attempt) => attempt.call),
        );
        if (
          boundedAttempts.some((calls) => calls.length > 0) &&
          boundedAttempts.every(
            (calls) =>
              new Set(calls.map(gameplayInputSignature).filter(Boolean)).size < 2,
          )
        ) {
          errors.push(
            "G5 failure after reaching real gameplay requires two distinct reasonable core-input attempts with post-input observations; menu, tutorial, or character-selection inputs do not count as gameplay failure attempts",
          );
        }
        if (
          estimatedFps !== null &&
          estimatedFps < 5 &&
          boundedAttempts.some(
            (calls) =>
              calls.some(
                (call) =>
                  call?.tool === "browser_press_key" &&
                  /^(?:(?:Key)?[WASD]|Arrow(?:Up|Down|Left|Right))$/i.test(
                    String(call?.arguments?.key || ""),
                  ),
              ) &&
              !calls.some(
                (call) =>
                  call?.tool === "browser_hold_key" &&
                  /^(?:(?:Key)?[WASD]|Arrow(?:Up|Down|Left|Right))$/i.test(
                    String(call?.arguments?.key || ""),
                  ),
              ),
          )
        ) {
          errors.push(
            "G5 failure at under 5 FPS cannot count an instantaneous movement-key press as a valid gameplay failure attempt; use browser_hold_key across at least one rendered frame and observe afterward",
          );
        }
      }
      if (g5CallSequences.some(hasKeyboardHudStateTransition)) {
        errors.push(
          "G5 failure contradicts cited Playwright evidence: a keyboard input changed a key-specific HUD state",
        );
      }
      const heldMovementKey = g5CallSequences.some((calls) =>
        calls.some(
          (call) =>
            call?.tool === "browser_hold_key" &&
            /^(?:(?:Key)?[WASD]|Arrow(?:Up|Down|Left|Right))$/i.test(
              call?.arguments?.key || "",
            ),
        ),
      );
      if (
        heldMovementKey &&
        /(?:速度|speed)[^\n]{0,40}(?:0(?:\.0+)?\s*(?:m\/s)?|归零)/i.test(
          gateChecks.G5?.evidence_summary || "",
        )
      ) {
        errors.push(
          "G5 failure cannot use zero speed observed after browser_hold_key auto-release as proof that movement failed; compare player, camera, and fixed-scene geometry before and after the held input",
        );
      }
    }
  }

  for (const rubricItem of rubric.items) {
    const item = candidate.scores[rubricItem.id];
    if (!item) {
      errors.push(`Missing score ${rubricItem.id}`);
      continue;
    }
    if (!gatePassed) {
      if (
        item.status !== "blocked_by_gate" ||
        item.score !== 0 ||
        item.applicable !== null ||
        !Array.isArray(item.actions) ||
        item.actions.length !== 0
      ) {
        errors.push(
          `${item.id}: gate failure requires blocked_by_gate, null applicability, zero score, and no actions`,
        );
      }
      if (
        !Array.isArray(item.evidence_refs) ||
        item.evidence_refs.length === 0
      ) {
        errors.push(
          `${item.id}: every score requires at least one evidence reference`,
        );
      }
      continue;
    }
    if (item.status === "blocked_by_gate")
      errors.push(`${item.id}: blocked_by_gate is forbidden after gate pass`);
    if (
      item.status === "passed" &&
      (item.applicable !== true || item.score !== rubricItem.max_score)
    ) {
      errors.push(
        `${item.id}: passed must be applicable and receive max score`,
      );
    }
    if (
      item.status === "partial" &&
      (item.applicable !== true ||
        item.score <= 0 ||
        item.score >= rubricItem.max_score)
    ) {
      errors.push(
        `${item.id}: partial score must be strictly between zero and max`,
      );
    }
    if (
      ["failed", "not_observable"].includes(item.status) &&
      (item.applicable !== true || item.score !== 0)
    ) {
      errors.push(
        `${item.id}: ${item.status} must be applicable with zero score`,
      );
    }
    if (item.status === "not_applicable") {
      if (rubricItem.applicability !== "conditional")
        errors.push(`${item.id}: required rubric item cannot be N/A`);
      if (
        item.applicable !== false ||
        item.score !== 0 ||
        !Array.isArray(item.actions) ||
        item.actions.length !== 0
      ) {
        errors.push(
          `${item.id}: N/A must be non-applicable, unattempted, and zero`,
        );
      }
    } else if (!Array.isArray(item.actions) || item.actions.length === 0) {
      errors.push(`${item.id}: attempted status requires at least one action`);
    }
    if (rubricItem.max_score === 1 && item.status === "partial")
      errors.push(`${item.id}: max-1 item cannot be partial`);
    validatePerformanceEvidence(item, rubric.evaluation_protocol, errors);
    if (!Array.isArray(item.evidence_refs) || item.evidence_refs.length === 0)
      errors.push(
        `${item.id}: every score requires at least one evidence reference`,
      );
    else if (hasDuplicateStrings(item.evidence_refs))
      errors.push(`${item.id}: duplicate evidence references are forbidden`);
    else if (!item.evidence_refs.every(isSafeEvidenceReference))
      errors.push(`${item.id}: unsafe evidence reference`);

    const itemText = scoreEvidenceText(item);
    const referencedText = await referencedTextEvidence(
      artifactsRoot,
      item.evidence_refs,
      textEvidenceCache,
    );
    const semanticCallSequences = [
      "4.1",
      "4.4",
      "5.1",
      "6.1",
      "6.2",
      "6.3",
      "7.1",
      "7.2",
      "8.1",
      "8.2",
      "8.3",
    ].includes(item.id)
      ? await referencedPlaywrightCallSequences(
          artifactsRoot,
          item.evidence_refs,
          textEvidenceCache,
        )
      : [];
    const roundAdvances = semanticCallSequences.flatMap(
      declaredEndTurnRoundAdvances,
    );
    if (
      item.id === "3.2" &&
      item.status === "not_applicable" &&
      /(?:button|按钮)[^\n]{0,120}(?:开始|继续|进入|接入行动|start|continue|play)/i.test(
        referencedText,
      )
    ) {
      errors.push(
        "3.2: start/continue button evidence makes this item applicable",
      );
    }
    if (
      item.id === "4.2" &&
      item.status !== "passed" &&
      /(?:没有|未能|未|无法|不能|no|not|without)[^。；;\n]{0,80}(?:武器|weapon)[^。；;\n]{0,40}(?:变化|切换|选中|改变|change|switch|select)/i.test(
        itemText,
      )
    ) {
      const playwrightCallSequences = await referencedPlaywrightCallSequences(
        artifactsRoot,
        item.evidence_refs,
        textEvidenceCache,
      );
      if (playwrightCallSequences.some(hasNumericKeyNamedStateTransition)) {
        errors.push(
          "4.2: cited Playwright evidence shows a numeric-key named HUD selection change, contradicting the claim that no weapon-state change was observed",
        );
      }
    }
    if (
      item.id === "4.2" &&
      item.status === "not_observable" &&
      /(?:明确|可观察|可见|成功|有效|clear|observable|visible|successful|worked)[^。；;\n]{0,60}(?:反馈|结果|响应|变化|切换|选中|位移|动作|feedback|result|response|change|switch|selection|movement|action)/i.test(
        itemText,
      ) &&
      /(?:另一个|第二|其他|Key[WASD]|W|A|S|D|another|second|other)[^。；;\n]{0,100}(?:未取得|未获得|未确认|未证明|不可观察|无法确认|无法证明|不能证明|缺少|not observed|unobserved|not confirmed|not proven|cannot prove|missing)/i.test(
        itemText,
      )
    ) {
      errors.push(
        "4.2: one input explicitly has a positive observable result while another remains unconfirmed; use partial rather than not_observable",
      );
    }
    if (
      item.id === "2.5" &&
      item.status === "passed" &&
      /(?:调整|缩放|视口|resize|viewport)[^。；;\n]{0,80}\b\d{3,4}\s*[×xX]\s*\d{3,4}\b/i.test(
        itemText,
      )
    ) {
      const playwrightCallSequences = await referencedPlaywrightCallSequences(
        artifactsRoot,
        item.evidence_refs,
        textEvidenceCache,
      );
      if (
        !playwrightCallSequences.some(hasVerifiedViewportInteractionSequence)
      ) {
        errors.push(
          "2.5: passed viewport adaptation requires a non-default resize, an input at the resized viewport, a subsequent observation, and restoration to 1280x720 in cited Playwright evidence",
        );
      }
    }
    if (
      item.id === "2.5" &&
      item.status !== "passed" &&
      /(?:未|没有|无法|不能|失败|缺少)[^。；;\n]{0,80}(?:恢复|还原)[^。；;\n]{0,60}(?:1280\s*[×xX]\s*720|默认视口)|(?:恢复|还原)[^。；;\n]{0,60}(?:1280\s*[×xX]\s*720|默认视口)[^。；;\n]{0,40}(?:未|没有|无法|不能|失败|缺少)/i.test(
        itemText,
      )
    ) {
      const playwrightCallSequences = await referencedPlaywrightCallSequences(
        artifactsRoot,
        item.evidence_refs,
        textEvidenceCache,
      );
      if (playwrightCallSequences.some(hasVerifiedViewportInteractionSequence)) {
        errors.push(
          "2.5: cited Playwright evidence contains the complete resized-input-observation-restore sequence, contradicting the claim that restoration to 1280x720 failed",
        );
      }
    }
    if (
      roundAdvances.length > 0 &&
      ["4.1", "4.4"].includes(item.id) &&
      deniesSpaceKeyboardFeedback(scoreConclusionText(item))
    ) {
      errors.push(
        `${item.id}: cited evidence declares Space as the end-turn control and shows the immediately observed visible round advancing after Space; this keyboard feedback cannot be denied, although other unverified controls or focus handling may still justify partial credit`,
      );
    }
    if (
      roundAdvances.some(
        (advance) =>
          advance.afterCall?.tool === "browser_wait_for" &&
          Number(advance.afterCall?.arguments?.time) >= 10,
      ) &&
      item.id === "6.2" &&
      item.status !== "passed" &&
      /(?:10\s*(?:秒|s\b)|10000\s*ms\b)/i.test(itemText) &&
      ["passed", "partial"].includes(candidate.scores["5.1"]?.status) &&
      candidate.scores["5.1"]?.score > 0
    ) {
      errors.push(
        "6.2: cited evidence shows multiple effective controls, at least ten seconds of play, and a player-triggered round advance; continuous play must receive full credit",
      );
    }
    if (
      roundAdvances.length > 0 &&
      item.id === "8.1" &&
      item.status !== "passed" &&
      hasExplicitPlayerGameplayAction(item.actions) &&
      /(?:开始|开局|start)[^。；;\n]{0,80}(?:真实进行|进行态|游戏态|in[- ]?progress|gameplay|play)/i.test(
        itemText,
      )
    ) {
      errors.push(
        "8.1: cited evidence completes start, real gameplay, and a player-triggered visible round transition; the basic state flow must receive full credit",
      );
    }
    if (
      roundAdvances.length > 0 &&
      item.id === "8.2" &&
      item.status !== "passed"
    ) {
      errors.push(
        "8.2: the declared end-turn input visibly advances the round, proving a player rule action triggered phase completion",
      );
    }
    if (
      roundAdvances.length > 0 &&
      item.id === "8.3" &&
      item.status !== "passed"
    ) {
      errors.push(
        "8.3: the visible round indicator distinguishes the player-triggered phase completion state",
      );
    }
    const tutorialControlAttempted = semanticCallSequences.some(
      (calls) => tutorialOverlayControlAttempts(calls).length > 0,
    );
    if (
      tutorialControlAttempted &&
      ["5.1", "6.1", "6.3", "7.1", "8.1"].includes(item.id) &&
      claimsSkipAsCoreGameplay(itemText)
    ) {
      errors.push(
        `${item.id}: a SKIP click that only dismisses a tutorial overlay is preparatory UI handling, not a core gameplay result`,
      );
    }
    const tenSecondWaitEndedInTutorial = semanticCallSequences.some(
      hasTenSecondWaitEndingInTutorial,
    );
    if (
      item.id === "6.2" &&
      item.status === "passed" &&
      tenSecondWaitEndedInTutorial &&
      /(?:10\s*(?:秒|s\b)|10000\s*ms\b)/i.test(itemText)
    ) {
      errors.push(
        "6.2: the cited ten-second wait ended while a blocking tutorial overlay was still present, so it cannot prove ten seconds of continuous post-overlay gameplay",
      );
    }
    const declaredBlockGainObserved = semanticCallSequences.some(
      hasDeclaredBlockGainSequence,
    );
    if (
      item.id === "7.2" &&
      item.status !== "passed" &&
      declaredBlockGainObserved
    ) {
      errors.push(
        "7.2: cited Playwright evidence shows a declared Block gain followed by the matching visible Block value after the player input",
      );
    }
    if (item.id === "5.1" && item.status === "passed") {
      const pointerClaimText = [
        ...(Array.isArray(item.actions) ? item.actions : []),
        item.observed,
        item.evidence_summary,
      ]
        .filter((value) => typeof value === "string")
        .join("\n");
      const usesStartOrContinueButton =
        /(?:开始|继续|接入行动|点燃圣灯|开始沉降|DEPLOY|BEGIN THE|start|continue)/i.test(
          pointerClaimText,
        );
      const conclusionText = scoreConclusionText(item);
      const lacksGameplayPointerFeedback =
        explicitlyLacksGameplayPointerFeedback(item);
      const hasGameplayPointerFeedback =
        !lacksGameplayPointerFeedback &&
        (/(?:游戏内|玩法|玩家|敌人|目标|射击|攻击|命中|弹药|挥砍|技能|拾取|拖拽|选择|in-game|gameplay|player|enemy|target|shot|attack|hit|ammo|drag|select)[^。；;\n]{0,80}(?:产生|触发|出现|改变|变化|减少|增加|移动|响应|反馈|命中|选中|effect|feedback|changed|moved|triggered)/i.test(
          conclusionText,
        ) ||
          /(?:产生|触发|出现|改变|变化|减少|增加|移动|响应|反馈|命中|选中|effect|feedback|changed|moved|triggered)[^。；;\n]{0,80}(?:游戏内|玩法|玩家|敌人|目标|射击|攻击|命中|弹药|挥砍|技能|拾取|拖拽|选择|in-game|gameplay|player|enemy|target|shot|attack|hit|ammo|drag|select)/i.test(
            conclusionText,
          ));
      if (usesStartOrContinueButton && !hasGameplayPointerFeedback) {
        errors.push(
          "5.1: a start/continue/deploy button transition cannot be the sole positive evidence for a passed in-game pointer interaction",
        );
      }
    }
    if (
      item.id === "9.2" &&
      /(?:调用|连点|输入|call|click|input)[^。；;\n]{0,80}(?:被终止|未返回|无完成回执|没有完成回执|未完成回执|terminated|no completion|without completion|did not return)/i.test(
        itemText,
      )
    ) {
      const sessionReferences = item.evidence_refs.filter((reference) =>
        /\/session-[^/]+\/session\.md$/.test(reference),
      );
      const sessionText = await referencedTextEvidence(
        artifactsRoot,
        sessionReferences,
        textEvidenceCache,
      );
      if (sessionReferences.length === 0) {
        errors.push(
          "9.2: claims that an input call was terminated or returned no completion receipt require cited Playwright session evidence",
        );
      } else {
        const successfulClickCounts = successfulClickCountsFromSession(sessionText);
        if (
          [...successfulClickCounts].some((count) =>
            itemText.includes(String(count)),
          )
        ) {
          errors.push(
            "9.2: cited Playwright session contains a successful click call matching the stated count, contradicting the claim that the call was terminated or returned no completion receipt",
          );
        }
      }
    }
    if (
      item.status === "passed" &&
      ["8.1", "8.2"].includes(item.id) &&
      !hasExplicitPlayerGameplayAction(item.actions)
    ) {
      errors.push(
        item.id === "8.1"
          ? "8.1: passed loop completion requires an explicit gameplay action after entering the in-progress state"
          : "8.2: passed outcome requires a player gameplay action that triggers the observed outcome",
      );
    }
    if (item.id === "9.2" && item.status === "passed") {
      const playwrightCallSequences = await referencedPlaywrightCallSequences(
        artifactsRoot,
        item.evidence_refs,
        textEvidenceCache,
      );
      const citesAttemptEvidence = item.evidence_refs.some((reference) =>
        /^evidence\/attempt-[1-9]\d*\//.test(reference),
      );
      const hasQualifyingRapidClickSequence = playwrightCallSequences.some(
        (calls) =>
          hasRapidInputSequence(
            calls,
            rubric.evaluation_protocol.rapid_input_count_min,
          ),
      );
      if (
        citesAttemptEvidence &&
        !hasQualifyingRapidClickSequence
      ) {
        errors.push(
          `9.2: passed rapid-input stability requires one uninterrupted input call with at least ${rubric.evaluation_protocol.rapid_input_count_min} actions and a subsequent observation`,
        );
      }
      const pointerScore = candidate.scores["5.1"];
      if (
        hasQualifyingRapidClickSequence &&
        (!pointerScore ||
          !["passed", "partial"].includes(pointerScore.status) ||
          !(pointerScore.score > 0) ||
          explicitlyLacksGameplayPointerFeedback(pointerScore))
      ) {
        errors.push(
          "9.2: a rapid click sequence cannot count as primary input unless 5.1 positively confirms an in-game pointer gameplay result",
        );
      }
    }
    if (
      estimatedFps !== null &&
      estimatedFps < 5 &&
      item.status === "failed" &&
      /(?:开火|射击|弹药|枪械|fire|shoot|ammo)/i.test(itemText)
    ) {
      const mouseDownIndex = referencedText.indexOf('"browser_mouse_down"');
      const waitIndex = referencedText.indexOf('"browser_wait_for"', mouseDownIndex + 1);
      const mouseUpIndex = referencedText.indexOf('"browser_mouse_up"', waitIndex + 1);
      if (
        mouseDownIndex < 0 ||
        waitIndex < 0 ||
        mouseUpIndex < 0 ||
        !(mouseDownIndex < waitIndex && waitIndex < mouseUpIndex)
      ) {
        errors.push(
          `${item.id}: low-FPS firing failure requires mouse_down, a wait across rendered frames, and mouse_up in cited evidence`,
        );
      }
    }
    const transitionValues = numericTransitionValues(itemText);
    const imageReferenceCount = item.evidence_refs.filter(
      isAttemptImageReference,
    ).length;
    if (
      transitionValues.length >= 2 &&
      imageReferenceCount < 2 &&
      !transitionValues.every((value) =>
        evidenceContainsNumber(referencedText, value),
      )
    ) {
      errors.push(
        `${item.id}: claimed numeric transition ${transitionValues.join(" -> ")} requires cited text containing every value or a before/after image pair`,
      );
    }
  }

  if (gatePassed && hasText(candidate.final_summary)) {
    const expectedScores = candidateScoreTotals(candidate, rubric);
    for (const claim of normalizedScoreClaims(candidate.final_summary)) {
      const exactMatch = Math.abs(claim.value - expectedScores.normalizedScore) <= 0.05;
      const roundedWholeMatch =
        Number.isInteger(claim.value) &&
        claim.value === Math.round(expectedScores.normalizedScore + Number.EPSILON);
      if (!exactMatch && !roundedWholeMatch) {
        errors.push(
          `final_summary score ${claim.text}/100 must match normalized total score ${expectedScores.normalizedScore}/100 (exact to one decimal or rounded whole number)`,
        );
      }
    }
    for (const claim of rawScoreFractionClaims(candidate.final_summary)) {
      if (
        Math.abs(Number(claim.rawScore) - expectedScores.rawScore) > 0.05 ||
        Math.abs(Number(claim.applicableMax) - expectedScores.applicableMax) >
          0.05
      ) {
        errors.push(
          `final_summary raw score ${claim.rawScore}/${claim.applicableMax} must match ${expectedScores.rawScore}/${expectedScores.applicableMax}`,
        );
      }
    }
  }

  const refs = new Set();
  for (const check of Object.values(gateChecks))
    check.evidence_refs.forEach((ref) => refs.add(ref));
  for (const item of Object.values(candidate.scores))
    item.evidence_refs.forEach((ref) => refs.add(ref));
  for (const reference of refs) {
    await validateEvidencePath(artifactsRoot, reference, errors);
  }
  return errors;
}

export async function validateModelCandidateSchema(candidate) {
  const schema = await readJson(modelSchemaPath);
  const ajv = new Ajv2020({ allErrors: true, strict: true });
  const validate = ajv.compile(schema);
  if (validate(candidate)) return [];
  return validate.errors.map(
    (error) => `${error.instancePath || "/"} ${error.message}`,
  );
}
