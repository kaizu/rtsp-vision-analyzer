const state = {
  config: null,
  refs: [],
  metrics: [],
  ws: null,
  chart: null,
  roiDraft: null,
  roiDirty: false,
};

const COLORS = ["#a13d2d", "#20595d", "#c58f2b", "#7b4f9f", "#2f6f3b", "#6b7280"];
const CHART_WINDOW_SECONDS = 600;
const Y_AXIS_PADDING_RATIO = 0.1;
const Y_AXIS_MIN_SPAN = 0.05;

const els = {
  preview: document.getElementById("preview"),
  canvas: document.getElementById("roi-canvas"),
  roiReadout: document.getElementById("roi-readout"),
  saveRoiBtn: document.getElementById("save-roi-btn"),
  cameraSelect: document.getElementById("camera-select"),
  activateCameraBtn: document.getElementById("activate-camera-btn"),
  deleteCameraBtn: document.getElementById("delete-camera-btn"),
  addCameraBtn: document.getElementById("add-camera-btn"),
  cameraNameInput: document.getElementById("camera-name-input"),
  cameraUrlInput: document.getElementById("camera-url-input"),
  currentStateName: document.getElementById("current-state-name"),
  captureReferenceBtn: document.getElementById("capture-reference-btn"),
  uploadStateName: document.getElementById("upload-state-name"),
  uploadFile: document.getElementById("upload-file"),
  uploadReferenceBtn: document.getElementById("upload-reference-btn"),
  referenceList: document.getElementById("reference-list"),
  chart: document.getElementById("chart"),
  chartStatus: document.getElementById("chart-status"),
  cameraName: document.getElementById("camera-name"),
  cameraUrl: document.getElementById("camera-url"),
  analysisRate: document.getElementById("analysis-rate"),
  historyWindow: document.getElementById("history-window"),
};

let drag = null;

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

function setStatus(message) {
  els.chartStatus.textContent = message;
}

function activeCameraId() {
  return state.config?.active_camera_id ?? null;
}

function activeCamera() {
  const cameraId = activeCameraId();
  if (!cameraId) {
    return null;
  }
  return state.config?.cameras?.[cameraId] || null;
}

function hasActiveCamera() {
  return activeCamera() !== null;
}

function isCurrentCameraMetric(item) {
  const cameraId = activeCameraId();
  if (!cameraId) {
    return false;
  }
  return item?.camera_id === undefined || item?.camera_id === cameraId;
}

function naturalToCanvas(roi) {
  const rect = els.preview.getBoundingClientRect();
  const naturalWidth = els.preview.naturalWidth || rect.width || 1;
  const naturalHeight = els.preview.naturalHeight || rect.height || 1;
  return {
    x: (roi.x / naturalWidth) * rect.width,
    y: (roi.y / naturalHeight) * rect.height,
    width: (roi.width / naturalWidth) * rect.width,
    height: (roi.height / naturalHeight) * rect.height,
  };
}

function clientToNatural(clientX, clientY) {
  const rect = els.canvas.getBoundingClientRect();
  const naturalWidth = els.preview.naturalWidth || rect.width || 1;
  const naturalHeight = els.preview.naturalHeight || rect.height || 1;
  return {
    x: Math.round(((clientX - rect.left) / rect.width) * naturalWidth),
    y: Math.round(((clientY - rect.top) / rect.height) * naturalHeight),
  };
}

function normalizeRoi(start, end) {
  const x = Math.min(start.x, end.x);
  const y = Math.min(start.y, end.y);
  return {
    x,
    y,
    width: Math.max(1, Math.abs(end.x - start.x)),
    height: Math.max(1, Math.abs(end.y - start.y)),
  };
}

function resizeCanvas() {
  const rect = els.preview.getBoundingClientRect();
  els.canvas.width = Math.max(1, Math.round(rect.width));
  els.canvas.height = Math.max(1, Math.round(rect.height));
  drawRoi();
}

function drawRoi() {
  const ctx = els.canvas.getContext("2d");
  ctx.clearRect(0, 0, els.canvas.width, els.canvas.height);

  const roi = state.roiDirty ? state.roiDraft : activeCamera()?.analysis?.roi;
  if (!roi) {
    els.roiReadout.textContent = "ROI: -";
    return;
  }

  const canvasRoi = naturalToCanvas(roi);
  ctx.fillStyle = "rgba(161, 61, 45, 0.14)";
  ctx.strokeStyle = state.roiDirty ? "#20595d" : "#a13d2d";
  ctx.lineWidth = 3;
  ctx.fillRect(canvasRoi.x, canvasRoi.y, canvasRoi.width, canvasRoi.height);
  ctx.strokeRect(canvasRoi.x, canvasRoi.y, canvasRoi.width, canvasRoi.height);
  els.roiReadout.textContent = `ROI: x=${roi.x}, y=${roi.y}, width=${roi.width}, height=${roi.height}`;
}

