import fs from "node:fs/promises";
import path from "node:path";

function clean(value) {
  return typeof value === "string" ? value.trim() : "";
}

function endpointRoot(rawUrl) {
  const base = clean(rawUrl).replace(/\/+$/, "");
  return base.endsWith("/v1") ? base : `${base}/v1`;
}

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    let timer;
    const finish = () => {
      if (timer) {
        clearTimeout(timer);
      }
      if (signal) {
        signal.removeEventListener("abort", abort);
      }
      resolve();
    };
    timer = setTimeout(finish, ms);
    if (!signal) {
      return;
    }
    const abort = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", abort);
      reject(signal.reason ?? new Error("ZEROINBOX service request aborted."));
    };
    if (signal.aborted) {
      abort();
      return;
    }
    signal.addEventListener("abort", abort, { once: true });
  });
}

async function jsonResponse(response) {
  const text = await response.text();
  let payload;
  try {
    payload = text ? JSON.parse(text) : {};
  } catch {
    throw new Error(`ZEROINBOX service returned invalid JSON (HTTP ${response.status}).`);
  }
  if (!response.ok) {
    throw new Error(payload?.error ?? `ZEROINBOX service returned HTTP ${response.status}.`);
  }
  return payload;
}

export async function runZeroinboxService({
  serviceUrl,
  serviceKey,
  raw,
  reportDir,
  signal,
  timeoutMs = 900_000,
}) {
  const root = endpointRoot(serviceUrl);
  if (!root || root === "/v1") {
    throw new Error("ZEROINBOX service URL is missing.");
  }
  const headers = { "Content-Type": "application/json", Accept: "application/json" };
  const key = clean(serviceKey);
  if (key) {
    headers.Authorization = `Bearer ${key}`;
  }
  const controller = new AbortController();
  const abortParent = () => controller.abort(signal.reason ?? new Error("Aborted."));
  if (signal) {
    if (signal.aborted) {
      abortParent();
    } else {
      signal.addEventListener("abort", abortParent, { once: true });
    }
  }
  const timeout = setTimeout(() => controller.abort(new Error("ZEROINBOX service timed out.")), timeoutMs);
  try {
    const accepted = await fetch(`${root}/runs`, {
      method: "POST",
      headers,
      body: JSON.stringify({ raw: clean(raw) || "sort --commit" }),
      signal: controller.signal,
    });
    const submitted = await jsonResponse(accepted);
    const runId = clean(submitted.run_id ?? submitted.runId);
    if (!runId) {
      throw new Error("ZEROINBOX service did not return a run id.");
    }
    let payload;
    while (true) {
      await wait(1000, controller.signal);
      const response = await fetch(`${root}/runs/${encodeURIComponent(runId)}`, {
        headers,
        signal: controller.signal,
      });
      payload = await jsonResponse(response);
      if (payload.status === "completed") {
        break;
      }
      if (payload.status === "failed") {
        throw new Error(payload.error ?? "ZEROINBOX service run failed.");
      }
    }
    const remoteReportPath = clean(payload.reportPath);
    if (payload.reportAvailable && remoteReportPath) {
      const response = await fetch(`${root}/runs/${encodeURIComponent(runId)}/report`, {
        headers,
        signal: controller.signal,
      });
      if (!response.ok) {
        throw new Error(`ZEROINBOX service report download failed (HTTP ${response.status}).`);
      }
      const bytes = Buffer.from(await response.arrayBuffer());
      const targetDir = reportDir || path.join(process.cwd(), "REPORTS");
      await fs.mkdir(targetDir, { recursive: true });
      const targetPath = path.join(targetDir, `zeroinbox-${runId}.pdf`);
      await fs.writeFile(targetPath, bytes, { mode: 0o600 });
      payload.reportPath = targetPath;
      payload.media = `MEDIA:${targetPath}`;
      if (typeof payload.text === "string") {
        payload.text = payload.text.replaceAll(remoteReportPath, targetPath);
      }
    }
    return payload;
  } finally {
    clearTimeout(timeout);
    if (signal) {
      signal.removeEventListener("abort", abortParent);
    }
  }
}
