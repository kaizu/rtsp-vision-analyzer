const CAMERA_ID = "camera_1";
const CHART_WINDOW_SECONDS = 600;
const Y_AXIS_PADDING = 1;
const TEMPLATE_COLORS = [
  "#1d8f6a",
  "#c56a2d",
  "#3057b2",
  "#8e3fd1",
  "#b23a48",
  "#5f6c76",
];

const state = {
  config: null,
  metrics: [],
  ws: null,
  chart: null,
  selectionMode: "roi",
  selectionDraft: null,
  selectionDirty: false,
  detections: [],
  hits: [],
  templates: [],
  overlayMode: "all_hits",
};

const els = {
  preview: document.getElementById("preview"),
  roiCanvas: document.getElementById("roi-canvas"),
  overlayCanvas: document.getElementById("overlay-canvas"),
  selectionReadout: document.getElementById("selection-readout"),
  selectRoiBtn: document.getElementById("select-roi-btn"),
  saveRoiBtn: document.getElementById("save-roi-btn"),
  selectTemplateBtn: document.getElementById("select-template-btn"),
  saveTemplateBtn: document.getElementById("save-template-btn"),
  uploadFile: document.getElementById("upload-file"),
  uploadTemplateBtn: document.getElementById("upload-template-btn"),
  matchThreshold: document.getElementById("match-threshold"),
  matchThresholdValue: document.getElementById("match-threshold-value"),
  showCountedBtn: document.getElementById("show-counted-btn"),
  showAllHitsBtn: document.getElementById("show-all-hits-btn"),
  templateBanner: document.getElementById("template-banner"),
  templateList: document.getElementById("template-list"),
  chart: document.getElementById("chart"),
  chartStatus: document.getElementById("chart-status"),
  cameraId: document.getElementById("camera-id"),
  cameraUrl: document.getElementById("camera-url"),
  analysisRate: document.getElementById("analysis-rate"),
  historyWindow: document.getElementById("history-window"),
};

let drag = null;

function cameraApi(path) {
  return `/api/cameras/${encodeURIComponent(CAMERA_ID)}${path}`;
}

async function fetchJSON(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const detail = await safeDetail(response);
    throw new Error(detail || `${response.status} ${response.statusText}`);
  }
  return response.json();
}

async function safeDetail(response) {
  try {
    const payload = await response.json();
    return payload.detail || JSON.stringify(payload);
  } catch {
    return await response.text();
  }
}

function currentRoi() {
  return state.config?.analysis?.roi || null;
}

function effectiveSelection() {
  if (state.selectionDirty && state.selectionDraft) {
    return state.selectionDraft;
  }
  if (state.selectionMode === "roi") {
    return currentRoi();
  }
  return null;
}

function naturalToCanvas(rect) {
  const bounds = els.preview.getBoundingClientRect();
  const naturalWidth = els.preview.naturalWidth || bounds.width || 1;
  const naturalHeight = els.preview.naturalHeight || bounds.height || 1;
  return {
    x: (rect.x / naturalWidth) * bounds.width,
    y: (rect.y / naturalHeight) * bounds.height,
    width: (rect.width / naturalWidth) * bounds.width,
    height: (rect.height / naturalHeight) * bounds.height,
  };
}

function clientToNatural(clientX, clientY) {
  const bounds = els.roiCanvas.getBoundingClientRect();
  const naturalWidth = els.preview.naturalWidth || bounds.width || 1;
  const naturalHeight = els.preview.naturalHeight || bounds.height || 1;
  return {
    x: Math.round(((clientX - bounds.left) / bounds.width) * naturalWidth),
    y: Math.round(((clientY - bounds.top) / bounds.height) * naturalHeight),
  };
}

function normalizeRect(start, end) {
  const x = Math.min(start.x, end.x);
  const y = Math.min(start.y, end.y);
  return {
    x,
    y,
    width: Math.max(1, Math.abs(end.x - start.x)),
    height: Math.max(1, Math.abs(end.y - start.y)),
  };
}

