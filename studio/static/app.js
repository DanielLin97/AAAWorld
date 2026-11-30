const el = (id) => document.getElementById(id);
const modes = {
  single: "使用第一轮题目生成一个完整游戏。",
  fixed: "按题目的四轮要求迭代；后续轮次使用实际试玩观察。需要支持图像的模型。",
  "self-corr": "每轮依据上一版的 Auto 评测报告改进游戏，共四轮。",
  "hitl-dev": "第一轮后暂停。你可以试玩并逐轮写下开发反馈。",
  "hitl-player": "第一轮后暂停。试玩后提交整体和四维评分，驱动下一轮生成。",
  "sub-rsi":
    "同一模型生成、试玩并给自己的作品打分，根据反馈迭代四轮。需要支持图像的模型。",
};
const labels = {
  running: "生成中",
  awaiting_feedback: "等待反馈",
  completed: "已完成",
  failed: "生成失败",
  interrupted: "已中断",
};
const dims = [
  ["overall", "整体质量", 100],
  ["playability", "可玩性", 4],
  ["stability", "稳定性", 4],
  ["visual_quality", "视觉质量", 4],
  ["interaction_feedback", "交互与视觉反馈", 4],
];
let games = [],
  autoModels = {},
  username = "",
  current = "",
  run = null,
  timer;
const option = (text, value) => new Option(text, value);
function notice(message, error = false) {
  el("notice").textContent = message;
  el("notice").classList.toggle("error", error);
}
async function api(path, data) {
  const opts =
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        };
  const response = await fetch("api/" + path, { ...opts, cache: "no-store" });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "请求未完成，请重试。");
  return result;
}
function chooseTasks() {
  const visible = games.filter(
    (t) => !el("tier").value || t.tier === el("tier").value,
  );
  el("task").replaceChildren(...visible.map((t) => option(t.title, t.id)));
  paintTask();
}
function paintTask() {
  const task = games.find((t) => t.id === el("task").value);
  el("task-tag").textContent = task
    ? task.tier.toUpperCase() + " / " + task.id
    : "";
  el("task-prompt").textContent = task?.prompt || "";
}
function annotateSummary() {
  const count = accountList().length + Number(el("extra").value);
  el("summary").textContent =
    "合计 " + count + " 个账号，申请 " + (el("total").value || 0) + " 次标注。";
}
function accountList() {
  return [
    ...new Set(
      el("accounts")
        .value.split(/[,，、\n]+/)
        .map((a) => a.trim())
        .filter(Boolean),
    ),
  ];
}
function hidePreview() {
  el("game").hidden = true;
  el("game").removeAttribute("srcdoc");
  el("preview").textContent = "试玩当前版本";
}
async function selectRun(id) {
  clearTimeout(timer);
  if (current !== id) {
    hidePreview();
    el("resume").reset();
    el("apply").reset();
    el("accounts").value = username;
    annotateSummary();
  }
  current = id;
  const result = await api("runs/" + id);
  if (current !== id) return;
  run = result;
  const { task, status, mode, model, application, detail } = run;
  el("run").hidden = false;
  el("run-name").textContent = games.find((t) => t.id === task)?.title || task;
  el("status").textContent = labels[status] || status;
  el("run-info").textContent = [
    model,
    mode,
    (run.round_count || 0) + " 轮完成",
  ].join(" · ");
  el("detail").textContent = detail || "";
  el("preview").hidden = !run.has_preview;
  el("apply").hidden = status !== "completed" || Boolean(application);
  el("resume").hidden = ![
    "failed",
    "awaiting_feedback",
    "interrupted",
  ].includes(status);
  const waiting = status === "awaiting_feedback";
  el("resume-title").textContent = waiting
    ? "为第 " + run.next_round + " 轮填写反馈"
    : "重试本次生成";
  el("comment-wrap").hidden = !waiting;
  el("comment").required = waiting && mode === "hitl-dev";
  el("ratings").hidden = !waiting || mode !== "hitl-player";
  el("ratings")
    .querySelectorAll("input")
    .forEach((input) => (input.disabled = el("ratings").hidden));
  el("receipt").textContent = application
    ? "申请已收件 · " + application.id
    : "";
  if (status === "running")
    timer = setTimeout(
      () => selectRun(id).catch((e) => notice(e.message, true)),
      2400,
    );
}
async function refresh(wanted) {
  const data = await api("runs");
  username = data.username;
  el("account").textContent = username;
  el("history-note").textContent = data.runs.length
    ? "选择一次生成，查看进度、试玩或申请标注。"
    : "完成首次生成后，记录会出现在这里。";
  const history = el("history");
  history.hidden = !data.runs.length;
  history.replaceChildren(
    ...data.runs.map((r) =>
      option(
        [
          games.find((t) => t.id === r.task)?.title || r.task,
          r.model,
          r.mode,
          new Date(r.created).toLocaleString(),
        ].join(" · "),
        r.id,
      ),
    ),
  );
  if (data.runs.length) {
    const id =
      wanted && data.runs.some((r) => r.id === wanted)
        ? wanted
        : data.runs[0].id;
    history.value = id;
    await selectRun(id);
  }
}
function form(id, action) {
  el(id).addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button");
    button.disabled = true;
    try {
      notice("");
      await action();
    } catch (e) {
      notice(e.message, true);
      el("notice").scrollIntoView({ block: "nearest" });
    } finally {
      button.disabled = false;
    }
  });
}
function modeChanged() {
  const mode = el("mode").value;
  const reviewer = autoModels[el("provider").value];
  el("mode-hint").textContent =
    modes[mode] +
    (mode === "self-corr" && reviewer
      ? " 独立评审模型 " + reviewer + " 的费用也计入该密钥。"
      : "");
}
window.addEventListener("focus", () => {
  if (games.length && !username)
    refresh().catch((e) => {
      el("history-note").textContent = e.message;
    });
});
el("tier").onchange = chooseTasks;
el("task").onchange = paintTask;
el("mode").onchange = modeChanged;
el("provider").onchange = modeChanged;
el("refresh").onclick = () =>
  refresh(current).catch((e) => notice(e.message, true));
