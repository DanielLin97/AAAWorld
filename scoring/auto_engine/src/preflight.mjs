import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { chromium } from "playwright";
import { PNG } from "pngjs";
import { ensureDir } from "./fs-utils.mjs";

const MAX_OBSERVATIONS = 500;
const MAX_OBSERVATION_TEXT = 4000;
const MAX_CANVAS_INSPECTIONS = 100;
const DEFAULT_SCREENSHOT_TIMEOUT_MS = 60_000;
const DEFAULT_CDP_SCREENSHOT_TIMEOUT_MS = 30_000;
const DEFAULT_SCREENSHOT_ATTEMPTS = 2;
const DEFAULT_SCREENSHOT_RETRY_DELAY_MS = 500;

function createObservationRecorder() {
  return {
    values: [],
    seen: 0,
    dropped: 0,
    text_truncated_count: 0,
    text_truncated_chars: 0,
  };
}

function clipObservationText(value, recorder) {
  if (typeof value !== "string" || value.length <= MAX_OBSERVATION_TEXT)
    return value;
  recorder.text_truncated_count += 1;
  recorder.text_truncated_chars += value.length - MAX_OBSERVATION_TEXT;
  return value.slice(0, MAX_OBSERVATION_TEXT);
}

function recordObservation(recorder, value) {
  recorder.seen += 1;
  if (recorder.values.length < MAX_OBSERVATIONS) recorder.values.push(value);
  else recorder.dropped += 1;
}

function observationLimits(recorder) {
  return {
    max_items: MAX_OBSERVATIONS,
    max_text_chars: MAX_OBSERVATION_TEXT,
    seen: recorder.seen,
    recorded: recorder.values.length,
    dropped: recorder.dropped,
    text_truncated_count: recorder.text_truncated_count,
    text_truncated_chars: recorder.text_truncated_chars,
  };
}

export function emptyObservationLimits() {
  const recorder = createObservationRecorder();
  return {
    console_messages: observationLimits(recorder),
    page_errors: observationLimits(recorder),
    failed_requests: observationLimits(recorder),
    responses: observationLimits(recorder),
  };
}

function observationPayload(recorders) {
  return {
    console_messages: recorders.console_messages.values,
    page_errors: recorders.page_errors.values,
    failed_requests: recorders.failed_requests.values,
    responses: recorders.responses.values,
    observation_limits: Object.fromEntries(
      Object.entries(recorders).map(([kind, recorder]) => [
        kind,
        observationLimits(recorder),
      ]),
    ),
  };
}

function analyzePng(buffer) {
  const image = PNG.sync.read(buffer);
  const pixelCount = image.width * image.height;
  const step = Math.max(1, Math.floor(pixelCount / 120000));
  let samples = 0;
  let sum = 0;
  let sumSquares = 0;
  let transparent = 0;
  const colors = new Set();
  for (let pixel = 0; pixel < pixelCount; pixel += step) {
    const offset = pixel * 4;
    const red = image.data[offset];
    const green = image.data[offset + 1];
    const blue = image.data[offset + 2];
    const alpha = image.data[offset + 3];
    const luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue;
    sum += luminance;
    sumSquares += luminance * luminance;
    if (alpha < 8) transparent += 1;
    colors.add(`${red >> 3}:${green >> 3}:${blue >> 3}:${alpha >> 5}`);
    samples += 1;
  }
  const mean = sum / Math.max(samples, 1);
  const variance = Math.max(0, sumSquares / Math.max(samples, 1) - mean * mean);
  return {
    width: image.width,
    height: image.height,
    sampled_pixels: samples,
    mean_luminance: Number(mean.toFixed(3)),
    luminance_stddev: Number(Math.sqrt(variance).toFixed(3)),
    quantized_color_count: colors.size,
    transparent_ratio: Number((transparent / Math.max(samples, 1)).toFixed(5)),
  };
}

