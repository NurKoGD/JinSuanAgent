const el = (id) => document.getElementById(id);
const statuses = {
  new: "待输入", running: "处理中", needs_input: "等待补充",
  draft: "草稿已生成", partial: "部分完成", error: "本轮出错",
  answered: "已回答", no_evidence: "未检索到依据", out_of_scope: "需要技术确认",
};
const fields = {
  purpose: "用途", gpu_count: "GPU张数", min_vram_gib: "单卡显存（GiB）",
  hours_per_day: "每日小时数", days: "使用天数", budget_cny: "资源预算（元）",
  region: "地域", software: "软件 / 模型",
};
const nodeLabels = {
  extract: "整理需求", validate: "检查字段", agent: "选择操作",
  search_knowledge: "检索资料", find_offerings: "筛选服务",
  estimate_cost: "计算费用", build_proposal: "装配方案", finalize: "校验并输出",
};
let current = null;
let sending = false;
let historyRequest = 0;

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options, headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "请求内容不符合要求");
  return data;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function showError(error) {
  el("error").textContent = error.message || String(error);
  el("error").hidden = false;
}

async function refreshList() {
  const records = await api("/api/consultations");
  el("thread-list").replaceChildren();
  for (const record of records) {
    const button = element("button", record.title, `thread${current === record.thread_id ? " active" : ""}`);
    button.type = "button";
    button.disabled = sending;
    button.addEventListener("click", async () => {
      current = record.thread_id;
      localStorage.setItem("jinsuan-thread", current);
      try { render(await api(`/api/consultations/${current}`)); await refreshList(); }
      catch (error) { showError(error); }
    });
    el("thread-list").append(button);
  }
}

function render(state) {
  const sourceKind = state.source_kind || "synthetic";
  el("source-label").textContent = sourceKind === "synthetic" ? "模拟业务数据" : "企业导入资料";
  el("dataset-version").textContent = `${state.dataset_id || "demo-v1"} / ${state.data_version?.label || "原型 v1"}`;
  el("dataset-origin").textContent = sourceKind === "synthetic" ? "目录、价格和适配记录为模拟数据；公司PDF仅作业务背景。" : "资料来源为用户导入，费用、适配及交付仍需人工复核。";
  el("thread-title").textContent = state.title || "新咨询";
  el("thread-status").textContent = statuses[state.status] || state.status;
  el("run-info").textContent = state.tool_count === undefined ? "" : `${state.tool_count} 次工具调用 · ${Math.round(state.active_seconds || 0)}秒`;
  el("revision").textContent = state.requirement_revision ? `v${state.requirement_revision}` : "";
  const dialogue = state.dialogue || [];
  el("dialogue").replaceChildren();
  if (dialogue.length) {
    for (const message of dialogue) {
      const row = element("article", undefined, `message ${message.role}`);
      row.append(element("div", message.role === "user" ? "客户需求" : "锦算助手", "role"));
      row.append(element("div", message.text, "text"));
      el("dialogue").append(row);
    }
    el("dialogue").scrollTop = el("dialogue").scrollHeight;
  } else el("dialogue").append(element("div", "等待客户需求", "empty"));
  el("questions").hidden = state.status !== "needs_input";
  el("questions").textContent = state.status === "needs_input" ? state.answer : "";
  el("requirements").replaceChildren();
  for (const [key, label] of Object.entries(fields)) {
    const row = element("div");
    let value = state.requirement?.[key];
    if (value === "inference_validation") value = "推理验证";
    if (value === "research_trial") value = "研发试用";
    row.append(element("dt", label), element("dd", value ?? "待确认"));
    el("requirements").append(row);
  }
  el("costs").replaceChildren();
  const candidates = state.matches?.candidates || [];
  if (state.matches && !candidates.length) {
    el("costs").append(element("p", "无满足硬约束的候选"));
  } else if (!candidates.length) {
    el("costs").append(element("p", "尚未筛选"));
  }
  for (const candidate of candidates) {
    const item = element("div", undefined, "cost-item");
    item.append(element("div", `${candidate.offering_id} · ${candidate.vram_gib}GiB`));
    const cost = (state.costs || []).find((entry) => entry.offering_id === candidate.offering_id);
    if (cost) {
      item.append(element("strong", `¥ ${cost.amount_cny}`));
      const inputs = cost.inputs;
      item.append(element("div", `${inputs.gpu_count}张 × ${inputs.hours_per_day}小时 × ${inputs.days}天 × ¥${inputs.unit_price_cny}`));
      item.append(element("div", cost.within_budget ? "资源费用在预算内" : `超预算 ¥${cost.over_budget_cny}`, cost.within_budget ? "" : "over"));
    } else item.append(element("div", state.proposal?.cost_errors?.[candidate.offering_id] ? "缺少可用价格，待补充" : "费用待计算"));
    el("costs").append(item);
  }
  if (state.matches?.alternatives?.length) el("costs").append(element("p", `另有 ${state.matches.alternatives.length} 条符合字段约束，本轮比较排序前3条。`));
  el("evidence").replaceChildren();
  for (const source of state.evidence || []) {
    const item = element("details");
    item.append(element("summary", `${source.evidence_id} · ${source.section}`));
    item.append(element("div", `${source.source_file}\n${source.text}`, "evidence-text"));
    item.append(element("div", `${source.source_kind === "synthetic" ? "模拟资料" : "企业提供资料"}${source.category === "background" ? " · 仅作背景" : ""}${source.conflict_group ? " · 口径需核实" : ""}`, "source-meta"));
    if (source.file_sha256 && state.data_version_id) {
      const link = element("a", source.page ? `查看原文件 · 第${source.page}页` : "查看原文件");
      link.href = `/api/versions/${encodeURIComponent(state.data_version_id)}/sources/${source.file_sha256}${source.page ? `#page=${source.page}` : ""}`;
      link.target = "_blank";
      link.rel = "noopener";
      item.append(link);
    }
    el("evidence").append(item);
  }
  if (!state.evidence?.length) el("evidence").append(element("p", "尚未检索"));
  el("trace").replaceChildren();
  for (const record of state.trace || []) {
    const label = nodeLabels[record.tool || record.node] || record.node;
    el("trace").append(element("li", `${label}${record.error ? " · 未完成" : ""}${record.seconds ? ` · ${record.seconds}秒` : ""}`));
  }
  loadHistory(state.thread_id);
}

