(() => {
  "use strict";

  const el = (id) => document.getElementById(id);
  const tables = {
    offerings: {
      title: "服务目录", payload: "offerings",
      fields: [
        ["offering_id", "服务标识"], ["name", "服务名称"], ["vram_gib", "显存（GiB）"],
        ["max_gpu_count", "最大GPU张数"], ["region", "地域"], ["active", "在售状态"],
        ["dataset_id", "数据集"], ["version", "版本"], ["source_kind", "来源"],
      ],
    },
    prices: {
      title: "价格表", payload: "prices",
      fields: [
        ["price_id", "价格标识"], ["offering_id", "关联服务"], ["amount_cny", "单价（元）"],
        ["unit", "计价单位"], ["effective_from", "生效日期"], ["effective_to", "截止日期"],
        ["dataset_id", "数据集"], ["version", "版本"], ["source_kind", "来源"],
      ],
    },
    knowledge: {
      title: "知识表", payload: "evidence",
      fields: [
        ["evidence_id", "资料标识"], ["source_file", "来源文件"], ["section", "章节"],
        ["text", "正文"], ["page", "物理页码"], ["category", "资料类别"],
        ["conflict_group", "冲突分组"], ["file_sha256", "文件摘要"],
        ["dataset_id", "数据集"], ["version", "版本"], ["source_kind", "来源"],
      ],
    },
  };
  const tableNames = { offerings: "服务目录", prices: "价格表", evidence: "知识资料", knowledge: "知识表", dataset: "导入批次" };
  const sourceNames = { synthetic: "模拟业务数据", company_provided: "公司提供", user_entered: "用户录入" };
  const categories = { background: "背景资料", guidance: "业务指引", compatibility: "兼容性资料" };
  const uploadStates = {};
  let datasets = [];
  let versions = [];
  let revision = 0;
  let preview = null;
  let previewRevision = -1;
  let previewRequest = null;
  let previewPending = false;
  let mutationPending = false;
  let refreshing = false;
  let versionsPending = false;
  let versionsRequest = 0;
  let detailRequest = 0;
  let displayedDataset = "";

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function option(value, label) {
    const node = element("option", label);
    node.value = value;
    return node;
  }

  function datasetId() { return el("dataset-id").value.trim(); }
  function pathId(value) { return encodeURIComponent(value); }
  function sourceName(value) { return sourceNames[value] || value || "未标注来源"; }
  function setNotice(text) { el("notice").textContent = text; }
  function clearError() { el("error").hidden = true; el("error").textContent = ""; }
  function showError(error) {
    el("error").textContent = error.message || String(error);
    el("error").hidden = false;
  }

  async function api(path, options = {}) {
    let response;
    try { response = await fetch(path, options); }
    catch (error) {
      if (error.name === "AbortError") throw error;
      throw new Error("无法连接服务，请检查连接后重试。");
    }
    const text = await response.text();
    let data;
    try { data = text ? JSON.parse(text) : null; }
    catch { throw new Error(`服务返回了非 JSON 内容（${response.status}），请稍后重试。`); }
    if (!response.ok) {
      const detail = data?.detail ?? data?.message;
      const message = typeof detail === "string" ? detail : Array.isArray(detail)
        ? detail.map((item) => `${(item.loc || []).join(" / ")}：${item.msg || item.message || "内容不符合要求"}`).join("\n")
        : `请求失败（${response.status}），请检查内容后重试。`;
      throw new Error(message);
    }
    return data;
  }

  function jsonPost(body) {
    return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  }

  function syncControls() {
    const inspecting = Object.values(uploadStates).some((item) => item.inspecting);
    const inspectFailed = Object.values(uploadStates).some((item) => item.error);
    el("preview-button").disabled = mutationPending || previewPending || inspecting || inspectFailed;
    el("preview-button").textContent = previewPending ? "正在校验…" : inspecting ? "正在读取表头…" : "校验并预览";
    el("activate-button").disabled = mutationPending || refreshing || !preview?.valid ||
      !preview.preview_id || previewRevision !== revision || previewPending;
    el("activate-button").textContent = mutationPending ? "正在更新版本…" : "启用此批次";
    el("import-fields").disabled = mutationPending;
    el("refresh").disabled = mutationPending || refreshing;
    el("clear-documents").disabled = mutationPending || !el("documents").files.length;
    for (const item of Object.values(uploadStates)) {
      item.clear.disabled = mutationPending || !item.input.files.length;
      item.retry.disabled = mutationPending || item.inspecting;
    }
    for (const button of el("versions-list").querySelectorAll("button")) {
      button.disabled = mutationPending || refreshing || versionsPending || button.dataset.current === "true";
    }
  }

  function invalidatePreview() {
    revision += 1;
    const hadPreview = preview !== null || previewPending;
    preview = null;
    previewRevision = -1;
    if (previewRequest) previewRequest.abort();
    previewRequest = null;
    previewPending = false;
    el("preview-results").hidden = true;
    el("preview-payload").replaceChildren();
    el("preview-empty").hidden = false;
    el("preview-empty").textContent = hadPreview ? "导入内容已更改，请重新校验并预览。" : "选择文件后校验并预览，确认内容后启用。";
    el("validation-state").textContent = "待校验";
    el("preview-state").textContent = hadPreview ? "内容已更改，旧预览已失效" : "尚未生成预览";
    syncControls();
  }

  function buildUploads() {
    for (const [key, config] of Object.entries(tables)) {
      const row = element("div", undefined, "upload-row");
      const heading = element("div", undefined, "upload-header");
      const label = element("label", config.title);
      label.htmlFor = `upload-${key}`;
      const links = element("div", undefined, "template-links");
      const link = element("a", "下载模板");
      link.href = `/api/templates/${key}?format=csv`;
      link.setAttribute("download", `${key}.csv`);
      links.append(link);
      heading.append(label, links);
      const control = element("div");
      const fileControl = element("div", undefined, "file-control");
      const input = element("input");
      input.type = "file";
      input.id = `upload-${key}`;
      input.name = key;
      input.accept = ".csv,.xlsx,.json";
      const clear = element("button", "清空", "small-button");
      clear.type = "button";
      clear.setAttribute("aria-label", `清空${config.title}`);
      const status = element("p", "未上传，该表将为空。", "inspection-status");
      status.id = `inspect-status-${key}`;
      status.setAttribute("role", "status");
      input.setAttribute("aria-describedby", status.id);
      const retry = element("button", "重试读取表头", "small-button");
      retry.type = "button";
      retry.hidden = true;
      fileControl.append(input, clear);
      control.append(fileControl, status, retry);
      const mapping = element("details", undefined, "mapping");
      mapping.hidden = true;
      const summary = element("summary", "字段对应");
      const hint = element("p", "左侧为系统字段，右侧选择文件列。同名列自动对应；留空不重命名，默认字段可省略。数据集、版本和来源可由本批次补齐。", "hint");
      const grid = element("div", undefined, "mapping-grid");
      mapping.append(summary, hint, grid);
      row.append(heading, control, mapping);
      el("table-uploads").append(row);
      uploadStates[key] = { input, clear, retry, status, mapping, grid, selects: {}, inspecting: false, error: false, request: null, token: 0 };
      input.addEventListener("change", () => {
        invalidatePreview();
        inspectFile(key);
      });
      clear.addEventListener("click", () => {
        input.value = "";
        invalidatePreview();
        inspectFile(key);
      });
      retry.addEventListener("click", () => { invalidatePreview(); inspectFile(key); });
    }
  }

  async function inspectFile(key) {
    const state = uploadStates[key];
    const token = ++state.token;
    state.request?.abort();
    state.error = false;
    state.inspecting = false;
    state.selects = {};
    state.grid.replaceChildren();
    state.mapping.hidden = true;
    state.retry.hidden = true;
    state.status.className = "inspection-status";
    const file = state.input.files[0];
    if (!file) {
      state.status.textContent = "未上传，该表将为空。";
      syncControls();
      return;
    }
    state.inspecting = true;
    state.status.textContent = "正在读取文件表头…";
    const request = new AbortController();
    state.request = request;
    syncControls();
    try {
      const body = new FormData();
      body.append("file", file);
      const data = await api("/api/imports/inspect", { method: "POST", body, signal: request.signal });
      if (token !== state.token) return;
      if (!Array.isArray(data?.columns) || data.columns.some((column) => typeof column !== "string")) {
        throw new Error("表头响应不完整，请重新读取。");
      }
      const columns = [...new Set(data.columns)];
      for (const [canonical, title] of tables[key].fields) {
        const field = element("div", undefined, "field");
        const label = element("label");
        label.htmlFor = `map-${key}-${canonical}`;
        label.append(element("span", title), element("code", canonical));
        const select = element("select");
        select.id = label.htmlFor;
        select.append(option("", "不重命名 / 使用默认"));
        for (const column of columns) select.append(option(column, column));
        if (columns.includes(canonical)) select.value = canonical;
        select.addEventListener("change", invalidatePreview);
        state.selects[canonical] = select;
        field.append(label, select);
        state.grid.append(field);
      }
      state.status.textContent = `${file.name} · 已读取 ${columns.length} 列`;
      state.mapping.hidden = false;
      state.mapping.open = columns.some((column) => !tables[key].fields.some(([name]) => name === column));
    } catch (error) {
      if (token !== state.token || error.name === "AbortError") return;
      state.error = true;
      state.status.textContent = error.message;
      state.status.className = "inspection-status failed";
      state.retry.hidden = false;
    } finally {
      if (token === state.token) { state.inspecting = false; syncControls(); }
    }
  }

  function renderDocuments() {
    el("document-list").replaceChildren();
    for (const file of el("documents").files) {
      el("document-list").append(element("li", `${file.name} · ${(file.size / 1024).toFixed(1)} KB`));
    }
    syncControls();
  }

  function buildImportBody() {
    const body = new FormData();
    body.append("dataset_id", datasetId());
    body.append("source_kind", el("source-kind").value);
    const label = el("batch-label").value.trim();
    if (label) body.append("label", label);
    const mappings = {};
    for (const [key, state] of Object.entries(uploadStates)) {
      const file = state.input.files[0];
      if (!file) continue;
      body.append(key, file);
      const entries = Object.entries(state.selects).filter(([, select]) => select.value)
        .map(([canonical, select]) => [canonical, select.value]);
      if (new Set(entries.map(([, source]) => source)).size !== entries.length) {
        throw new Error(`${tables[key].title}：同一文件列不能对应多个字段，请检查字段对应。`);
      }
      if (entries.length) mappings[key] = Object.fromEntries(entries);
    }
    body.append("mappings", JSON.stringify(mappings));
    for (const file of el("documents").files) body.append("documents", file);
    return body;
  }

  function scrollTable(headers, rows, label, className = "") {
    const wrapper = element("div", undefined, "table-scroll");
    wrapper.tabIndex = 0;
    wrapper.setAttribute("role", "region");
    wrapper.setAttribute("aria-label", label);
    const table = element("table", undefined, className);
    const caption = element("caption", label, "sr-only");
    const head = element("thead");
    const headRow = element("tr");
    for (const title of headers) {
      const cell = element("th", title);
      cell.scope = "col";
      headRow.append(cell);
    }
    head.append(headRow);
    const tbody = element("tbody");
    for (const row of rows) tbody.append(row);
    table.append(caption, head, tbody);
    wrapper.append(table);
    return wrapper;
  }

  function cell(row, value, className) {
    const td = element("td");
    td.append(value instanceof Node ? value : element("div", value ?? "—", className));
    row.append(td);
    return td;
  }

  function sourceBadge(kind) {
    const tone = kind === "synthetic" ? "synthetic" : kind === "company_provided" ? "company" : "";
    return element("span", sourceName(kind), `source-badge ${tone}`);
  }

  function sourceCell(record, versionId) {
    const container = element("div", undefined, "cell-source");
    const page = Number.isInteger(record.page) && record.page > 0 ? record.page : null;
    const text = `${record.source_file || "未标注文件"}${page ? ` · 第${page}页` : ""}`;
    if (versionId && /^[a-f0-9]{64}$/.test(record.file_sha256 || "")) {
      const link = element("a", text);
      link.href = `/api/versions/${pathId(versionId)}/sources/${pathId(record.file_sha256)}${page ? `#page=${page}` : ""}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      container.append(link);
    } else {
      container.append(element("span", text));
    }
    container.append(sourceBadge(record.source_kind), element("span", categories[record.category] || record.category || "业务指引", "muted"));
    return container;
  }

  function renderPayload(container, payload, versionId) {
    container.replaceChildren();
    for (const [key, config] of Object.entries(tables)) {
      const records = Array.isArray(payload?.[config.payload]) ? payload[config.payload] : [];
      const section = element("div", undefined, "payload-section");
      const heading = element("div", undefined, "section-heading");
      heading.append(element("h3", tableNames[config.payload]), element("span", `${records.length} 条 · 最多预览前5条`, "muted"));
      section.append(heading);
      if (!records.length) {
        section.append(element("p", "此版本中该表为空。", "empty"));
      } else {
        const fields = key === "offerings"
          ? [["offering_id", "服务标识"], ["name", "名称"], ["vram_gib", "显存（GiB）"], ["max_gpu_count", "最大GPU张数"], ["region", "地域"], ["active", "状态"], ["source_kind", "来源"]]
          : key === "prices"
            ? [["price_id", "价格标识"], ["offering_id", "关联服务"], ["amount_cny", "单价（元）"], ["unit", "计价单位"], ["effective_from", "生效日期"], ["effective_to", "截止日期"], ["source_kind", "来源"]]
            : [["evidence_id", "资料标识"], ["section", "章节"], ["text", "正文"], ["source_file", "文件 / 页码 / 来源"]];
        const rows = records.slice(0, 5).map((record) => {
          const row = element("tr");
          for (const [field] of fields) {
            if (field === "source_file") cell(row, sourceCell(record, versionId));
            else if (field === "source_kind") cell(row, sourceBadge(record[field]));
            else if (field === "active") cell(row, record[field] === false ? "停用" : "在售");
            else cell(row, record[field], field.endsWith("_id") ? "cell-id" : "cell-text");
          }
          return row;
        });
        section.append(scrollTable(fields.map(([, title]) => title), rows, `${tableNames[config.payload]}前5条`));
      }
      container.append(section);
    }
    const background = (payload?.evidence || []).filter((record) =>
      record.source_kind === "company_provided" && record.category === "background");
    if (background.length) {
      const section = element("div", undefined, "background-sources");
      section.append(element("h3", `公司背景资料 · ${background.length} 条`),
        element("p", "以下为公司资料来源，独立于业务目录与价格来源。", "muted"));
      const list = element("ul", undefined, "source-list");
      for (const record of background.slice(0, 5)) {
        const item = element("li");
        item.append(sourceCell(record, versionId));
        const details = element("details");
        details.append(element("summary", record.section || "查看原文片段"), element("p", record.text, "source-excerpt"));
        item.append(details);
        list.append(item);
      }
      section.append(list);
      if (background.length > 5) section.append(element("p", "仅展示前5条背景资料。", "muted"));
      if (!versionId) section.append(element("p", "启用后，可在版本内容中打开原文件并定位页码。", "hint"));
      container.append(section);
    }
  }

  function renderPreview(report) {
    el("preview-empty").hidden = true;
    el("preview-results").hidden = false;
    el("validation-state").textContent = report.valid ? "校验通过 · 待启用" : "校验未通过";
    el("preview-batch").textContent = `${datasetId()} · ${el("batch-label").value.trim() || "导入版本"} · ${sourceName(el("source-kind").value)}`;
    el("preview-counts").replaceChildren();
    for (const key of ["offerings", "prices", "evidence"]) {
      const count = element("div", undefined, "count");
      count.append(element("strong", report.counts?.[key] ?? 0), element("span", tableNames[key]));
      el("preview-counts").append(count);
    }
    const warnings = Array.isArray(report.warnings) ? report.warnings : [];
    el("preview-warnings").hidden = !warnings.length;
    el("warning-list").replaceChildren(...warnings.map((message) => element("li", message)));
    const errors = Array.isArray(report.errors) ? report.errors : [];
    el("preview-errors").hidden = !errors.length;
    el("error-table").replaceChildren();
    if (errors.length) {
      const rows = errors.map((error) => {
        const row = element("tr");
        cell(row, tableNames[error.table] || error.table || "导入批次");
        cell(row, error.row || "整表");
        cell(row, error.message, "cell-text");
        return row;
      });
      el("error-table").append(scrollTable(["数据表 / 文件", "行号", "问题"], rows, "导入校验错误"));
    }
    renderPayload(el("preview-payload"), report.payload);
    el("preview-state").textContent = report.valid ? "预览已生成，尚未启用" : "请修正错误后重新预览";
  }

  async function previewImport(event) {
    event.preventDefault();
    if (el("preview-button").disabled || !el("import-form").reportValidity()) return;
    clearError();
    invalidatePreview();
    const currentRevision = revision;
    const request = new AbortController();
    previewRequest = request;
    previewPending = true;
    el("preview-state").textContent = "正在校验本批次…";
    syncControls();
    try {
      const body = buildImportBody();
      const report = await api("/api/imports/preview", { method: "POST", body, signal: request.signal });
      if (currentRevision !== revision) return;
      if (!report || typeof report.valid !== "boolean" || !report.preview_id || !report.payload) {
        throw new Error("预览响应不完整，请重新校验。");
      }
      preview = report;
      previewRevision = currentRevision;
      renderPreview(report);
    } catch (error) {
      if (currentRevision === revision && error.name !== "AbortError") {
        showError(error);
        el("preview-state").textContent = "预览未生成，请检查后重试";
      }
    } finally {
      if (previewRequest === request) {
        previewPending = false;
        previewRequest = null;
        syncControls();
      }
    }
  }

  function currentDataset() { return datasets.find((item) => item.dataset_id === datasetId()); }
  function syncDatasetSelection() {
    const active = currentDataset();
    el("dataset-select").value = active ? active.dataset_id : "";
    el("active-label").textContent = active ? `当前版本：${active.label || active.version_id} · ${sourceName(active.source_kind)}` : "新数据集 · 尚无启用版本";
  }

  function formatDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value || "—" : new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    }).format(date);
  }

  function closeVersion() {
    detailRequest += 1;
    el("version-detail").hidden = true;
    el("version-payload").replaceChildren();
  }

  function renderVersions() {
    el("versions-list").replaceChildren();
    if (!versions.length) return;
    const active = currentDataset()?.version_id;
    const rows = versions.map((version) => {
      const current = version.version_id === active;
      const row = element("tr", undefined, current ? "current" : "");
      const name = element("div", undefined, "version-name");
      name.append(element("strong", version.label || "未命名版本"), element("span", version.version_id, "cell-id"));
      cell(row, name);
      cell(row, sourceBadge(version.source_kind));
      cell(row, formatDate(version.created_at));
      cell(row, `${version.counts?.offerings ?? 0} / ${version.counts?.prices ?? 0} / ${version.counts?.evidence ?? 0}`);
      cell(row, current ? "当前启用" : "历史版本");
      const actions = element("div", undefined, "row-actions");
      const view = element("button", "查看内容", "small-button");
      view.type = "button";
      view.setAttribute("aria-label", `查看版本 ${version.label || version.version_id}`);
      view.addEventListener("click", () => viewVersion(version));
      const restore = element("button", current ? "当前版本" : "恢复此版", "small-button");
      restore.type = "button";
      restore.dataset.current = String(current);
      restore.setAttribute("aria-label", current ? "当前启用版本" : `恢复版本 ${version.label || version.version_id}`);
      restore.addEventListener("click", () => restoreVersion(version));
      actions.append(view, restore);
      cell(row, actions);
      return row;
    });
    el("versions-list").append(scrollTable(["版本名称 / 标识", "业务来源", "创建时间", "目录 / 价格 / 资料", "状态", "操作"], rows, "数据集版本记录", "version-table"));
    syncControls();
  }

  async function loadVersions() {
    const id = datasetId();
    const token = ++versionsRequest;
    displayedDataset = id;
    closeVersion();
    versions = [];
    el("versions-list").replaceChildren();
    el("versions-dataset").textContent = id || "尚未选择数据集";
    el("versions-state").hidden = false;
    if (!id || !currentDataset()) {
      versionsPending = false;
      el("versions-state").textContent = id ? "新数据集尚无版本，校验并启用批次后生成版本记录。" : "选择已有数据集后查看版本。";
      syncControls();
      return;
    }
    versionsPending = true;
    el("versions-state").textContent = "正在读取版本记录…";
    syncControls();
    try {
      const data = await api(`/api/datasets/${pathId(id)}/versions`);
      if (token !== versionsRequest || id !== datasetId()) return;
      if (!Array.isArray(data)) throw new Error("版本列表响应不完整，请刷新重试。");
      versions = data;
      el("versions-state").hidden = Boolean(versions.length);
      el("versions-state").textContent = "暂无版本记录。";
      renderVersions();
    } catch (error) {
      if (token === versionsRequest && id === datasetId()) {
        el("versions-state").textContent = `版本记录读取失败：${error.message}`;
      }
    } finally {
      if (token === versionsRequest) { versionsPending = false; syncControls(); }
    }
  }

  async function refreshDatasets() {
    refreshing = true;
    syncControls();
    try {
      const data = await api("/api/datasets");
      if (!Array.isArray(data)) throw new Error("数据集列表响应不完整，请刷新重试。");
      datasets = data;
      el("dataset-select").replaceChildren(option("", "新建数据集"));
      for (const item of datasets) {
        el("dataset-select").append(option(item.dataset_id, `${item.dataset_id} · ${item.label || sourceName(item.source_kind)}`));
      }
      syncDatasetSelection();
      await loadVersions();
    } finally {
      refreshing = false;
      syncControls();
    }
  }

  async function viewVersion(version) {
    const id = datasetId();
    const token = ++detailRequest;
    el("version-detail").hidden = false;
    el("version-detail-label").textContent = "正在读取版本内容…";
    el("version-payload").replaceChildren();
    try {
      const record = await api(`/api/datasets/${pathId(id)}/versions/${pathId(version.version_id)}`);
      if (token !== detailRequest || id !== datasetId()) return;
      if (!record?.payload) throw new Error("版本内容响应不完整。");
      el("version-detail-label").textContent = `${record.label || version.label || "未命名版本"} · ${sourceName(record.source_kind || version.source_kind)} · ${version.version_id}`;
      renderPayload(el("version-payload"), record.payload, version.version_id);
    } catch (error) {
      if (token === detailRequest && id === datasetId()) {
        el("version-detail-label").textContent = `版本内容读取失败：${error.message}`;
      }
    }
  }

  async function updateVersion(action, successText) {
    if (mutationPending) return;
    mutationPending = true;
    clearError();
    syncControls();
    let updated = false;
    try {
      await action();
      updated = true;
      invalidatePreview();
      setNotice(successText);
      await refreshDatasets();
    } catch (error) {
      if (updated) {
        setNotice(`${successText} 版本列表刷新失败，请点击“刷新版本”。`);
      }
      showError(error);
    } finally {
      mutationPending = false;
      syncControls();
    }
  }

  async function activatePreview() {
    if (el("activate-button").disabled || !preview || previewRevision !== revision) return;
    const id = preview.preview_id;
    await updateVersion(() => api(`/api/imports/${pathId(id)}/activate`, jsonPost({})),
      `数据集 ${datasetId()} 已启用本批次。`);
  }

  async function restoreVersion(version) {
    if (mutationPending || refreshing || versionsPending || version.version_id === currentDataset()?.version_id) return;
    const id = datasetId();
    if (!id || id !== displayedDataset) return;
    await updateVersion(() => api(`/api/datasets/${pathId(id)}/restore`, jsonPost({ version_id: version.version_id })),
      `数据集 ${id} 已恢复到 ${version.label || version.version_id}。`);
  }

  buildUploads();
  el("import-form").addEventListener("submit", previewImport);
  el("activate-button").addEventListener("click", activatePreview);
  el("close-version").addEventListener("click", closeVersion);
  el("dataset-select").addEventListener("change", () => {
    invalidatePreview();
    el("dataset-id").value = el("dataset-select").value;
    const selected = currentDataset();
    if (selected) el("source-kind").value = selected.source_kind;
    syncDatasetSelection();
    loadVersions();
  });
  el("dataset-id").addEventListener("input", () => {
    invalidatePreview();
    syncDatasetSelection();
    loadVersions();
  });
  el("dataset-id").addEventListener("change", () => {
    const selected = currentDataset();
    if (selected && el("source-kind").value !== selected.source_kind) {
      el("source-kind").value = selected.source_kind;
      invalidatePreview();
    }
  });
  el("source-kind").addEventListener("change", invalidatePreview);
  el("batch-label").addEventListener("input", invalidatePreview);
  el("documents").addEventListener("change", () => { invalidatePreview(); renderDocuments(); });
  el("clear-documents").addEventListener("click", () => {
    el("documents").value = "";
    invalidatePreview();
    renderDocuments();
  });
  el("refresh").addEventListener("click", async () => {
    clearError();
    try { await refreshDatasets(); setNotice("版本记录已刷新。"); }
    catch (error) { showError(error); }
  });
  refreshDatasets().then(() => setNotice("数据集已读取，导入内容需预览通过后手动启用。"))
    .catch((error) => { setNotice("数据集读取失败，可刷新重试；新批次仍可填写。"); showError(error); });
})();