function renderCameraSelect() {
  const activeId = activeCameraId();
  const cameras = state.config?.cameras || {};
  els.cameraSelect.innerHTML = "";

  const cameraIds = Object.keys(cameras).sort();
  if (!cameraIds.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No RTSP servers configured";
    els.cameraSelect.appendChild(option);
    els.cameraSelect.disabled = true;
    els.activateCameraBtn.disabled = true;
    els.deleteCameraBtn.disabled = true;
    return;
  }

  cameraIds.forEach((cameraId) => {
    const option = document.createElement("option");
    option.value = cameraId;
    option.textContent = cameras[cameraId].name;
    option.selected = cameraId === activeId;
    els.cameraSelect.appendChild(option);
  });

  els.cameraSelect.disabled = false;
  els.activateCameraBtn.disabled = false;
  els.deleteCameraBtn.disabled = false;
}

async function loadConfig() {
  state.config = await fetchJSON("/api/config");
  renderCameraSelect();
  const camera = activeCamera();
  els.cameraName.textContent = camera?.name || "-";
  els.cameraUrl.textContent = camera?.url || "-";
  els.analysisRate.textContent = camera ? `${camera.analysis.rate_hz.toFixed(1)} Hz` : "-";
  els.historyWindow.textContent = `${state.config.history.seconds} sec`;
  drawRoi();
}

async function loadReferences() {
  const payload = await fetchJSON("/api/references");
  state.refs = payload.states;
  renderReferences();
  rebuildChart();
}

async function loadHistory() {
  const payload = await fetchJSON("/api/history");
  state.metrics = (payload.items || []).filter((item) => isCurrentCameraMetric(item));
  pruneMetrics();
  rebuildChart();
  refreshChart();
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

function knownStateNames() {
  const names = new Set(state.refs);

  Object.keys(activeCamera()?.states || {}).forEach((name) => names.add(name));

  state.metrics.forEach((item) => {
    Object.keys(item.probs || {}).forEach((name) => names.add(name));
    Object.keys(item.scores || {}).forEach((name) => names.add(name));
  });

  return Array.from(names).sort();
}

function chartSeriesNames() {
  return [...knownStateNames(), "p_none"];
}

function yScaleRange(self) {
  if (!self || !self.data || self.data.length <= 1) {
    return [0, 1];
  }

  let min = Infinity;
  let max = -Infinity;

  for (let seriesIndex = 1; seriesIndex < self.series.length; seriesIndex += 1) {
    const series = self.series[seriesIndex];
    if (series.show === false) {
      continue;
    }

    const values = self.data[seriesIndex] || [];
    for (const value of values) {
      if (value == null || Number.isNaN(value)) {
        continue;
      }
      min = Math.min(min, value);
      max = Math.max(max, value);
    }
  }

  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    return [0, 1];
  }

  if (min === max) {
    const halfSpan = Y_AXIS_MIN_SPAN / 2;
    return [
      Math.max(0, min - halfSpan),
      Math.min(1, max + halfSpan),
    ];
  }

  const span = Math.max(max - min, Y_AXIS_MIN_SPAN);
  const padding = span * Y_AXIS_PADDING_RATIO;
  return [
    Math.max(0, min - padding),
    Math.min(1, max + padding),
  ];
}

