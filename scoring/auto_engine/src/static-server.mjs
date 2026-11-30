import { createReadStream } from "node:fs";
import { realpath, stat } from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { isPathInside } from "./fs-utils.mjs";
import { threeModulePath } from "./paths.mjs";

export const MAX_REQUEST_LOG_ENTRIES = 256;
const MAX_REQUEST_PATH_CHARS = 2048;
const knownMethods = new Set([
  "GET",
  "HEAD",
  "POST",
  "PUT",
  "PATCH",
  "DELETE",
  "OPTIONS",
  "CONNECT",
  "TRACE",
]);

const mimeTypes = new Map([
  [".css", "text/css; charset=utf-8"],
  [".gif", "image/gif"],
  [".glb", "model/gltf-binary"],
  [".gltf", "model/gltf+json"],
  [".html", "text/html; charset=utf-8"],
  [".jpeg", "image/jpeg"],
  [".jpg", "image/jpeg"],
  [".js", "text/javascript; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".mjs", "text/javascript; charset=utf-8"],
  [".mp3", "audio/mpeg"],
  [".ogg", "audio/ogg"],
  [".png", "image/png"],
  [".svg", "image/svg+xml"],
  [".wasm", "application/wasm"],
  [".webm", "video/webm"],
  [".webp", "image/webp"]
]);

function sendText(response, statusCode, text) {
  response.writeHead(statusCode, {
    "content-type": "text/plain; charset=utf-8",
    "cache-control": "no-store"
  });
  response.end(text);
}

function createRequestLog(maxEntries = MAX_REQUEST_LOG_ENTRIES) {
  const entries = [];
  let nextIndex = 0;
  const metadata = {
    max_entries: maxEntries,
    total_requests: 0,
    retained_requests: 0,
    overwritten_requests: 0,
    path_truncated_count: 0,
    method_counts: {},
    status_counts: {},
  };

  const snapshot = () => {
    const ordered =
      entries.length < maxEntries
        ? entries
        : [...entries.slice(nextIndex), ...entries.slice(0, nextIndex)];
    return ordered.map((entry) => ({ ...entry }));
  };

  return {
    record({ method, pathname, status, durationMs }) {
      const methodBucket = knownMethods.has(method) ? method : "OTHER";
      const clippedPath = pathname.slice(0, MAX_REQUEST_PATH_CHARS);
      if (clippedPath.length < pathname.length)
        metadata.path_truncated_count += 1;
      const entry = {
        method,
        path: clippedPath,
        status,
        duration_ms: durationMs,
      };
      metadata.total_requests += 1;
      metadata.method_counts[methodBucket] =
        (metadata.method_counts[methodBucket] || 0) + 1;
      metadata.status_counts[status] =
        (metadata.status_counts[status] || 0) + 1;
      if (entries.length < maxEntries) entries.push(entry);
      else {
        entries[nextIndex] = entry;
        nextIndex = (nextIndex + 1) % maxEntries;
        metadata.overwritten_requests += 1;
      }
      metadata.retained_requests = entries.length;
    },
    snapshot,
    metadata() {
      return {
        ...metadata,
        method_counts: { ...metadata.method_counts },
        status_counts: { ...metadata.status_counts },
      };
    },
  };
}

async function resolveServedFile(staticRoot, pathname, entryName) {
  if (pathname.startsWith("/__evaluator__/")) {
    let evaluatorName;
    try {
      evaluatorName = decodeURIComponent(pathname.slice("/__evaluator__/".length));
    } catch {
      return null;
    }
    if (!/^[A-Za-z0-9._-]+\.js$/.test(evaluatorName)) return null;
    const threeBuildRoot = path.dirname(threeModulePath);
    const evaluatorCandidate = path.resolve(threeBuildRoot, evaluatorName);
    if (!isPathInside(threeBuildRoot, evaluatorCandidate)) return null;
    try {
      const resolved = await realpath(evaluatorCandidate);
      const fileStats = await stat(resolved);
      return fileStats.isFile() && isPathInside(threeBuildRoot, resolved) ? resolved : null;
    } catch {
      return null;
    }
  }
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    return null;
  }
  const relative = decoded === "/" ? entryName : decoded.replace(/^\/+/, "");
  const candidate = path.resolve(staticRoot, relative);
  if (!isPathInside(staticRoot, candidate)) return null;
  try {
    let resolved = await realpath(candidate);
    let fileStats = await stat(resolved);
    if (fileStats.isDirectory()) {
      resolved = await realpath(path.join(resolved, "index.html"));
      fileStats = await stat(resolved);
    }
    if (!fileStats.isFile() || !isPathInside(staticRoot, resolved)) return null;
    return resolved;
  } catch {
    return null;
  }
}

export async function startStaticServer(game) {
  if (!game.static_root || !game.entry_name) throw new Error("Game does not have a static entry point");
  const requestLog = createRequestLog();
  const server = http.createServer(async (request, response) => {
    const startedAt = Date.now();
    const method = request.method || "UNKNOWN";
    let requestUrl;
    try {
      requestUrl = new URL(request.url || "/", "http://127.0.0.1");
    } catch {
      requestLog.record({
        method,
        pathname: "/[invalid-request-target]",
        status: 400,
        durationMs: Date.now() - startedAt,
      });
      sendText(response, 400, "Invalid request target");
      return;
    }
    if (!["GET", "HEAD"].includes(request.method)) {
      requestLog.record({
        method,
        pathname: requestUrl.pathname,
        status: 405,
        durationMs: Date.now() - startedAt,
      });
      response.writeHead(405, {
        allow: "GET, HEAD",
        "content-type": "text/plain; charset=utf-8",
        "cache-control": "no-store",
      });
      response.end("Method not allowed");
      return;
    }
    const filePath = await resolveServedFile(game.static_root, requestUrl.pathname, game.entry_name);
    if (!filePath) {
      requestLog.record({
        method,
        pathname: requestUrl.pathname,
        status: 404,
        durationMs: Date.now() - startedAt,
      });
      sendText(response, 404, "Not found");
      return;
    }

    try {
      const fileStats = await stat(filePath);
      const headers = {
        "content-type": mimeTypes.get(path.extname(filePath).toLowerCase()) || "application/octet-stream",
        "content-length": fileStats.size,
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
        "content-security-policy": "default-src 'self' data: blob:; connect-src 'self'; font-src 'self' data:; img-src 'self' data: blob:; media-src 'self' data: blob:; object-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; worker-src 'self' blob:"
      };
      response.writeHead(200, headers);
      if (request.method === "HEAD") response.end();
      else createReadStream(filePath).pipe(response);
      requestLog.record({
        method,
        pathname: requestUrl.pathname,
        status: 200,
        durationMs: Date.now() - startedAt,
      });
    } catch (error) {
      requestLog.record({
        method,
        pathname: requestUrl.pathname,
        status: 500,
        durationMs: Date.now() - startedAt,
      });
      sendText(response, 500, `Read failure: ${error.message}`);
    }
  });

  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  const url = `http://127.0.0.1:${address.port}/`;
  return {
    url,
    get requests() {
      return requestLog.snapshot();
    },
    get requestLog() {
      return requestLog.metadata();
    },
    close: () => new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()))
  };
}