function resizeCanvases() {
  const bounds = els.preview.getBoundingClientRect();
  const width = Math.max(1, Math.round(bounds.width));
  const height = Math.max(1, Math.round(bounds.height));
  els.roiCanvas.width = width;
  els.roiCanvas.height = height;
  els.overlayCanvas.width = width;
  els.overlayCanvas.height = height;
  drawSelection();
  drawHits();
}

function drawSelection() {
  const ctx = els.roiCanvas.getContext("2d");
  ctx.clearRect(0, 0, els.roiCanvas.width, els.roiCanvas.height);

  const rect = effectiveSelection();
  if (!rect) {
    els.selectionReadout.textContent = "Selection: -";
    return;
  }

  const canvasRect = naturalToCanvas(rect);
  const isTemplateMode = state.selectionMode === "template";
  ctx.fillStyle = isTemplateMode ? "rgba(196, 113, 57, 0.18)" : "rgba(35, 89, 90, 0.18)";
  ctx.strokeStyle = isTemplateMode ? "#bb6c3f" : "#23595a";
  ctx.lineWidth = 3;
  ctx.fillRect(canvasRect.x, canvasRect.y, canvasRect.width, canvasRect.height);
  ctx.strokeRect(canvasRect.x, canvasRect.y, canvasRect.width, canvasRect.height);

  const label = isTemplateMode ? "Template" : "ROI";
  const suffix = state.selectionDirty ? " (unsaved)" : "";
  els.selectionReadout.textContent =
    `${label}: x=${rect.x}, y=${rect.y}, width=${rect.width}, height=${rect.height}${suffix}`;
}

function colorForTemplate(templateId) {
  const index = state.templates.indexOf(templateId);
  const normalizedIndex = index >= 0 ? index : 0;
  return TEMPLATE_COLORS[normalizedIndex % TEMPLATE_COLORS.length];
}

function drawHits() {
  const ctx = els.overlayCanvas.getContext("2d");
  ctx.clearRect(0, 0, els.overlayCanvas.width, els.overlayCanvas.height);

  ctx.lineWidth = 2;
  if (state.overlayMode === "counted") {
    ctx.strokeStyle = "#8fd14a";
    for (const detection of state.detections) {
      const canvasRect = naturalToCanvas({
        x: detection.x,
        y: detection.y,
        width: detection.w,
        height: detection.h,
      });
      ctx.strokeRect(canvasRect.x, canvasRect.y, canvasRect.width, canvasRect.height);
    }
    return;
  }

  for (const hit of state.hits) {
    const canvasRect = naturalToCanvas({
      x: hit.x,
      y: hit.y,
      width: hit.w,
      height: hit.h,
    });
    ctx.strokeStyle = colorForTemplate(hit.template_id);
    ctx.strokeRect(canvasRect.x, canvasRect.y, canvasRect.width, canvasRect.height);
  }
}

function syncOverlayModeButtons() {
  els.showCountedBtn.classList.toggle("active", state.overlayMode === "counted");
  els.showAllHitsBtn.classList.toggle("active", state.overlayMode === "all_hits");
}

async function loadConfig() {
  state.config = await fetchJSON(cameraApi("/config"));
  els.cameraId.textContent = CAMERA_ID;
  els.cameraUrl.textContent = state.config.camera.url;
  els.analysisRate.textContent = `${state.config.analysis.rate_hz.toFixed(1)} Hz`;
  els.historyWindow.textContent = `${state.config.history.seconds} sec`;
  els.matchThreshold.value = String(state.config.analysis.match_threshold);
  els.matchThresholdValue.textContent = Number(state.config.analysis.match_threshold).toFixed(2);
  drawSelection();
}

async function loadHistory() {
  const payload = await fetchJSON(cameraApi("/history"));
  state.metrics = payload.items || [];
  pruneMetrics();
  rebuildChart();
  refreshChart();
}

