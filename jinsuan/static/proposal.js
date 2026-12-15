(() => {
  "use strict";

  const el = (id) => document.getElementById(id);
  const params = new URLSearchParams(window.location.search);
  const threadId = params.get("thread_id") || "";
  const runId = params.get("run_id") || "";
  const basePath = `/api/consultations/${encodeURIComponent(threadId)}/proposals/${encodeURIComponent(runId)}`;
  const editable = {
    title: "title", customer_name: "customer-name", author: "author",
    summary: "summary", notes: "notes", selected_offering_id: "selected-offering",
  };
  const requirementLabels = {
    purpose: "用途", gpu_count: "GPU张数", min_vram_gib: "单卡显存（GiB）",
    hours_per_day: "每日小时数", days: "使用天数", budget_cny: "资源预算（元）",
    region: "地域", software: "软件 / 模型",
  };
  const labels = {
    inference_validation: "推理验证", research_trial: "研发试用",
    synthetic: "模拟业务数据", company_provided: "公司提供", user_entered: "用户录入",
    compatibility_unverified: "软件兼容性待确认", stock_unverified: "实时库存待确认",
    single_card_memory_below_minimum: "单卡显存不足", insufficient_gpu_count: "GPU张数不足",
    region_mismatch: "地域不符", background: "背景资料", guidance: "业务指引",
    compatibility: "兼容性资料", tax: "税费", storage: "存储", bandwidth: "带宽",
    technical_services: "技术服务", no_match: "没有满足当前硬约束的候选。",
    incomplete_price: "部分候选缺少可用价格，费用不完整。",
    candidate_available: "存在资源费用在预算内的候选，仍需人工确认。",
    budget_exceeded: "候选资源费用均超出预算，保留原张数和使用时间。",
  };
  let documentData = null;
  let baseline = null;
  let loading = false;
  let saving = false;
  let exporting = false;
  let conflict = false;
  let unavailable = false;
  let generation = 0;
  let controller = null;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function text(value, empty = "未记录") {
    if (value === null || value === undefined || value === "") return empty;
    if (Array.isArray(value)) return value.map((item) => text(item)).join("、");
    if (typeof value === "object") return JSON.stringify(value);
    return Object.hasOwn(labels, value) ? labels[value] : String(value);
  }

  function dateText(value) {
    if (!value) return "未记录";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", second: "2-digit",
    }).format(date);
  }

  function currentId() { return documentData?.revision_id || "generated"; }
  function isLatest() { return Boolean(documentData) && currentId() === documentData.latest_revision_id; }
  function normalizeLineEndings(value) { return value.replace(/\r\n?/g, "\n"); }
  function readFields() {
    return Object.fromEntries(Object.entries(editable).map(([name, id]) =>
      [name, normalizeLineEndings(el(id).value)]));
  }
  function dirty() {
    return Boolean(baseline) && Object.entries(readFields()).some(([name, value]) => baseline[name] !== value);
  }
  function clearError() { el("error").hidden = true; el("error").textContent = ""; }
  function showError(error) {
    el("error").textContent = error.message || String(error);
    el("error").hidden = false;
  }

  async function responseError(response) {
    const raw = await response.text();
    let detail;
    try { detail = JSON.parse(raw)?.detail; } catch { /* A proxy may return a non-JSON error. */ }
    const message = typeof detail === "string" ? detail : Array.isArray(detail)
      ? detail.map((item) => `${(item.loc || []).join(" / ")}：${item.msg || "内容不符合要求"}`).join("\n")
      : response.status === 404 ? "该咨询、方案或修订不存在，请从咨询历史重新打开。"
        : `请求失败（${response.status}），请稍后重试。`;
    const error = new Error(message);
    error.status = response.status;
    return error;
  }

  async function request(path, options = {}) {
    try { return await fetch(path, { cache: "no-store", ...options }); }
    catch (error) {
      if (error.name === "AbortError") throw error;
      throw new Error("无法连接服务，请检查连接后重试。");
    }
  }

  async function getDocument(revisionId, signal) {
    const query = revisionId && revisionId !== "generated" ? `?revision_id=${encodeURIComponent(revisionId)}` : "";
    const response = await request(`${basePath}/document${query}`, { signal });
    if (!response.ok) throw await responseError(response);
    return validateDocument(await response.json());
  }

  function validateDocument(data) {
    if (!data || data.thread_id !== threadId || data.run_id !== runId || !data.proposal ||
        !data.revision_id || !data.latest_revision_id || !Array.isArray(data.revisions) ||
        Object.keys(editable).some((name) => typeof data.fields?.[name] !== "string")) {
      throw new Error("方案文档响应不完整或归属不符，请重新读取。");
    }
    return data;
  }

  function syncControls() {
    const changed = dirty();
    const busy = loading || saving || exporting;
    el("document-layout").setAttribute("aria-busy", String(busy));
    el("editor-fields").disabled = !documentData || busy || unavailable || !isLatest() || conflict;
    el("revision-select").disabled = !documentData || busy;
    el("reload-button").disabled = !threadId || !runId || busy;
    el("latest-button").hidden = !documentData || (isLatest() && !conflict);
    el("latest-button").disabled = busy;
    el("save-button").disabled = !documentData || busy || unavailable || !changed || !isLatest() || conflict;
    el("save-button").textContent = saving ? "正在保存…" : "保存新修订";
    el("discard-button").disabled = !changed || busy;
    el("export-button").disabled = !documentData || busy || unavailable || changed;
    el("export-button").textContent = exporting ? "正在下载…" : "下载 Word";
    el("conflict-message").hidden = !conflict;
    el("historical-note").hidden = !documentData || isLatest() || conflict;
    el("edit-mode").textContent = !documentData ? "待加载" : conflict ? "存在保存冲突" : isLatest() ? "最新修订" : "历史文稿 · 只读";
    el("preview-state").textContent = changed ? "未保存修改" : currentId() === "generated" ? "生成原稿" : "已保存修订";
    el("save-hint").textContent = conflict ? "请读取最新修订后重新编辑。" : !isLatest() && documentData
      ? "历史文稿不可保存，请先切换到最新修订。" : "每次保存新增一条修订记录。";
    el("export-hint").textContent = changed ? "有未保存修改，请先保存或放弃修改再下载。" : "下载当前所选原稿或已保存修订。";
    el("document-status").textContent = loading ? "正在读取文稿…" : saving ? "正在保存新修订…" : exporting ? "正在下载所选修订…"
      : unavailable ? "读取失败，请重试" : conflict ? "存在版本冲突，输入已保留"
        : changed ? "有未保存修改" : !documentData ? "尚未读取" : isLatest() ? "当前为最新修订，修改后可保存" : "当前为历史文稿";
  }

  function updateAnnotations() {
    if (!documentData) return;
    const fields = readFields();
    el("snapshot-title").textContent = fields.title || "未填写方案标题";
    definitionList(el("annotation-meta"), [
      ["客户", fields.customer_name || "未填写"], ["编写人", fields.author || "未填写"],
      ["选定候选", fields.selected_offering_id || "暂不指定"],
    ]);
    el("annotation-summary").textContent = fields.summary || "未填写摘要";
    el("annotation-notes").textContent = fields.notes || "无人工备注";
    for (const row of el("candidates").querySelectorAll("tbody tr")) {
      row.classList.toggle("selected", row.dataset.offeringId === fields.selected_offering_id);
    }
  }

  function definitionList(container, entries) {
    container.replaceChildren();
    for (const [label, value] of entries) {
      const row = element("div");
      row.append(element("dt", label), element("dd", value));
      container.append(row);
    }
  }

  function dataTable(headers, rows, label) {
    const wrapper = element("div", undefined, "table-scroll");
    wrapper.tabIndex = 0;
    wrapper.setAttribute("role", "region");
    wrapper.setAttribute("aria-label", label);
    const table = element("table");
    const caption = element("caption", label, "sr-only");
    const head = element("thead");
    const heading = element("tr");
    for (const title of headers) {
      const th = element("th", title);
      th.scope = "col";
      heading.append(th);
    }
    head.append(heading);
    const body = element("tbody");
    body.append(...rows);
    table.append(caption, head, body);
    wrapper.append(table);
    return wrapper;
  }

  function tableCell(row, value, className) {
    row.append(element("td", value, className));
  }

  function renderCandidates(container, records, heading, excluded = false) {
    container.replaceChildren();
    if (heading) container.append(element("h4", heading, "data-table-heading"));
    if (!records.length) {
      container.append(element("p", excluded ? "无排除记录。" : "无候选记录。", "empty"));
      return;
    }
    const rows = records.map((record) => {
      const row = element("tr");
      row.dataset.offeringId = record.offering_id || "";
      tableCell(row, text(record.offering_id));
      tableCell(row, text(record.name), "cell-name");
      tableCell(row, text(record.vram_gib));
      tableCell(row, text(record.max_gpu_count));
      tableCell(row, text(record.region));
      tableCell(row, text(excluded ? record.reasons : record.pending, excluded ? "未记录理由" : "未记录"), "cell-reasons");
      tableCell(row, text(record.source_kind));
      return row;
    });
    container.append(dataTable(["服务标识", "服务名称", "显存（GiB）", "最大GPU张数", "地域", excluded ? "排除理由" : "待确认", "来源"], rows, heading || "排除记录"));
  }

  function renderCosts(proposal) {
    el("costs").replaceChildren();
    for (const cost of proposal.costs || []) {
      const entry = element("div", undefined, "cost-entry");
      const heading = element("div", undefined, "section-heading");
      heading.append(element("strong", text(cost.offering_id)), element("span", `¥ ${text(cost.amount_cny)}`, "amount"));
      const inputs = cost.inputs || {};
      entry.append(heading,
        element("p", `${text(inputs.gpu_count)}张 × ${text(inputs.hours_per_day)}小时/天 × ${text(inputs.days)}天 × ${text(inputs.unit_price_cny)}元/GPU/小时 = ${text(cost.amount_cny)}元`, "formula"),
        element("p", cost.within_budget === true ? "资源费用在预算内。" : cost.within_budget === false
          ? `资源费用超预算 ¥ ${text(cost.over_budget_cny)}。` : "预算比较未记录。",
        cost.within_budget === false ? "over-budget" : "muted"),
        element("p", `价格记录：${text(cost.price_id)} / ${text(cost.price_version)} · 计价日期：${text(cost.pricing_date || proposal.pricing_date)} · ${text(cost.source_kind)}`, "muted"));
      if (cost.formula) entry.append(element("p", `原始公式：${cost.formula}`, "muted formula"));
      if (cost.not_included?.length) entry.append(element("p", `未含：${cost.not_included.map((item) => text(item)).join("、")}`, "muted"));
      el("costs").append(entry);
    }
    for (const [id, error] of Object.entries(proposal.cost_errors || {})) {
      const entry = element("div", undefined, "cost-entry");
      entry.append(element("strong", id), element("p", `费用待补充：${text(error?.message || error)}`, "over-budget"));
      el("costs").append(entry);
    }
    if (!el("costs").childElementCount) el("costs").append(element("p", "未生成费用结果。", "empty"));
  }

  function renderSources(proposal) {
    el("sources").replaceChildren();
    for (const source of proposal.sources || []) {
      const section = element("div", undefined, "source-entry");
      const heading = element("div", undefined, "section-heading");
      const tone = source.source_kind === "synthetic" ? "synthetic" : source.source_kind === "company_provided" ? "company" : "";
      heading.append(element("strong", `${text(source.evidence_id)} · ${text(source.section)}`),
        element("span", `${text(source.source_kind)} · ${text(source.category, "业务指引")}`, `source-kind ${tone}`));
      const page = Number.isInteger(source.page) && source.page > 0 ? source.page : null;
      section.append(heading, element("p", `${text(source.source_file)}${page ? ` · 第${page}页（物理页码）` : ""}`, "muted"));
      if (source.conflict_group) section.append(element("p", `资料口径需核实 · ${source.conflict_group}`, "over-budget"));
      if (source.category === "background") section.append(element("p", "公司背景资料，独立于业务目录和价格来源。", "muted"));
      const original = element("details");
      original.open = true;
      original.append(element("summary", "来源原文"), element("p", source.text || "未记录原文", "source-text"));
      section.append(original);
      if (proposal.data_version_id && /^[a-f0-9]{64}$/.test(source.file_sha256 || "")) {
        const link = element("a", page ? `打开原文件 · 第${page}页` : "打开原文件");
        link.href = `/api/versions/${encodeURIComponent(proposal.data_version_id)}/sources/${encodeURIComponent(source.file_sha256)}${page ? `#page=${page}` : ""}`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        section.append(link);
      }
      if (source.file_sha256) section.append(element("p", `文件摘要：${source.file_sha256}`, "muted source-fingerprint"));
      el("sources").append(section);
    }
    if (!el("sources").childElementCount) el("sources").append(element("p", "生成快照中没有资料依据。", "empty"));
  }

  function renderSnapshot(data) {
    const proposal = data.proposal;
    definitionList(el("requirements"), Object.entries(requirementLabels).map(([key, label]) =>
      [label, text(proposal.requirements?.[key], "待确认")]));
    el("requirement-version").textContent = `需求修订 ${text(proposal.requirement_revision)}`;
    el("outcome").textContent = text(proposal.outcome, "未记录筛选结论");
    renderCosts(proposal);
    renderCandidates(el("candidates"), proposal.candidates || [], "本轮比较候选");
    renderCandidates(el("alternatives"), proposal.alternatives || [], "其他符合字段约束的服务");
    renderCandidates(el("excluded"), proposal.excluded || [], "", true);
    el("pending").replaceChildren(...(proposal.pending || []).map((item) => element("li", text(item))));
    if (!el("pending").childElementCount) el("pending").append(element("li", "快照未记录待确认事项。"));
    renderSources(proposal);
    definitionList(el("snapshot-provenance"), [
      ["数据集", text(proposal.dataset_id)], ["数据版本", text(proposal.data_version_id)],
      ["业务来源", text(proposal.source_kind)], ["计价日期", text(proposal.pricing_date)],
      ["生成时间", dateText(data.base_created_at)], ["运行标识", runId], ["咨询标识", threadId],
    ]);
    el("snapshot").hidden = false;
    el("snapshot-empty").hidden = true;
  }

  function revisionLabel(revision) {
    return `${revision.revision_id === "generated" ? "生成原稿" : `修订 ${revision.revision_number}`}${revision.revision_id === documentData.latest_revision_id ? " · 最新" : ""} · ${dateText(revision.created_at)}`;
  }

  function applyDocument(data) {
    documentData = data;
    baseline = Object.fromEntries(Object.entries(data.fields).map(([name, value]) =>
      [name, normalizeLineEndings(value)]));
    conflict = false;
    unavailable = false;
    const summaries = new Map(data.revisions.map((item) => [item.revision_id, item]));
    if (!summaries.has("generated")) summaries.set("generated", {
      revision_id: "generated", revision_number: 0, created_at: data.base_created_at,
    });
    if (!summaries.has(data.revision_id)) summaries.set(data.revision_id, {
      revision_id: data.revision_id, revision_number: data.revision_number, created_at: data.created_at,
    });
    el("revision-select").replaceChildren();
    for (const revision of [...summaries.values()].sort((a, b) => a.revision_number - b.revision_number)) {
      const option = element("option", revisionLabel(revision));
      option.value = revision.revision_id;
      el("revision-select").append(option);
    }
    el("revision-select").value = data.revision_id;
    el("selected-offering").replaceChildren();
    const empty = element("option", "暂不指定");
    empty.value = "";
    el("selected-offering").append(empty);
    for (const candidate of data.proposal.candidates || []) {
      const option = element("option", `${candidate.offering_id} · ${candidate.name || "未命名服务"}`);
      option.value = candidate.offering_id;
      el("selected-offering").append(option);
    }
    for (const [name, id] of Object.entries(editable)) el(id).value = data.fields[name];
    el("proposal-reference").textContent = `${text(data.proposal.dataset_id)} · 运行 ${runId}`;
    el("revision-info").textContent = `${data.revision_id === "generated" ? "生成原稿" : `修订 ${data.revision_number}`} · ${dateText(data.created_at)}`;
    const url = new URL(window.location.href);
    if (data.revision_id === "generated") url.searchParams.delete("revision_id");
    else url.searchParams.set("revision_id", data.revision_id);
    window.history.replaceState(null, "", url);
    renderSnapshot(data);
    updateAnnotations();
  }

  function allowDiscard() {
    return !dirty() || window.confirm("有未保存修改。放弃这些修改并读取文稿？");
  }

  async function loadDocument(revisionId, latest = false) {
    if (saving || exporting) return;
    const token = ++generation;
    controller?.abort();
    const pending = new AbortController();
    controller = pending;
    loading = true;
    clearError();
    syncControls();
    try {
      let data = await getDocument(latest ? "generated" : revisionId, pending.signal);
      if (token !== generation) return;
      if (latest && data.latest_revision_id !== data.revision_id) {
        data = await getDocument(data.latest_revision_id, pending.signal);
      }
      if (token !== generation) return;
      applyDocument(data);
    } catch (error) {
      if (token !== generation || error.name === "AbortError") return;
      unavailable = true;
      showError(error);
      el("revision-select").value = currentId();
      if (!documentData) el("snapshot-empty").textContent = "未能读取方案，请重试或从咨询历史重新打开。";
    } finally {
      if (token === generation) {
        loading = false;
        controller = null;
        syncControls();
      }
    }
  }

  async function saveRevision(event) {
    event.preventDefault();
    if (el("save-button").disabled || !isLatest() || !dirty()) return;
    const fields = readFields();
    if (fields.selected_offering_id && !(documentData.proposal.candidates || []).some((item) =>
      item.offering_id === fields.selected_offering_id)) {
      showError(new Error("选定服务必须来自本方案的比较候选。"));
      return;
    }
    const token = ++generation;
    const pending = new AbortController();
    controller?.abort();
    controller = pending;
    saving = true;
    clearError();
    syncControls();
    try {
      const response = await request(`${basePath}/revisions`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ base_revision_id: documentData.latest_revision_id, fields }),
        signal: pending.signal,
      });
      if (!response.ok) throw await responseError(response);
      const data = validateDocument(await response.json());
      if (token !== generation) return;
      applyDocument(data);
    } catch (error) {
      if (token !== generation || error.name === "AbortError") return;
      if (error.status === 409) conflict = true;
      showError(error);
    } finally {
      if (token === generation) { saving = false; controller = null; syncControls(); }
    }
  }

  function downloadName(response, revisionId) {
    const disposition = response.headers.get("Content-Disposition") || "";
    const encoded = disposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
    const plain = disposition.match(/filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;]+)/i);
    let filename = plain?.[1] || plain?.[2] || `锦算方案-${runId}-${revisionId}.docx`;
    if (encoded) {
      try { filename = decodeURIComponent(encoded[1].trim()); } catch { /* Keep a usable fallback filename. */ }
    }
    filename = filename.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_").slice(0, 160).trim();
    return filename.toLowerCase().endsWith(".docx") ? filename : `${filename || "锦算方案"}.docx`;
  }

  async function exportDocument() {
    if (el("export-button").disabled || dirty()) return;
    const revisionId = currentId();
    const token = ++generation;
    const pending = new AbortController();
    controller = pending;
    exporting = true;
    clearError();
    syncControls();
    try {
      const query = revisionId === "generated" ? "" : `?revision_id=${encodeURIComponent(revisionId)}`;
      const response = await request(`${basePath}/export.docx${query}`, { signal: pending.signal });
      if (!response.ok) throw await responseError(response);
      const type = response.headers.get("Content-Type") || "";
      if (/json|text\/|html/i.test(type)) throw new Error("服务未返回 Word 文件，请重新下载。");
      const blob = await response.blob();
      if (token !== generation || currentId() !== revisionId || dirty()) return;
      if (!blob.size) throw new Error("Word 文件为空，请重新下载。");
      const url = URL.createObjectURL(blob);
      const link = element("a");
      link.href = url;
      link.download = downloadName(response, revisionId);
      link.hidden = true;
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      if (token === generation && error.name !== "AbortError") showError(error);
    } finally {
      if (token === generation) { exporting = false; controller = null; syncControls(); }
    }
  }

  el("editor-form").addEventListener("submit", saveRevision);
  for (const id of Object.values(editable)) {
    el(id).addEventListener("input", () => { updateAnnotations(); syncControls(); });
    el(id).addEventListener("change", () => { updateAnnotations(); syncControls(); });
  }
  el("revision-select").addEventListener("change", () => {
    const selected = el("revision-select").value;
    if (!allowDiscard()) { el("revision-select").value = currentId(); return; }
    loadDocument(selected);
  });
  el("latest-button").addEventListener("click", () => { if (allowDiscard()) loadDocument("generated", true); });
  el("reload-button").addEventListener("click", () => {
    if (allowDiscard()) loadDocument(documentData ? currentId() : params.get("revision_id") || "generated");
  });
  el("discard-button").addEventListener("click", () => {
    if (el("discard-button").disabled) return;
    for (const [name, id] of Object.entries(editable)) el(id).value = baseline[name];
    updateAnnotations();
    syncControls();
    clearError();
  });
  el("export-button").addEventListener("click", exportDocument);
  window.addEventListener("beforeunload", (event) => {
    if (!dirty()) return;
    event.preventDefault();
    event.returnValue = "";
  });
  if (!threadId || !runId) {
    unavailable = true;
    el("proposal-reference").textContent = "缺少方案定位信息";
    el("snapshot-empty").textContent = "请从售前咨询的历史方案入口打开文稿。";
    showError(new Error("地址需包含咨询与运行标识，请从咨询历史重新打开。"));
    syncControls();
  } else {
    loadDocument(params.get("revision_id") || "generated");
  }
})();