async function loadHistory(threadId) {
  const request = ++historyRequest;
  if (!threadId) return;
  try {
    const history = await api(`/api/consultations/${threadId}/proposals`);
    if (current !== threadId || request !== historyRequest) return;
    el("proposal-history").replaceChildren();
    for (const record of history) {
      const item = element("details");
      item.append(element("summary", `${record.created_at.slice(0, 19).replace("T", " ")} · 需求v${record.proposal.requirement_revision}`));
      item.append(element("div", `数据版本：${record.proposal.data_version_id || "legacy-demo-v1"}`, "source-meta"));
      for (const cost of record.proposal.costs) item.append(element("p", `${cost.offering_id}：¥ ${cost.amount_cny}`));
      const editorLink = element("a", "编辑方案 / 下载 Word");
      editorLink.href = `/proposal?${new URLSearchParams({ thread_id: threadId, run_id: record.run_id })}`;
      item.append(editorLink);
      el("proposal-history").append(item);
    }
    if (!history.length) el("proposal-history").textContent = "尚未生成";
  } catch { if (current === threadId && request === historyRequest) el("proposal-history").textContent = "历史方案暂不可用"; }
}

async function createThread() {
  const record = await api("/api/consultations", { method: "POST", body: JSON.stringify({dataset_id: el("dataset-select").value}) });
  current = record.thread_id;
  localStorage.setItem("jinsuan-thread", current);
  el("dialogue").replaceChildren(element("div", "等待客户需求", "empty"));
  render(await api(`/api/consultations/${current}`));
  await refreshList();
  el("message").focus();
}

el("new-thread").addEventListener("click", () => createThread().catch(showError));
el("message-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = el("message").value.trim();
  if (!text || sending) return;
  el("error").hidden = true;
  if (!current) {
    try { await createThread(); } catch (error) { showError(error); return; }
  }
  sending = true;
  el("send").disabled = true;
  el("new-thread").disabled = true;
  el("message").disabled = true;
  el("dataset-select").disabled = true;
  el("activity").textContent = "正在整理需求";
  const thread = current;
  let poll = null;
  try {
    await refreshList();
    poll = setInterval(async () => {
      try {
        const state = await api(`/api/consultations/${thread}`);
        if (!sending || current !== thread) return;
        render(state);
        const last = state.trace?.at(-1);
        el("activity").textContent = last ? `正在处理 · ${nodeLabels[last.tool || last.node] || last.node}` : "正在整理需求";
      } catch { /* The send request reports actionable errors. */ }
    }, 1400);
    const state = await api(`/api/consultations/${thread}/messages`, { method: "POST", body: JSON.stringify({ text }) });
    render(state);
    el("message").value = "";
  } catch (error) { showError(error); }
  finally {
    clearInterval(poll);
    sending = false;
    el("send").disabled = false;
    el("new-thread").disabled = false;
    el("message").disabled = false;
    el("dataset-select").disabled = false;
    el("activity").textContent = "仅估算GPU资源费用";
    await refreshList().catch(showError);
    el("message").focus();
  }
});

async function init() {
  const health = await api("/api/health");
  if (health.datasets?.length) {
    el("dataset-select").replaceChildren();
    for (const dataset of health.datasets) {
      const option = element("option", `${dataset.dataset_id} / ${dataset.source_kind === "synthetic" ? "模拟" : "企业资料"}`);
      option.value = dataset.dataset_id;
      el("dataset-select").append(option);
    }
    el("dataset-select").value = "demo-v1";
  }
  el("model-status").textContent = health.mode === "live_model" ? `${health.model_id} · 已连接配置` : health.mode === "test_double" ? "测试替身" : "模型待配置";
  current = localStorage.getItem("jinsuan-thread");
  if (current) {
    try { render(await api(`/api/consultations/${current}`)); }
    catch { current = null; localStorage.removeItem("jinsuan-thread"); }
  }
  await refreshList();
}
init().catch(showError);