function rebuildChart() {
  if (!window.uPlot || !state.config) {
    return;
  }

  if (state.chart) {
    state.chart.destroy();
    state.chart = null;
  }

  const names = chartSeriesNames();
  const series = [
    { label: "time" },
    ...names.map((name, index) => ({
      label: name,
      stroke: COLORS[index % COLORS.length],
      width: 2,
      spanGaps: true,
    })),
  ];

  state.chart = new uPlot(
    {
      width: Math.max(680, els.chart.clientWidth || 680),
      height: 340,
      scales: {
        x: {
          time: true,
          range: () => chartTimeRange(),
        },
        y: {
          auto: false,
          range: (self) => yScaleRange(self),
        },
      },
      axes: [
        { stroke: "#4b5563" },
        { stroke: "#4b5563", values: (_u, values) => values.map((v) => v.toFixed(2)) },
      ],
      series,
      legend: { show: true },
      hooks: {
        ready: [
          (u) => {
            const legend = u.root.querySelector(".u-legend");
            if (!legend) {
              return;
            }

            legend.querySelectorAll(".u-series").forEach((row, rowIndex) => {
              const seriesIndex = rowIndex + 1;
              row.style.cursor = "pointer";
              row.addEventListener("click", () => {
                const targetSeries = u.series[seriesIndex];
                const isShown = targetSeries.show !== false;
                u.setSeries(seriesIndex, { show: !isShown });
                u.redraw();
              });
            });
          },
        ],
        setSeries: [
          (u) => {
            u.setScale("y", yScaleRange(u));
          },
        ],
      },
    },
    buildChartData(),
    els.chart
  );
}

function buildChartData() {
  const names = chartSeriesNames();
  const xs = [];
  const ys = names.map(() => []);
  for (const item of state.metrics) {
    xs.push(item.ts * 1000);
    names.forEach((name, index) => {
      if (name === "p_none") {
        ys[index].push(item.p_none ?? null);
      } else {
        ys[index].push(item.probs?.[name] ?? null);
      }
    });
  }
  return [xs, ...ys];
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
  setStatus(
    state.metrics.length
      ? `Latest update: ${new Date(state.metrics[state.metrics.length - 1].ts * 1000).toLocaleTimeString()}`
      : "Waiting for data"
  );
}

function renderReferences() {
  els.referenceList.innerHTML = "";

  if (!state.refs.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = hasActiveCamera()
      ? "No reference images have been registered yet."
      : "Add and activate an RTSP server first.";
    els.referenceList.appendChild(empty);
    return;
  }

  for (const name of state.refs) {
    const calibration = activeCamera()?.states?.[name] || { threshold: 0.85, temperature: 0.05 };
    const card = document.createElement("article");
    card.className = "reference-card";
    card.innerHTML = `
      <img src="/api/references/${encodeURIComponent(name)}/image?ts=${Date.now()}" alt="${name}" />
      <div class="reference-meta">
        <div class="row">
          <h3>${name}</h3>
          <button class="danger" data-action="delete" data-state="${name}">Delete</button>
        </div>
        <div class="slider-row">
          <span>threshold</span>
          <input type="range" min="0" max="1" step="0.01" value="${calibration.threshold}" data-field="threshold" data-state="${name}" />
          <strong>${Number(calibration.threshold).toFixed(2)}</strong>
        </div>
        <div class="slider-row">
          <span>temperature</span>
          <input type="range" min="0.01" max="0.3" step="0.005" value="${calibration.temperature}" data-field="temperature" data-state="${name}" />
          <strong>${Number(calibration.temperature).toFixed(3)}</strong>
        </div>
      </div>
    `;
    els.referenceList.appendChild(card);
  }

  els.referenceList.querySelectorAll('button[data-action="delete"]').forEach((button) => {
    button.addEventListener("click", async () => {
      await fetchJSON(`/api/references/${encodeURIComponent(button.dataset.state)}`, { method: "DELETE" });
      await refreshAppState();
    });
  });

  els.referenceList.querySelectorAll('input[type="range"]').forEach((input) => {
    input.addEventListener("input", () => {
      input.nextElementSibling.textContent = Number(input.value).toFixed(input.dataset.field === "threshold" ? 2 : 3);
    });
    input.addEventListener("change", async () => {
      const cameraId = activeCameraId();
      const stateName = input.dataset.state;
      const field = input.dataset.field;
      const numeric = Number(input.value);
      if (!cameraId) {
        return;
      }
      const current = activeCamera()?.states?.[stateName] || { threshold: 0.85, temperature: 0.05 };
      const patch = {
        cameras: {
          [cameraId]: {
            states: {
              [stateName]: {
                threshold: field === "threshold" ? numeric : current.threshold,
                temperature: field === "temperature" ? numeric : current.temperature,
              },
            },
          },
        },
      };
      state.config = await fetchJSON("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      renderCameraSelect();
      rebuildChart();
      renderReferences();
    });
  });
}

async function refreshAppState() {
  await loadConfig();
  await loadReferences();
  await loadHistory();
}

async function saveRoi() {
  const cameraId = activeCameraId();
  if (!state.roiDraft || !cameraId) {
    return;
  }
  state.config = await fetchJSON("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      cameras: {
        [cameraId]: {
          analysis: { roi: state.roiDraft },
        },
      },
    }),
  });
  state.roiDirty = false;
  state.roiDraft = null;
  renderCameraSelect();
  drawRoi();
}