el("history").onchange = () =>
  selectRun(el("history").value).catch((e) => notice(e.message, true));
el("preview").onclick = async () => {
  if (!el("game").hidden) {
    hidePreview();
    return;
  }
  const rid = current;
  try {
    const { html } = await api("runs/" + rid + "/preview");
    if (current !== rid) return;
    el("game").srcdoc = html;
    el("game").hidden = false;
    el("preview").textContent = "关闭试玩";
  } catch (e) {
    notice(e.message, true);
  }
};
for (const [id, label, max] of dims) {
  const box = document.createElement("div"),
    name = document.createElement("label"),
    field = document.createElement("input");
  field.id = "rating-" + id;
  field.type = "number";
  field.min = "0";
  field.max = max;
  field.required = true;
  field.step = "any";
  name.htmlFor = field.id;
  name.textContent = label + "（0–" + max + "）";
  box.append(name, field);
  el("ratings").append(box);
}
for (const id of ["accounts", "extra", "total"])
  el(id).oninput = annotateSummary;
form("generate", async () => {
  const result = await api("runs", {
    task: el("task").value,
    mode: el("mode").value,
    provider: el("provider").value,
    model: el("model").value.trim(),
    key: el("key").value,
  });
  el("key").value = "";
  await refresh(result.id);
  el("history").scrollIntoView({ block: "center" });
});
form("resume", async () => {
  const input = { key: el("resume-key").value };
  if (run.status === "awaiting_feedback") {
    input.feedback = { comment: el("comment").value };
    if (run.mode === "hitl-player")
      for (const [id] of dims)
        input.feedback[id] = Number(el("rating-" + id).value);
  }
  const rid = current;
  await api("runs/" + rid + "/resume", input);
  el("resume").reset();
  hidePreview();
  await selectRun(rid);
});
form("apply", async () => {
  const accounts = accountList(),
    extra = Number(el("extra").value),
    annotations = Number(el("total").value);
  if (accounts.length + extra < 1 || accounts.length + extra > annotations)
    throw new Error("请至少选择一个账号，并为每个账号预留一次标注。");
  const rid = current;
  await api("runs/" + rid + "/apply", { accounts, extra, annotations });
  await selectRun(rid);
});
(async () => {
  modeChanged();
  const catalog = await api("tasks");
  games = catalog.games;
  autoModels = catalog.auto_models;
  el("provider").replaceChildren(
    ...catalog.providers.map((name) => option(name, name)),
  );
  modeChanged();
  chooseTasks();
  try {
    await refresh();
  } catch (e) {
    el("history-note").textContent = e.message;
  }
})().catch((e) => notice(e.message, true));