function diffPng(firstBuffer, secondBuffer) {
  const first = PNG.sync.read(firstBuffer);
  const second = PNG.sync.read(secondBuffer);
  if (first.width !== second.width || first.height !== second.height)
    return null;
  const pixels = first.width * first.height;
  const step = Math.max(1, Math.floor(pixels / 120000));
  let sampled = 0;
  let changed = 0;
  let totalDelta = 0;
  for (let pixel = 0; pixel < pixels; pixel += step) {
    const offset = pixel * 4;
    const delta =
      Math.abs(first.data[offset] - second.data[offset]) +
      Math.abs(first.data[offset + 1] - second.data[offset + 1]) +
      Math.abs(first.data[offset + 2] - second.data[offset + 2]);
    if (delta >= 18) changed += 1;
    totalDelta += delta;
    sampled += 1;
  }
  return {
    sampled_pixels: sampled,
    changed_ratio: Number((changed / Math.max(sampled, 1)).toFixed(5)),
    mean_rgb_delta: Number((totalDelta / Math.max(sampled, 1)).toFixed(3)),
  };
}

function gateCheck(id, name, status, evidenceSummary, evidenceRefs = []) {
  return {
    id,
    name,
    status,
    evidence_summary: evidenceSummary,
    evidence_refs: evidenceRefs,
  };
}

function infrastructureResult(reason, browserVersion = "not-started") {
  return {
    infrastructure_error: reason,
    hard_gate_failed: false,
    first_failed_check_id: null,
    failure_reason: null,
    checks: [],
    browser_version: browserVersion,
    metrics: {},
    console_messages: [],
    page_errors: [],
    failed_requests: [],
    responses: [],
    observation_limits: emptyObservationLimits(),
  };
}

function withHostTimeout(promise, timeoutMs, label) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new Error(`${label} timed out after ${timeoutMs}ms`)),
      timeoutMs,
    );
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        clearTimeout(timer);
        reject(error);
      },
    );
  });
}

function isScreenshotTimeout(error) {
  return error?.name === "TimeoutError";
}

function isTimeoutError(error) {
  return (
    error?.name === "TimeoutError" ||
    /(?:\bTimeout\b|timed out)/i.test(error?.message || "")
  );
}

export function isBrowserTargetClosed(error) {
  return /(?:Target page, context or browser has been closed|Target closed|Browser has been closed|Page closed)/i.test(
    error?.message || "",
  );
}

function screenshotFormat(screenshotOptions) {
  if (screenshotOptions.type === "jpeg") return "jpeg";
  if (screenshotOptions.type === "png") return "png";
  return /\.jpe?g$/i.test(screenshotOptions.path || "") ? "jpeg" : "png";
}

async function capturePageScreenshotWithCdp(
  context,
  page,
  screenshotOptions,
  timeoutMs,
) {
  if (typeof screenshotOptions.path !== "string" || !screenshotOptions.path) {
    throw new Error("CDP screenshot fallback requires a non-empty output path");
  }

  const session = await context.newCDPSession(page);
  try {
    const format = screenshotFormat(screenshotOptions);
    const parameters = {
      format,
      fromSurface: true,
      captureBeyondViewport:
        screenshotOptions.fullPage === true || Boolean(screenshotOptions.clip),
    };
    if (
      format === "jpeg" &&
      Number.isSafeInteger(screenshotOptions.quality) &&
      screenshotOptions.quality >= 0 &&
      screenshotOptions.quality <= 100
    ) {
      parameters.quality = screenshotOptions.quality;
    }
    if (screenshotOptions.clip) {
      parameters.clip = {
        ...screenshotOptions.clip,
        scale: 1,
      };
    }

    const result = await withHostTimeout(
      session.send("Page.captureScreenshot", parameters),
      timeoutMs,
      "CDP Page.captureScreenshot",
    );
    if (typeof result?.data !== "string" || result.data.length === 0) {
      throw new Error("CDP Page.captureScreenshot returned no image data");
    }
    await writeFile(screenshotOptions.path, Buffer.from(result.data, "base64"));
  } finally {
    await withHostTimeout(
      Promise.resolve().then(() => session.detach()),
      Math.min(timeoutMs, 1_000),
      "CDP session detach",
    ).catch(() => {});
  }
}