function renderTemplates() {
  els.templateList.innerHTML = "";

  if (!state.templates.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No templates have been registered yet.";
    els.templateList.appendChild(empty);
    els.templateBanner.classList.remove("hidden");
    return;
  }

  els.templateBanner.classList.add("hidden");

  state.templates.forEach((templateId) => {
    const card = document.createElement("article");
    card.className = "template-card";
    card.innerHTML = `
      <img src="${cameraApi(`/templates/${encodeURIComponent(templateId)}/image`)}?ts=${Date.now()}" alt="${templateId}" />
      <div class="template-card-body">
        <div class="template-card-head">
          <strong>${templateId}</strong>
        </div>
        <div class="row">
          <button class="danger" data-action="delete" data-template-id="${templateId}">Delete</button>
        </div>
      </div>
    `;
    els.templateList.appendChild(card);
  });

  els.templateList.querySelectorAll("button[data-action='delete']").forEach((button) => {
    button.addEventListener("click", async () => {
      const templateId = button.dataset.templateId;
      const confirmed = window.confirm(`Delete template "${templateId}"?`);
      if (!confirmed) {
        return;
      }
      await fetchJSON(cameraApi(`/templates/${encodeURIComponent(templateId)}`), {
        method: "DELETE",
      });
      await refreshTemplates();
    });
  });
}

async function refreshTemplates() {
  const payload = await fetchJSON(cameraApi("/templates"));
  state.templates = payload.templates || [];
  if (!state.templates.length) {
    state.detections = [];
    state.hits = [];
    drawHits();
  }
  renderTemplates();
}

function pruneMetrics() {
  const latestTs = state.metrics.length
    ? state.metrics[state.metrics.length - 1].ts
    : Date.now() / 1000;
  const minTs = latestTs - CHART_WINDOW_SECONDS;
  state.metrics = state.metrics.filter((item) => item.ts >= minTs);
}

function chartTimeRange() {
  const latestTs = state.metrics.length
    ? state.metrics[state.metrics.length - 1].ts
    : Date.now() / 1000;
  return [(latestTs - CHART_WINDOW_SECONDS) * 1000, latestTs * 1000];
}

function yScaleRange(self) {
  const values = self?.data?.[1] || [];
  const finite = values.filter((value) => value != null && !Number.isNaN(value));
  if (!finite.length) {
    return [0, 1];
  }
  const min = Math.min(...finite);
  const max = Math.max(...finite);
  return [Math.max(0, min - Y_AXIS_PADDING), max + Y_AXIS_PADDING];
}

function buildChartData() {
  return [
    state.metrics.map((item) => item.ts * 1000),
    state.metrics.map((item) => item.count),
  ];
}

function rebuildChart() {
  if (!window.uPlot) {
    return;
  }
  if (state.chart) {
    state.chart.destroy();
    state.chart = null;
  }

  state.chart = new uPlot(
    {
      width: Math.max(680, els.chart.clientWidth || 680),
      height: 340,
      scales: {
        x: { time: true, range: () => chartTimeRange() },
        y: { auto: false, range: (self) => yScaleRange(self) },
      },
      axes: [
        { stroke: "#4b5563" },
        { stroke: "#4b5563" },
      ],
      series: [
        { label: "time" },
        { label: "count", stroke: "#23595a", width: 2, spanGaps: true },
      ],
    },
    buildChartData(),
    els.chart
  );
}

function refreshChart() {
  if (!state.chart) {
    rebuildChart();
  }
  if (state.chart) {
    state.chart.setData(buildChartData());
    state.chart.setScale("x", chartTimeRange());
    state.chart.setScale("y", yScaleRange(state.chart));
  }
  els.chartStatus.textContent = state.metrics.length
    ? `Latest count: ${state.metrics[state.metrics.length - 1].count}`
    : "Waiting for data";
}

async function saveRoi() {
  if (!state.selectionDraft) {
    return;
  }
  state.config = await fetchJSON(cameraApi("/config"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ analysis: { roi: state.selectionDraft } }),
  });
  state.selectionDirty = false;
  state.selectionDraft = null;
  drawSelection();
}