function setupRoiEditor() {
  els.canvas.addEventListener("mousedown", (event) => {
    drag = { start: clientToNatural(event.clientX, event.clientY) };
  });

  window.addEventListener("mousemove", (event) => {
    if (!drag) {
      return;
    }
    const current = clientToNatural(event.clientX, event.clientY);
    state.roiDraft = normalizeRoi(drag.start, current);
    state.roiDirty = true;
    drawRoi();
  });

  window.addEventListener("mouseup", (event) => {
    if (!drag) {
      return;
    }
    const end = clientToNatural(event.clientX, event.clientY);
    state.roiDraft = normalizeRoi(drag.start, end);
    state.roiDirty = true;
    drag = null;
    drawRoi();
  });

  els.saveRoiBtn.addEventListener("click", saveRoi);
  els.preview.addEventListener("load", resizeCanvas);
  window.addEventListener("resize", () => {
    resizeCanvas();
    rebuildChart();
    refreshChart();
  });
}

function setupCameraActions() {
  els.activateCameraBtn.addEventListener("click", async () => {
    const cameraId = els.cameraSelect.value;
    if (!cameraId || cameraId === activeCameraId()) {
      return;
    }
    state.metrics = [];
    state.refs = [];
    await fetchJSON(`/api/cameras/${encodeURIComponent(cameraId)}/activate`, {
      method: "POST",
    });
    await refreshAppState();
  });

  els.deleteCameraBtn.addEventListener("click", async () => {
    const cameraId = els.cameraSelect.value;
    const camera = state.config?.cameras?.[cameraId];
    if (!cameraId || !camera) {
      return;
    }
    const confirmed = window.confirm(`Delete RTSP server "${camera.name}" and all its references?`);
    if (!confirmed) {
      return;
    }
    state.metrics = [];
    state.refs = [];
    await fetchJSON(`/api/cameras/${encodeURIComponent(cameraId)}`, {
      method: "DELETE",
    });
    await refreshAppState();
  });

  els.addCameraBtn.addEventListener("click", async () => {
    const name = els.cameraNameInput.value.trim();
    const url = els.cameraUrlInput.value.trim();
    if (!name || !url) {
      alert("Enter both a camera name and an RTSP URL.");
      return;
    }
    await fetchJSON("/api/cameras", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, url }),
    });
    els.cameraNameInput.value = "";
    els.cameraUrlInput.value = "";
    await refreshAppState();
  });
}

function setupReferenceActions() {
  els.captureReferenceBtn.addEventListener("click", async () => {
    if (!hasActiveCamera()) {
      alert("Add and activate an RTSP server first.");
      return;
    }
    const name = els.currentStateName.value.trim();
    if (!name) {
      alert("Enter a state name.");
      return;
    }
    await fetchJSON(`/api/references/${encodeURIComponent(name)}?mode=current`, { method: "POST" });
    els.currentStateName.value = "";
    await refreshAppState();
  });

  els.uploadReferenceBtn.addEventListener("click", async () => {
    if (!hasActiveCamera()) {
      alert("Add and activate an RTSP server first.");
      return;
    }
    const name = els.uploadStateName.value.trim();
    const file = els.uploadFile.files[0];
    if (!name || !file) {
      alert("Select both a state name and an image file.");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    await fetchJSON(`/api/references/${encodeURIComponent(name)}?mode=upload`, {
      method: "POST",
      body,
    });
    els.uploadStateName.value = "";
    els.uploadFile.value = "";
    await refreshAppState();
  });
}

function connectWebSocket() {
  if (state.ws) {
    state.ws.close();
  }
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  state.ws = new WebSocket(`${protocol}//${window.location.host}/ws/metrics`);
  state.ws.onmessage = (event) => {
    const item = JSON.parse(event.data);
    if (!isCurrentCameraMetric(item)) {
      return;
    }
    state.metrics.push(item);
    pruneMetrics();
    refreshChart();
  };
  state.ws.onclose = () => {
    window.setTimeout(connectWebSocket, 1000);
  };
}

async function boot() {
  setupRoiEditor();
  setupCameraActions();
  setupReferenceActions();
  await refreshAppState();
  resizeCanvas();
  connectWebSocket();
}

boot().catch((error) => {
  console.error(error);
  setStatus(`Error: ${error.message}`);
});