async function capturePageScreenshot(
  page,
  screenshotOptions,
  {
    timeoutMs = DEFAULT_SCREENSHOT_TIMEOUT_MS,
    cdpTimeoutMs = DEFAULT_CDP_SCREENSHOT_TIMEOUT_MS,
    attempts = DEFAULT_SCREENSHOT_ATTEMPTS,
    retryDelayMs = DEFAULT_SCREENSHOT_RETRY_DELAY_MS,
  } = {},
) {
  const boundedTimeoutMs =
    Number.isSafeInteger(timeoutMs) && timeoutMs > 0
      ? timeoutMs
      : DEFAULT_SCREENSHOT_TIMEOUT_MS;
  const boundedCdpTimeoutMs =
    Number.isSafeInteger(cdpTimeoutMs) && cdpTimeoutMs > 0
      ? Math.max(boundedTimeoutMs, cdpTimeoutMs)
      : Math.max(boundedTimeoutMs, DEFAULT_CDP_SCREENSHOT_TIMEOUT_MS);
  const boundedAttempts =
    Number.isSafeInteger(attempts) && attempts > 0
      ? attempts
      : DEFAULT_SCREENSHOT_ATTEMPTS;
  let lastError;

  for (let attempt = 1; attempt <= boundedAttempts; attempt += 1) {
    try {
      await page.screenshot({
        ...screenshotOptions,
        animations: "disabled",
        caret: "hide",
        timeout: boundedTimeoutMs,
      });
      return;
    } catch (error) {
      if (!isScreenshotTimeout(error)) throw error;
      lastError = error;
      if (attempt < boundedAttempts && retryDelayMs > 0) {
        await delay(retryDelayMs * attempt);
      }
    }
  }

  const context = typeof page.context === "function" ? page.context() : null;
  const browser =
    context && typeof context.browser === "function"
      ? context.browser()
      : null;
  if (
    browser?.isConnected() &&
    typeof context.newCDPSession === "function"
  ) {
    await capturePageScreenshotWithCdp(
      context,
      page,
      screenshotOptions,
      boundedCdpTimeoutMs,
    );
    return;
  }

  throw lastError;
}

async function persistPreflight(evidenceDir, result) {
  await writeFile(
    path.join(evidenceDir, "preflight.json"),
    `${JSON.stringify(result, null, 2)}\n`,
  );
  return result;
}

export function requestUrlAllowed(requestUrl, allowedOrigin) {
  let parsed;
  try {
    parsed = new URL(requestUrl);
  } catch {
    return false;
  }
  if (parsed.protocol === "data:") return true;
  if (parsed.protocol === "blob:") return parsed.origin === allowedOrigin;
  return (
    (parsed.protocol === "http:" || parsed.protocol === "https:") &&
    parsed.origin === allowedOrigin
  );
}

function isRequiredEvaluatorAsset(requestUrl, allowedOrigin) {
  try {
    const parsed = new URL(requestUrl);
    return (
      parsed.origin === allowedOrigin &&
      [
        "/__evaluator__/three.module.js",
        "/__evaluator__/three.core.js",
      ].includes(parsed.pathname)
    );
  } catch {
    return false;
  }
}