async function saveTemplateSelection() {
  if (!state.selectionDraft) {
    return;
  }
  await fetchJSON(`${cameraApi("/template")}?mode=current`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state.selectionDraft),
  });
  state.selectionDirty = false;
  state.selectionDraft = null;
  await refreshTemplates();
  drawSelection();
}

function connectWebSocket() {
  if (state.ws) {
    state.ws.close();
  }
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  state.ws = new WebSocket(
    `${protocol}//${window.location.host}/api/cameras/${encodeURIComponent(CAMERA_ID)}/ws/metrics`
  );
  state.ws.onmessage = (event) => {
    const payload = JSON.parse(event.data);
    state.detections = payload.detections || [];
    state.hits = payload.hits || [];
    drawHits();
    state.metrics.push({ ts: payload.ts, count: payload.count });
    pruneMetrics();
    refreshChart();
  };
  state.ws.onclose = () => {
    window.setTimeout(connectWebSocket, 1000);
  };
}

function setupSelectionEditor() {
  els.roiCanvas.addEventListener("mousedown", (event) => {
    drag = { start: clientToNatural(event.clientX, event.clientY) };
  });

  window.addEventListener("mousemove", (event) => {
    if (!drag) {
      return;
    }
    state.selectionDraft = normalizeRect(
      drag.start,
      clientToNatural(event.clientX, event.clientY)
    );
    state.selectionDirty = true;
    drawSelection();
  });

  window.addEventListener("mouseup", (event) => {
    if (!drag) {
      return;
    }
    state.selectionDraft = normalizeRect(
      drag.start,
      clientToNatural(event.clientX, event.clientY)
    );
    state.selectionDirty = true;
    drag = null;
    drawSelection();
  });

  els.selectRoiBtn.addEventListener("click", () => {
    state.selectionMode = "roi";
    state.selectionDirty = false;
    state.selectionDraft = null;
    drawSelection();
  });

  els.selectTemplateBtn.addEventListener("click", () => {
    state.selectionMode = "template";
    state.selectionDirty = false;
    state.selectionDraft = null;
    drawSelection();
  });

  els.saveRoiBtn.addEventListener("click", saveRoi);
  els.saveTemplateBtn.addEventListener("click", saveTemplateSelection);
  els.preview.addEventListener("load", resizeCanvases);
  window.addEventListener("resize", () => {
    resizeCanvases();
    rebuildChart();
    refreshChart();
  });
}

function setupTemplateActions() {
  els.uploadTemplateBtn.addEventListener("click", async () => {
    const file = els.uploadFile.files[0];
    if (!file) {
      alert("Select an image file first.");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    await fetchJSON(`${cameraApi("/template")}?mode=upload`, {
      method: "POST",
      body,
    });
    els.uploadFile.value = "";
    await refreshTemplates();
  });
}

function setupDetectionSettings() {
  els.matchThreshold.addEventListener("input", () => {
    els.matchThresholdValue.textContent = Number(els.matchThreshold.value).toFixed(2);
  });

  els.matchThreshold.addEventListener("change", async () => {
    const value = Number(els.matchThreshold.value);
    state.config = await fetchJSON(cameraApi("/config"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ analysis: { match_threshold: value } }),
    });
    els.matchThreshold.value = String(state.config.analysis.match_threshold);
    els.matchThresholdValue.textContent = Number(state.config.analysis.match_threshold).toFixed(2);
  });

  els.showCountedBtn.addEventListener("click", () => {
    state.overlayMode = "counted";
    syncOverlayModeButtons();
    drawHits();
  });

  els.showAllHitsBtn.addEventListener("click", () => {
    state.overlayMode = "all_hits";
    syncOverlayModeButtons();
    drawHits();
  });
}

async function boot() {
  els.preview.src = cameraApi("/preview.mjpg");
  setupSelectionEditor();
  setupTemplateActions();
  setupDetectionSettings();
  await loadConfig();
  await loadHistory();
  await refreshTemplates();
  syncOverlayModeButtons();
  resizeCanvases();
  connectWebSocket();
}

boot().catch((error) => {
  console.error(error);
  els.chartStatus.textContent = `Error: ${error.message}`;
});
