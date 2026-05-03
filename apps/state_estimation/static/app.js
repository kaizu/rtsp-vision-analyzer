const state = {
  config: null,
  refs: [],
  metrics: [],
  ws: null,
  chart: null,
  roiDraft: null,
  roiDirty: false,
  selectedRoiName: null,
};

const COLORS = ["#a13d2d", "#20595d", "#c58f2b", "#7b4f9f", "#2f6f3b", "#6b7280"];
const CHART_WINDOW_SECONDS = 600;
const Y_AXIS_PADDING_RATIO = 0.1;
const Y_AXIS_MIN_SPAN = 0.05;
const ROI_NAME_PATTERN = /^[A-Za-z0-9_-]{1,32}$/;
const MAX_ROIS_PER_CAMERA = 5;

const els = {
  preview: document.getElementById("preview"),
  canvas: document.getElementById("roi-canvas"),
  roiReadout: document.getElementById("roi-readout"),
  saveRoiBtn: document.getElementById("save-roi-btn"),
  roiSelect: document.getElementById("roi-select"),
  deleteRoiBtn: document.getElementById("delete-roi-btn"),
  roiNameInput: document.getElementById("roi-name-input"),
  addRoiBtn: document.getElementById("add-roi-btn"),
  cameraSelect: document.getElementById("camera-select"),
  activateCameraBtn: document.getElementById("activate-camera-btn"),
  deleteCameraBtn: document.getElementById("delete-camera-btn"),
  addCameraBtn: document.getElementById("add-camera-btn"),
  cameraNameInput: document.getElementById("camera-name-input"),
  cameraUrlInput: document.getElementById("camera-url-input"),
  cameraDescriptionInput: document.getElementById("camera-description-input"),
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
  cameraDescriptionSummary: document.getElementById("camera-description-summary"),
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

function activeRois() {
  return activeCamera()?.analysis?.rois || {};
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

function cloneRoi(roi) {
  return {
    x: roi.x,
    y: roi.y,
    width: roi.width,
    height: roi.height,
  };
}

function defaultRoi() {
  return { x: 0, y: 0, width: 320, height: 240 };
}

function sortedKeys(object) {
  return Object.keys(object || {}).sort();
}

function ensureSelectedRoi() {
  const rois = activeRois();
  if (state.selectedRoiName && rois[state.selectedRoiName]) {
    return;
  }

  const [firstRoiName] = sortedKeys(rois);
  state.selectedRoiName = firstRoiName || null;
  state.roiDirty = false;
  state.roiDraft = null;
}

function selectedRoi() {
  const roiName = state.selectedRoiName;
  if (!roiName) {
    return null;
  }
  return activeRois()[roiName] || null;
}

function effectiveRoi(roiName) {
  const roi = activeRois()[roiName];
  if (!roi) {
    return null;
  }
  if (state.roiDirty && roiName === state.selectedRoiName && state.roiDraft) {
    return state.roiDraft;
  }
  return roi;
}

function resizeCanvas() {
  const rect = els.preview.getBoundingClientRect();
  els.canvas.width = Math.max(1, Math.round(rect.width));
  els.canvas.height = Math.max(1, Math.round(rect.height));
  drawRoi();
}

function drawRoiLabel(ctx, roiName, canvasRoi, isSelected) {
  ctx.font = "600 13px sans-serif";
  const paddingX = 6;
  const paddingY = 4;
  const textWidth = ctx.measureText(roiName).width;
  const boxWidth = textWidth + paddingX * 2;
  const boxHeight = 20;
  const x = canvasRoi.x;
  const y = Math.max(0, canvasRoi.y - boxHeight - 4);

  ctx.fillStyle = isSelected ? "rgba(32, 89, 93, 0.9)" : "rgba(75, 85, 99, 0.82)";
  ctx.fillRect(x, y, boxWidth, boxHeight);
  ctx.fillStyle = "#f8fafc";
  ctx.fillText(roiName, x + paddingX, y + boxHeight - paddingY);
}

function drawRoi() {
  const ctx = els.canvas.getContext("2d");
  ctx.clearRect(0, 0, els.canvas.width, els.canvas.height);

  const roiNames = sortedKeys(activeRois());
  if (!roiNames.length) {
    els.roiReadout.textContent = "ROI: -";
    return;
  }

  for (const roiName of roiNames) {
    const roi = effectiveRoi(roiName);
    if (!roi) {
      continue;
    }

    const canvasRoi = naturalToCanvas(roi);
    const isSelected = roiName === state.selectedRoiName;
    ctx.fillStyle = isSelected ? "rgba(32, 89, 93, 0.16)" : "rgba(161, 61, 45, 0.1)";
    ctx.strokeStyle = isSelected ? "#20595d" : "#a13d2d";
    ctx.lineWidth = isSelected ? 3 : 2;
    ctx.fillRect(canvasRoi.x, canvasRoi.y, canvasRoi.width, canvasRoi.height);
    ctx.strokeRect(canvasRoi.x, canvasRoi.y, canvasRoi.width, canvasRoi.height);
    drawRoiLabel(ctx, roiName, canvasRoi, isSelected);
  }

  const roiName = state.selectedRoiName;
  const roi = roiName ? effectiveRoi(roiName) : null;
  if (!roiName || !roi) {
    els.roiReadout.textContent = `ROIs: ${roiNames.length}`;
    return;
  }

  const draftSuffix = state.roiDirty ? " (unsaved)" : "";
  els.roiReadout.textContent =
    `${roiName}: x=${roi.x}, y=${roi.y}, width=${roi.width}, height=${roi.height}${draftSuffix}`;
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
    els.cameraDescriptionInput.disabled = true;
    els.cameraDescriptionInput.value = "";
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
  els.cameraDescriptionInput.disabled = false;
}

function renderRoiControls() {
  ensureSelectedRoi();

  const rois = activeRois();
  const roiNames = sortedKeys(rois);
  els.roiSelect.innerHTML = "";

  if (!roiNames.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No ROIs configured";
    els.roiSelect.appendChild(option);
    els.roiSelect.disabled = true;
    els.saveRoiBtn.disabled = true;
    els.deleteRoiBtn.disabled = true;
    return;
  }

  roiNames.forEach((roiName) => {
    const option = document.createElement("option");
    option.value = roiName;
    option.textContent = roiName;
    option.selected = roiName === state.selectedRoiName;
    els.roiSelect.appendChild(option);
  });

  els.roiSelect.disabled = false;
  els.saveRoiBtn.disabled = false;
  els.deleteRoiBtn.disabled = false;
}

async function loadConfig() {
  state.config = await fetchJSON("/api/config");
  ensureSelectedRoi();
  renderCameraSelect();
  renderRoiControls();
  const camera = activeCamera();
  els.cameraName.textContent = camera?.name || "-";
  els.cameraUrl.textContent = camera?.url || "-";
  els.cameraDescriptionSummary.textContent = camera?.description || "-";
  els.cameraDescriptionInput.value = camera?.description || "";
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

  return Array.from(names).sort();
}

function knownRoiNames() {
  return sortedKeys(activeRois());
}

function chartSeriesDefinitions() {
  const stateNames = knownStateNames();
  const roiNames = knownRoiNames();
  const definitions = [];

  roiNames.forEach((roiName) => {
    stateNames.forEach((stateName) => {
      definitions.push({
        key: `${roiName}:${stateName}`,
        label: `${roiName}:${stateName}`,
        roiName,
        stateName,
        kind: "state",
      });
    });
    definitions.push({
      key: `${roiName}:p_none`,
      label: `${roiName}:p_none`,
      roiName,
      kind: "p_none",
    });
  });

  return definitions;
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
    return [Math.max(0, min - halfSpan), Math.min(1, max + halfSpan)];
  }

  const span = Math.max(max - min, Y_AXIS_MIN_SPAN);
  const padding = span * Y_AXIS_PADDING_RATIO;
  return [Math.max(0, min - padding), Math.min(1, max + padding)];
}

function rebuildChart() {
  if (!window.uPlot || !state.config) {
    return;
  }

  if (state.chart) {
    state.chart.destroy();
    state.chart = null;
  }

  const definitions = chartSeriesDefinitions();
  const series = [
    { label: "time" },
    ...definitions.map((definition, index) => ({
      label: definition.label,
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
  const definitions = chartSeriesDefinitions();
  const xs = [];
  const ys = definitions.map(() => []);

  for (const item of state.metrics) {
    xs.push(item.ts * 1000);
    definitions.forEach((definition, index) => {
      const roiMetrics = item.rois?.[definition.roiName];
      if (!roiMetrics) {
        ys[index].push(null);
        return;
      }

      if (definition.kind === "p_none") {
        ys[index].push(roiMetrics.p_none ?? null);
        return;
      }

      ys[index].push(roiMetrics.probs?.[definition.stateName] ?? null);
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
    const calibration = activeCamera()?.states?.[name] || {
      threshold: 0.85,
      temperature: 0.05,
      description: "",
    };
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
        <div class="description-row">
          <label for="description-${name}">description</label>
          <textarea id="description-${name}" rows="3" data-field="description" data-state="${name}" placeholder="Describe what this state means."></textarea>
        </div>
      </div>
    `;
    card.querySelector('textarea[data-field="description"]').value = calibration.description || "";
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
      renderRoiControls();
      rebuildChart();
      renderReferences();
    });
  });

  els.referenceList.querySelectorAll('textarea[data-field="description"]').forEach((input) => {
    input.addEventListener("change", async () => {
      const cameraId = activeCameraId();
      const stateName = input.dataset.state;
      if (!cameraId || !stateName) {
        return;
      }
      state.config = await fetchJSON("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          cameras: {
            [cameraId]: {
              states: {
                [stateName]: {
                  description: input.value,
                },
              },
            },
          },
        }),
      });
      renderCameraSelect();
      renderRoiControls();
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
  const roiName = state.selectedRoiName;
  if (!state.roiDraft || !cameraId || !roiName) {
    return;
  }
  state.config = await fetchJSON("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      cameras: {
        [cameraId]: {
          analysis: {
            rois: {
              [roiName]: state.roiDraft,
            },
          },
        },
      },
    }),
  });
  state.roiDirty = false;
  state.roiDraft = null;
  renderCameraSelect();
  renderRoiControls();
  drawRoi();
}

function setupRoiEditor() {
  els.canvas.addEventListener("mousedown", (event) => {
    if (!state.selectedRoiName) {
      return;
    }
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

  els.roiSelect.addEventListener("change", () => {
    state.selectedRoiName = els.roiSelect.value || null;
    state.roiDirty = false;
    state.roiDraft = null;
    drawRoi();
  });

  els.addRoiBtn.addEventListener("click", async () => {
    const cameraId = activeCameraId();
    const roiName = els.roiNameInput.value.trim();
    const rois = activeRois();
    if (!cameraId) {
      alert("Add and activate an RTSP server first.");
      return;
    }
    if (!roiName) {
      alert("Enter an ROI name.");
      return;
    }
    if (!ROI_NAME_PATTERN.test(roiName)) {
      alert("ROI names must match ^[A-Za-z0-9_-]{1,32}$.");
      return;
    }
    if (rois[roiName]) {
      alert("That ROI name already exists.");
      return;
    }
    if (Object.keys(rois).length >= MAX_ROIS_PER_CAMERA) {
      alert(`At most ${MAX_ROIS_PER_CAMERA} ROIs are supported per RTSP server.`);
      return;
    }

    const seedRoi = selectedRoi() ? cloneRoi(selectedRoi()) : defaultRoi();
    state.config = await fetchJSON("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cameras: {
          [cameraId]: {
            analysis: {
              rois: {
                [roiName]: seedRoi,
              },
            },
          },
        },
      }),
    });
    state.selectedRoiName = roiName;
    state.roiDirty = false;
    state.roiDraft = null;
    els.roiNameInput.value = "";
    renderCameraSelect();
    renderRoiControls();
    rebuildChart();
    drawRoi();
  });

  els.deleteRoiBtn.addEventListener("click", async () => {
    const roiName = state.selectedRoiName;
    if (!activeCameraId() || !roiName) {
      return;
    }
    const confirmed = window.confirm(`Delete ROI "${roiName}"?`);
    if (!confirmed) {
      return;
    }

    state.config = await fetchJSON(`/api/rois/${encodeURIComponent(roiName)}`, {
      method: "DELETE",
    });
    state.roiDirty = false;
    state.roiDraft = null;
    ensureSelectedRoi();
    renderCameraSelect();
    renderRoiControls();
    rebuildChart();
    refreshChart();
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
  els.cameraDescriptionInput.addEventListener("change", async () => {
    const cameraId = activeCameraId();
    if (!cameraId) {
      return;
    }
    state.config = await fetchJSON("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cameras: {
          [cameraId]: {
            description: els.cameraDescriptionInput.value,
          },
        },
      }),
    });
    renderCameraSelect();
    const camera = activeCamera();
    els.cameraName.textContent = camera?.name || "-";
    els.cameraUrl.textContent = camera?.url || "-";
    els.cameraDescriptionSummary.textContent = camera?.description || "-";
    els.analysisRate.textContent = camera ? `${camera.analysis.rate_hz.toFixed(1)} Hz` : "-";
    els.historyWindow.textContent = `${state.config.history.seconds} sec`;
  });

  els.activateCameraBtn.addEventListener("click", async () => {
    const cameraId = els.cameraSelect.value;
    if (!cameraId || cameraId === activeCameraId()) {
      return;
    }
    state.metrics = [];
    state.refs = [];
    state.selectedRoiName = null;
    state.roiDirty = false;
    state.roiDraft = null;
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
    state.selectedRoiName = null;
    state.roiDirty = false;
    state.roiDraft = null;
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
