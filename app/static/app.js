(() => {
  const SEVERITY_COLORS = {
    normal: "#22c55e",
    watch: "#eab308",
    warning: "#f97316",
    critical: "#ef4444",
  };

  const state = {
    cameras: [],
    selectedCameraId: null,
    latestFrameByCamera: {},
    alerts: [],
    framesSeen: 0,
    ws: null,
  };

  const el = {
    connDot: document.getElementById("conn-dot"),
    statConn: document.getElementById("stat-conn"),
    statFrames: document.getElementById("stat-frames"),
    statAlerts: document.getElementById("stat-alerts"),
    cameraSelect: document.getElementById("camera-select"),
    cameraLocation: document.getElementById("camera-location"),
    scenarioSelect: document.getElementById("scenario-select"),
    btnSimStart: document.getElementById("btn-sim-start"),
    btnSimStop: document.getElementById("btn-sim-stop"),
    btnRefreshAlerts: document.getElementById("btn-refresh-alerts"),
    canvas: document.getElementById("scene-canvas"),
    hudCameraId: document.getElementById("hud-camera-id"),
    hudLatency: document.getElementById("hud-latency"),
    hudSeverity: document.getElementById("hud-severity"),
    riskScoreText: document.getElementById("risk-score-text"),
    riskProgressbar: document.getElementById("risk-progressbar"),
    riskMeterFill: document.getElementById("risk-meter-fill"),
    tracksGrid: document.getElementById("tracks-grid"),
    trackCount: document.getElementById("track-count"),
    alertsList: document.getElementById("alerts-list"),
  };

  const ctx = el.canvas.getContext("2d");

  function selectedCamera() {
    return state.cameras.find((c) => c.id === state.selectedCameraId) || null;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    if (res.status === 204) return null;
    return res.json();
  }

  async function loadInitial() {
    const [status, cameras, alerts] = await Promise.all([
      api("/api/v1/status"),
      api("/api/v1/cameras"),
      api("/api/v1/alerts?limit=40"),
    ]);

    state.framesSeen = status.frames_processed || 0;
    state.cameras = cameras;
    state.alerts = alerts;

    el.statFrames.textContent = String(state.framesSeen);
    el.cameraSelect.innerHTML = cameras
      .map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`)
      .join("");

    if (cameras.length > 0 && !state.selectedCameraId) {
      state.selectedCameraId = cameras[0].id;
      el.cameraSelect.value = state.selectedCameraId;
    }

    syncCameraHeader();
    renderAlerts();
    renderScene();
  }

  function syncCameraHeader() {
    const cam = selectedCamera();
    if (!cam) {
      el.cameraLocation.textContent = "";
      el.hudCameraId.textContent = "NO CAMERA";
      return;
    }
    el.cameraLocation.textContent = cam.location;
    el.hudCameraId.textContent = cam.id;
  }

  function connectWebSocket() {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/events`);
    state.ws = ws;

    ws.onopen = () => {
      el.connDot.classList.add("online");
      el.statConn.textContent = "Live";
    };

    ws.onclose = () => {
      el.connDot.classList.remove("online");
      el.statConn.textContent = "Reconnecting…";
      setTimeout(connectWebSocket, 1800);
    };

    ws.onerror = () => {
      ws.close();
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        handleEvent(msg);
      } catch {
        // Ignore malformed packets
      }
    };
  }

  function handleEvent(msg) {
    if (msg.type === "frame.analyzed") {
      const frame = msg.payload;
      state.latestFrameByCamera[frame.camera_id] = frame;
      state.framesSeen += 1;
      el.statFrames.textContent = String(state.framesSeen);
      if (frame.camera_id === state.selectedCameraId) {
        renderScene();
        renderTracks(frame);
        updateRiskHud(frame);
      }
    } else if (msg.type === "alert.triggered") {
      state.alerts.unshift(msg.payload);
      if (state.alerts.length > 60) state.alerts.pop();
      renderAlerts();
    } else if (msg.type === "alert.updated") {
      const idx = state.alerts.findIndex((a) => a.id === msg.payload.id);
      if (idx >= 0) {
        state.alerts[idx] = msg.payload;
        renderAlerts();
      }
    }
  }

  function updateRiskHud(frame) {
    const pct = Math.round((frame.scene_risk_score || 0) * 100);
    const sev = frame.scene_severity || "normal";
    const color = SEVERITY_COLORS[sev] || SEVERITY_COLORS.normal;
    el.riskScoreText.textContent = `${pct}%`;
    el.riskProgressbar.setAttribute("aria-valuenow", String(pct));
    el.riskMeterFill.style.width = `${pct}%`;
    el.riskMeterFill.style.backgroundColor = color;
    el.hudSeverity.textContent = sev.toUpperCase();
    el.hudSeverity.className = `hud-pill severity-${sev}`;
    const lat = frame.metrics?.latency_ms ?? 0;
    el.hudLatency.textContent = `${Number(lat).toFixed(1)} ms`;
  }

  function renderTracks(frame) {
    const tracks = frame?.tracks || [];
    el.trackCount.textContent = `${tracks.length} object${tracks.length === 1 ? "" : "s"}`;
    if (tracks.length === 0) {
      el.tracksGrid.innerHTML =
        `<p class="empty-state">No active tracks in current viewport.</p>`;
      return;
    }

    el.tracksGrid.innerHTML = tracks
      .map((t) => {
        const riskPct = Math.round((t.risk_score || 0) * 100);
        const factorText =
          t.risk_factors && t.risk_factors.length
            ? t.risk_factors.slice(0, 2).join(", ")
            : "routine motion";
        return `
          <div class="track-card ${escapeHtml(t.severity)}">
            <div class="track-card-top">
              <span>${escapeHtml(t.track_id)}</span>
              <span>${riskPct}%</span>
            </div>
            <div class="muted">${escapeHtml(t.object_class)} · ${Number(t.speed).toFixed(2)} u/s</div>
            <div class="muted" style="margin-top:0.2rem;font-size:0.72rem">${escapeHtml(factorText)}</div>
          </div>
        `;
      })
      .join("");
  }

  function renderAlerts() {
    const openCount = state.alerts.filter((a) => a.status === "open").length;
    el.statAlerts.textContent = String(openCount);

    if (state.alerts.length === 0) {
      el.alertsList.innerHTML =
        `<p class="empty-state">No alerts triggered yet. Launch <strong>Predicted Breach</strong> to see an alert before entry.</p>`;
      return;
    }

    el.alertsList.innerHTML = state.alerts
      .map((a) => {
        const timeStr = new Date(a.created_at).toLocaleTimeString();
        const actions = (a.recommended_actions || [])
          .map((act) => `<span class="playbook-tag">${escapeHtml(act.action)}</span>`)
          .join("");
        const buttons =
          a.status === "open"
            ? `
              <button class="btn ghost small-btn" data-action="acknowledged" data-id="${escapeHtml(a.id)}">Acknowledge</button>
              <button class="btn ghost small-btn" data-action="resolved" data-id="${escapeHtml(a.id)}">Resolve</button>
            `
            : a.status === "acknowledged"
              ? `<button class="btn ghost small-btn" data-action="resolved" data-id="${escapeHtml(a.id)}">Resolve</button>`
              : `<span class="muted small">Resolved</span>`;

        return `
          <article class="alert-card ${escapeHtml(a.severity)} ${escapeHtml(a.status)}">
            <div class="alert-top">
              <span class="badge ${escapeHtml(a.severity)}">${escapeHtml(a.severity)}</span>
              <span class="muted small">${escapeHtml(a.camera_id)} · ${escapeHtml(timeStr)}</span>
            </div>
            <strong>${escapeHtml(a.title)}</strong>
            <div class="muted">${escapeHtml(a.message)}</div>
            ${actions ? `<div class="playbook-tags">${actions}</div>` : ""}
            <div class="alert-actions">${buttons}</div>
          </article>
        `;
      })
      .join("");
  }

  function drawBackgroundGrid(w, h) {
    ctx.fillStyle = "#080d16";
    ctx.fillRect(0, 0, w, h);

    ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
    ctx.lineWidth = 1;
    const step = 48;
    for (let x = 0; x < w; x += step) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
    for (let y = 0; y < h; y += step) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }
  }

  function renderScene() {
    const w = el.canvas.width;
    const h = el.canvas.height;
    drawBackgroundGrid(w, h);

    const cam = selectedCamera();
    if (!cam) return;

    // 1. Draw virtual zones
    for (const zone of cam.zones || []) {
      const poly = zone.polygon || [];
      if (poly.length < 3) continue;
      ctx.beginPath();
      poly.forEach((pt, idx) => {
        if (idx === 0) ctx.moveTo(pt.x * w, pt.y * h);
        else ctx.lineTo(pt.x * w, pt.y * h);
      });
      ctx.closePath();

      const palette =
        zone.zone_type === "restricted"
          ? { fill: "rgba(239, 68, 68, 0.14)", stroke: "#ef4444" }
          : zone.zone_type === "perimeter"
            ? { fill: "rgba(249, 115, 22, 0.12)", stroke: "#f97316" }
            : { fill: "rgba(234, 179, 8, 0.10)", stroke: "#eab308" };

      ctx.fillStyle = palette.fill;
      ctx.fill();
      ctx.strokeStyle = palette.stroke;
      ctx.lineWidth = 2;
      ctx.stroke();

      ctx.fillStyle = palette.stroke;
      ctx.font = "600 12px Inter, system-ui, sans-serif";
      ctx.fillText(zone.name.toUpperCase(), poly[0].x * w + 8, poly[0].y * h + 18);
    }

    // 2. Draw virtual tripwires
    for (const wire of cam.tripwires || []) {
      ctx.save();
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2.5;
      ctx.setLineDash([8, 6]);
      ctx.beginPath();
      ctx.moveTo(wire.start.x * w, wire.start.y * h);
      ctx.lineTo(wire.end.x * w, wire.end.y * h);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = "#7dd3fc";
      ctx.font = "600 11px Inter, system-ui, sans-serif";
      ctx.fillText(wire.name, wire.start.x * w + 6, wire.start.y * h + 14);
    }

    const frame = state.latestFrameByCamera[cam.id];
    if (!frame) return;

    // 3. Draw tracks, trails, and predicted trajectories
    for (const trk of frame.tracks || []) {
      const color = SEVERITY_COLORS[trk.severity] || SEVERITY_COLORS.normal;

      // Historical path trail
      if (trk.history && trk.history.length > 1) {
        ctx.beginPath();
        trk.history.forEach((p, idx) => {
          if (idx === 0) ctx.moveTo(p.x * w, p.y * h);
          else ctx.lineTo(p.x * w, p.y * h);
        });
        ctx.strokeStyle = "rgba(148, 163, 184, 0.45)";
        ctx.lineWidth = 2;
        ctx.stroke();
      }

      // Predicted dead-reckoning path
      if (trk.predicted_path && trk.predicted_path.length > 0) {
        ctx.save();
        ctx.setLineDash([6, 5]);
        ctx.strokeStyle = trk.predicted_path.some((p) => p.intersects_zone_id)
          ? "#ef4444"
          : "#facc15";
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.moveTo(trk.center.x * w, trk.center.y * h);
        for (const p of trk.predicted_path) {
          ctx.lineTo(p.x * w, p.y * h);
        }
        ctx.stroke();
        ctx.restore();

        for (const p of trk.predicted_path) {
          ctx.beginPath();
          ctx.arc(p.x * w, p.y * h, p.intersects_zone_id ? 6 : 4, 0, Math.PI * 2);
          ctx.fillStyle = p.intersects_zone_id ? "#ef4444" : "#facc15";
          ctx.fill();
          ctx.fillStyle = "#f8fafc";
          ctx.font = "600 10px Inter, system-ui, sans-serif";
          ctx.fillText(`+${p.horizon_s}s`, p.x * w + 7, p.y * h - 4);
        }
      }

      // Bounding box
      const bx = trk.bbox.x1 * w;
      const by = trk.bbox.y1 * h;
      const bw = Math.max(8, (trk.bbox.x2 - trk.bbox.x1) * w);
      const bh = Math.max(12, (trk.bbox.y2 - trk.bbox.y1) * h);

      ctx.strokeStyle = color;
      ctx.lineWidth = 2.5;
      ctx.strokeRect(bx, by, bw, bh);

      // Label tag
      const label = `${trk.track_id} · ${trk.object_class} · ${Math.round(trk.risk_score * 100)}%`;
      ctx.font = "600 11px Inter, system-ui, sans-serif";
      const tw = ctx.measureText(label).width + 10;
      ctx.fillStyle = color;
      ctx.fillRect(bx, Math.max(0, by - 19), tw, 18);
      ctx.fillStyle = "#080d16";
      ctx.fillText(label, bx + 5, Math.max(12, by - 6));
    }
  }

  // Event listeners
  el.cameraSelect.addEventListener("change", () => {
    state.selectedCameraId = el.cameraSelect.value;
    syncCameraHeader();
    const frame = state.latestFrameByCamera[state.selectedCameraId];
    renderScene();
    renderTracks(frame);
    if (frame) updateRiskHud(frame);
  });

  el.btnSimStart.addEventListener("click", async () => {
    const camId = state.selectedCameraId;
    if (!camId) return;
    await api(`/api/v1/simulation/${encodeURIComponent(camId)}/start`, {
      method: "POST",
      body: JSON.stringify({
        scenario: el.scenarioSelect.value,
        tick_interval_s: 0.25,
      }),
    });
  });

  el.btnSimStop.addEventListener("click", async () => {
    const camId = state.selectedCameraId;
    if (!camId) return;
    await api(`/api/v1/simulation/${encodeURIComponent(camId)}/stop`, {
      method: "POST",
    });
  });

  el.btnRefreshAlerts.addEventListener("click", async () => {
    state.alerts = await api("/api/v1/alerts?limit=40");
    renderAlerts();
  });

  el.alertsList.addEventListener("click", async (event) => {
    const btn = event.target.closest("button[data-action][data-id]");
    if (!btn) return;
    const { action, id } = btn.dataset;
    const updated = await api(`/api/v1/alerts/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({ status: action, acknowledged_by: "soc-operator" }),
    });
    const idx = state.alerts.findIndex((a) => a.id === updated.id);
    if (idx >= 0) {
      state.alerts[idx] = updated;
      renderAlerts();
    }
  });

  loadInitial()
    .then(connectWebSocket)
    .catch((err) => {
      console.error("Initialization failed:", err);
      el.statConn.textContent = "Offline";
    });
})();