export async function runPreflight({
  url,
  evidenceDir,
  timeoutMs = 15000,
  screenshotTimeoutMs = DEFAULT_SCREENSHOT_TIMEOUT_MS,
}) {
  await ensureDir(evidenceDir);
  const observations = {
    console_messages: createObservationRecorder(),
    page_errors: createObservationRecorder(),
    failed_requests: createObservationRecorder(),
    responses: createObservationRecorder(),
  };
  const startedAt = Date.now();
  let browser;

  try {
    browser = await chromium.launch({ headless: true, executablePath: process.env.AAAWORLD_CHROMIUM });
  } catch (bundledError) {
    try {
      browser = await chromium.launch({ channel: "chrome", headless: true });
    } catch (channelError) {
      return persistPreflight(
        evidenceDir,
        infrastructureResult(
          `Chromium launch failed: ${bundledError.message}; Chrome channel launch failed: ${channelError.message}`,
        ),
      );
    }
  }

  const browserVersion = browser.version();
  let allowedOrigin;
  try {
    const parsedEntryUrl = new URL(url);
    if (!["http:", "https:"].includes(parsedEntryUrl.protocol))
      throw new Error("entry URL must use HTTP or HTTPS");
    allowedOrigin = parsedEntryUrl.origin;
  } catch (error) {
    await browser.close().catch(() => {});
    return persistPreflight(
      evidenceDir,
      infrastructureResult(
        `Invalid evaluator entry URL: ${error.message}`,
        browserVersion,
      ),
    );
  }

  let context;
  try {
    context = await browser.newContext({
      viewport: { width: 1280, height: 720 },
      deviceScaleFactor: 1,
      locale: "zh-CN",
      timezoneId: "Asia/Shanghai",
      serviceWorkers: "block",
    });
    context.setDefaultTimeout(timeoutMs);
    context.setDefaultNavigationTimeout(timeoutMs);
    await context.route("**/*", async (route) => {
      if (requestUrlAllowed(route.request().url(), allowedOrigin))
        await route.continue();
      else await route.abort("blockedbyclient");
    });
  } catch (error) {
    await context?.close().catch(() => {});
    await browser.close().catch(() => {});
    return persistPreflight(
      evidenceDir,
      infrastructureResult(
        `Chromium context setup failed: ${error.message}`,
        browserVersion,
      ),
    );
  }

  try {
    const page = await context.newPage();
    let requiredAssetFailure = null;
    page.on("console", (message) =>
      recordObservation(observations.console_messages, {
        type: message.type(),
        text: clipObservationText(
          message.text(),
          observations.console_messages,
        ),
      }),
    );
    page.on("pageerror", (error) =>
      recordObservation(observations.page_errors, {
        message: clipObservationText(error.message, observations.page_errors),
        stack:
          clipObservationText(error.stack || "", observations.page_errors) ||
          null,
      }),
    );
    page.on("requestfailed", (request) => {
      if (isRequiredEvaluatorAsset(request.url(), allowedOrigin)) {
        requiredAssetFailure ||= {
          url: request.url(),
          failure: request.failure()?.errorText || "unknown",
        };
      }
      recordObservation(observations.failed_requests, {
        url: clipObservationText(request.url(), observations.failed_requests),
        method: request.method(),
        failure: clipObservationText(
          request.failure()?.errorText || "unknown",
          observations.failed_requests,
        ),
      });
    });
    page.on("response", (response) => {
      if (
        response.status() >= 400 &&
        isRequiredEvaluatorAsset(response.url(), allowedOrigin)
      ) {
        requiredAssetFailure ||= {
          url: response.url(),
          status: response.status(),
        };
      }
      recordObservation(observations.responses, {
        url: clipObservationText(response.url(), observations.responses),
        status: response.status(),
        resource_type: response.request().resourceType(),
      });
    });

    const checks = [];
    let navigationResponse = null;
    let navigationMs = null;
    try {
      navigationResponse = await page.goto(url, {
        waitUntil: "domcontentloaded",
        timeout: timeoutMs,
      });
      navigationMs = Date.now() - startedAt;
      if (!navigationResponse || navigationResponse.status() >= 400) {
        checks.push(
          gateCheck(
            "G1",
            "page_reachable",
            "failed",
            `主文档响应状态为 ${navigationResponse?.status() ?? "none"}。`,
            ["evidence/preflight.json"],
          ),
        );
      } else {
        checks.push(
          gateCheck(
            "G1",
            "page_reachable",
            "passed",
            `主文档在 ${navigationMs}ms 内返回 HTTP ${navigationResponse.status()}。`,
            ["evidence/preflight.json"],
          ),
        );
      }
    } catch (error) {
      navigationMs = Date.now() - startedAt;
      if (
        !browser.isConnected() ||
        page.isClosed() ||
        isBrowserTargetClosed(error)
      ) {
        return persistPreflight(
          evidenceDir,
          infrastructureResult(
            `Chromium target closed during navigation: ${error.message}`,
            browserVersion,
          ),
        );
      }
      checks.push(
        gateCheck(
          "G1",
          "page_reachable",
          "failed",
          `页面导航失败：${error.message}`,
          ["evidence/preflight.json"],
        ),
      );
    }

    if (checks[0].status === "failed") {
      const result = {
        infrastructure_error: null,
        hard_gate_failed: true,
        first_failed_check_id: "G1",
        failure_reason: checks[0].evidence_summary,
        checks,
        browser_version: browserVersion,
        metrics: { navigation_ms: navigationMs },
        ...observationPayload(observations),
      };
      await writeFile(
        path.join(evidenceDir, "preflight.json"),
        `${JSON.stringify(result, null, 2)}\n`,
      );
      return result;
    }

    await page.waitForTimeout(1500);
    if (requiredAssetFailure) {
      const result = {
        ...infrastructureResult(
          `Evaluator-provided Three.js asset failed to load: ${requiredAssetFailure.url}`,
          browserVersion,
        ),
        checks,
        metrics: { navigation_ms: navigationMs },
        ...observationPayload(observations),
      };
      return persistPreflight(evidenceDir, result);
    }
    const initialPagePath = path.join(
      evidenceDir,
      "preflight-page-initial.png",
    );
    const canvasInspectionBudgetMs =
      Number.isSafeInteger(timeoutMs) && timeoutMs > 0 ? timeoutMs : 15_000;
    const canvasInspectionDeadline = Date.now() + canvasInspectionBudgetMs;
    const runCanvasInspection = async (operation, label) => {
      const remainingMs = canvasInspectionDeadline - Date.now();
      if (remainingMs <= 0) {
        const error = new Error(
          `${label} timed out after the shared Canvas inspection budget`,
        );
        error.name = "TimeoutError";
        throw error;
      }
      return withHostTimeout(operation(remainingMs), remainingMs, label);
    };
    let canvasCount = 0;
    let canvasDiscoveryCompleted = false;
    let canvasInspectionErrorCount = 0;
    let canvasInspectionBudgetExhausted = false;
    let inspectedCanvasCount = 0;
    const canvases = [];
    try {
      const canvasProbe = await runCanvasInspection(
        () => page.evaluate((maximumInspections) => {
          const elements = Array.from(document.querySelectorAll("canvas"));
          return {
            canvas_count: elements.length,
            canvases: elements
              .slice(0, maximumInspections)
              .map((canvas, index) => {
                const rect = canvas.getBoundingClientRect();
                const style = getComputedStyle(canvas);
                return {
                  index,
                  box: {
                    x: rect.x,
                    y: rect.y,
                    width: rect.width,
                    height: rect.height,
                  },
                  buffer: {
                    width: canvas.width,
                    height: canvas.height,
                  },
                  visible:
                    rect.width > 0 &&
                    rect.height > 0 &&
                    style.display !== "none" &&
                    style.visibility !== "hidden" &&
                    style.visibility !== "collapse" &&
                    style.contentVisibility !== "hidden",
                };
              }),
          };
        }, MAX_CANVAS_INSPECTIONS),
        "Canvas DOM inspection",
      );
      if (
        !Number.isSafeInteger(canvasProbe?.canvas_count) ||
        canvasProbe.canvas_count < 0 ||
        !Array.isArray(canvasProbe.canvases)
      ) {
        throw new Error("Canvas DOM inspection returned invalid metadata");
      }
      canvasCount = canvasProbe.canvas_count;
      inspectedCanvasCount = Math.min(
        canvasCount,
        MAX_CANVAS_INSPECTIONS,
      );
      for (const canvas of canvasProbe.canvases) {
        const box = canvas?.box;
        const buffer = canvas?.buffer;
        if (
          !canvas?.visible ||
          !box ||
          !buffer ||
          ![
            box.x,
            box.y,
            box.width,
            box.height,
            buffer.width,
            buffer.height,
          ].every(Number.isFinite) ||
          box.width < 1 ||
          box.height < 1
        ) {
          continue;
        }
        canvases.push({
          index: canvas.index,
          box,
          buffer,
          area: box.width * box.height,
        });
      }
      canvasDiscoveryCompleted = true;
    } catch (error) {
      if (
        !browser.isConnected() ||
        page.isClosed() ||
        isBrowserTargetClosed(error)
      ) {
        throw error;
      }
      canvasInspectionErrorCount += 1;
      canvasInspectionBudgetExhausted = isTimeoutError(error);
    }
    canvases.sort((left, right) => right.area - left.area);

    if (canvases.length === 0) {
      const pageErrorCount = observations.page_errors.values.length;
      const runtimeFailed =
        pageErrorCount > 0 || canvasInspectionErrorCount > 0;
      if (canvasInspectionErrorCount === 0) {
        await capturePageScreenshot(
          page,
          { path: initialPagePath, fullPage: false },
          { timeoutMs: screenshotTimeoutMs },
        );
      }
      const runtimeFailureDetails = [];
      if (pageErrorCount > 0) {
        runtimeFailureDetails.push(`记录到 ${pageErrorCount} 个页面异常`);
      }
      if (canvasInspectionErrorCount > 0) {
        runtimeFailureDetails.push(
          `有 ${canvasInspectionErrorCount} 次 Canvas 运行时检查未完成`,
        );
      }
      checks.push(
        gateCheck(
          "G2",
          "runtime_initialized",
          runtimeFailed ? "failed" : "passed",
          runtimeFailed
            ? `初始化期间${runtimeFailureDetails.join("，")}，未形成可验证的可见 Canvas。`
            : "文档完成加载。",
          ["evidence/preflight.json"],
        ),
      );
      if (!runtimeFailed) {
        checks.push(
          gateCheck(
            "G3",
            "render_surface_present",
            "failed",
            "页面中没有可见且尺寸有效的 Canvas。",
            ["evidence/preflight-page-initial.png", "evidence/preflight.json"],
          ),
        );
      }
      const failedCheck = checks.find((check) => check.status === "failed");
      const result = {
        infrastructure_error: null,
        hard_gate_failed: true,
        first_failed_check_id: failedCheck.id,
        failure_reason: failedCheck.evidence_summary,
        checks,
        browser_version: browserVersion,
        metrics: {
          navigation_ms: navigationMs,
          canvas_count: canvasCount,
          inspected_canvas_count: inspectedCanvasCount,
          skipped_canvas_count: Math.max(
            0,
            canvasCount - inspectedCanvasCount,
          ),
          visible_canvas_count: 0,
          canvas_discovery_completed: canvasDiscoveryCompleted,
          canvas_inspection_error_count: canvasInspectionErrorCount,
          canvas_inspection_budget_ms: canvasInspectionBudgetMs,
          canvas_inspection_budget_exhausted: canvasInspectionBudgetExhausted,
        },
        ...observationPayload(observations),
      };
      await writeFile(
        path.join(evidenceDir, "preflight.json"),
        `${JSON.stringify(result, null, 2)}\n`,
      );
      return result;
    }

    const mainCanvas = canvases[0];
    const sizeValid =
      mainCanvas.box.width >= 160 &&
      mainCanvas.box.height >= 90 &&
      mainCanvas.buffer.width > 0 &&
      mainCanvas.buffer.height > 0;
    let fps = 0;
    let frameSamplingError = null;
    try {
      fps = await withHostTimeout(
        page.evaluate(async () => {
          const samples = [];
          await new Promise((resolve) => {
            const start = performance.now();
            let previous = start;
            function frame(now) {
              samples.push(now - previous);
              previous = now;
              if (now - start >= 1200) resolve();
              else requestAnimationFrame(frame);
            }
            requestAnimationFrame(frame);
          });
          const elapsed = samples.reduce((sum, value) => sum + value, 0);
          return elapsed > 0 ? (samples.length * 1000) / elapsed : 0;
        }),
        Math.max(4000, timeoutMs),
        "Frame-loop sampling",
      );
    } catch (error) {
      if (
        !browser.isConnected() ||
        page.isClosed() ||
        isBrowserTargetClosed(error)
      ) {
        throw error;
      }
      frameSamplingError = error.message;
    }

    const initialCanvasPath = path.join(
      evidenceDir,
      "preflight-canvas-initial.png",
    );
    const laterCanvasPath = path.join(
      evidenceDir,
      "preflight-canvas-later.png",
    );
    await capturePageScreenshot(
      page,
      { path: initialCanvasPath, clip: mainCanvas.box },
      { timeoutMs: screenshotTimeoutMs },
    );
    await page.waitForTimeout(1200);
    await capturePageScreenshot(
      page,
      { path: laterCanvasPath, clip: mainCanvas.box },
      { timeoutMs: screenshotTimeoutMs },
    );
    await capturePageScreenshot(
      page,
      { path: initialPagePath, fullPage: false },
      { timeoutMs: screenshotTimeoutMs },
    );
    const initialBuffer = await readFile(initialCanvasPath);
    const laterBuffer = await readFile(laterCanvasPath);
    const initialPixels = analyzePng(initialBuffer);
    const laterPixels = analyzePng(laterBuffer);
    const frameDifference = diffPng(initialBuffer, laterBuffer);
    const effectiveFrame =
      Math.max(
        initialPixels.quantized_color_count,
        laterPixels.quantized_color_count,
      ) >= 4 &&
      Math.max(initialPixels.luminance_stddev, laterPixels.luminance_stddev) >=
        1.5 &&
      Math.max(
        1 - initialPixels.transparent_ratio,
        1 - laterPixels.transparent_ratio,
      ) >= 0.02;

    checks.push(
      gateCheck(
        "G2",
        "runtime_initialized",
        frameSamplingError ? "failed" : "passed",
        frameSamplingError
          ? `游戏帧循环在宿主超时内未响应：${frameSamplingError}`
          : `DOM 与游戏渲染面已初始化；记录到 ${observations.page_errors.values.length} 个页面异常。`,
        ["evidence/preflight.json"],
      ),
    );
    checks.push(
      gateCheck(
        "G3",
        "render_surface_present",
        sizeValid ? "passed" : "failed",
        `主 Canvas CSS 尺寸 ${Math.round(mainCanvas.box.width)}x${Math.round(mainCanvas.box.height)}，缓冲区 ${mainCanvas.buffer.width}x${mainCanvas.buffer.height}。`,
        ["evidence/preflight-canvas-initial.png", "evidence/preflight.json"],
      ),
    );
    if (sizeValid) {
      checks.push(
        gateCheck(
          "G4",
          "effective_render",
          effectiveFrame ? "passed" : "failed",
          effectiveFrame
            ? `Canvas 包含有效像素差异：量化颜色数 ${Math.max(initialPixels.quantized_color_count, laterPixels.quantized_color_count)}，亮度标准差 ${Math.max(initialPixels.luminance_stddev, laterPixels.luminance_stddev)}，不透明像素比例 ${Math.max(1 - initialPixels.transparent_ratio, 1 - laterPixels.transparent_ratio).toFixed(5)}。`
            : `Canvas 连续采样仍接近纯色或透明：量化颜色数 ${Math.max(initialPixels.quantized_color_count, laterPixels.quantized_color_count)}，亮度标准差 ${Math.max(initialPixels.luminance_stddev, laterPixels.luminance_stddev)}，不透明像素比例 ${Math.max(1 - initialPixels.transparent_ratio, 1 - laterPixels.transparent_ratio).toFixed(5)}。`,
          [
            "evidence/preflight-canvas-initial.png",
            "evidence/preflight-canvas-later.png",
            "evidence/preflight.json",
          ],
        ),
      );
    }

    const failedCheck = checks.find((check) => check.status === "failed");
    const result = {
      infrastructure_error: null,
      hard_gate_failed: Boolean(failedCheck),
      browser_version: browserVersion,
      first_failed_check_id: failedCheck?.id || null,
      failure_reason: failedCheck?.evidence_summary || null,
      checks,
      pending_adaptive_checks: failedCheck ? [] : ["G5", "G6"],
      metrics: {
        navigation_ms: navigationMs,
        canvas_count: canvasCount,
        inspected_canvas_count: inspectedCanvasCount,
        skipped_canvas_count: Math.max(0, canvasCount - inspectedCanvasCount),
        visible_canvas_count: canvases.length,
        canvas_discovery_completed: canvasDiscoveryCompleted,
        canvas_inspection_error_count: canvasInspectionErrorCount,
        canvas_inspection_budget_ms: canvasInspectionBudgetMs,
        canvas_inspection_budget_exhausted: canvasInspectionBudgetExhausted,
        main_canvas: mainCanvas,
        initial_pixels: initialPixels,
        later_pixels: laterPixels,
        frame_difference: frameDifference,
        estimated_fps: Number(fps.toFixed(2)),
      },
      ...observationPayload(observations),
    };
    await writeFile(
      path.join(evidenceDir, "preflight.json"),
      `${JSON.stringify(result, null, 2)}\n`,
    );
    return result;
  } finally {
    await context.close().catch(() => {});
    await browser.close().catch(() => {});
  }
}
