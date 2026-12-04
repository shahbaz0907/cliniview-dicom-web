const state = {
  studies: [],
  currentStudy: null,
  currentInstance: null,
  currentTags: [],
  frameIndex: 0,
  cineTimer: null,
  tool: "pan",
  annotations: [],
  draftAnn: null,
  anglePts: [],
  zoom: 1,
  panX: 0,
  panY: 0,
  adj: {
    wc: null,
    ww: null,
    invert: false,
    rotate: 0,
    flip_h: false,
    flip_v: false,
    brightness: 1.0,
    contrast: 1.0,
    colormap: "none",
  },
  imgObj: null,
  dragging: false,
  dragStart: { x: 0, y: 0 },
  wlStart: { wc: 128, ww: 256 },
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function toast(msg, duration = 4000) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  $("#toast-container").appendChild(el);
  setTimeout(() => el.remove(), duration);
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    const txt = await res.text();
    throw new Error(txt || `HTTP ${res.status}`);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return res.json();
  return res;
}

function switchTab(tabName) {
  $$(".nav-step").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
  if (tabName === "logs") loadLogs();
  if (tabName === "network") loadStatus();
  if (tabName === "viewer") resizeCanvas();
}

$$(".nav-step").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

$$(".insp-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$(".insp-tab").forEach((b) => b.classList.toggle("active", b === btn));
    $$(".insp-body").forEach((b) => b.classList.toggle("active", b.id === `insp-${btn.dataset.insp}`));
  });
});

// --- WebSocket Live Updates ---
function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "new_image") {
        toast(`New ${msg.data.modality} image received: ${msg.data.patient_name}`);
        loadStudies();
        if (state.currentStudy && state.currentStudy.study_instance_uid === msg.data.study_instance_uid) {
          openStudy(state.currentStudy.study_instance_uid, false);
        }
      } else if (msg.type === "study_fetched") {
        toast("Study fetched from GE LOGIQ Totus!");
        loadStudies();
      }
    } catch {}
  };
  ws.onclose = () => setTimeout(connectWebSocket, 3000);
}

// --- Status & Network ---
async function loadStatus() {
  try {
    const data = await api("/api/status");
    const pill = $("#scp-pill");
    if (data.scp.running) {
      pill.className = "status-pill online";
      pill.textContent = `SCP: ONLINE • ${data.scp.ae_title}:${data.scp.port}`;
    } else {
      pill.className = "status-pill offline";
      pill.textContent = `SCP: ERROR (Port ${data.scp.port})`;
    }

    const form = $("#config-form");
    const cfg = data.config;
    for (const [k, v] of Object.entries(cfg)) {
      if (form.elements[k]) form.elements[k].value = v;
    }

    const ips = data.local_ips.length ? data.local_ips.join(", ") : "127.0.0.1";
    $("#pc-network-summary").innerHTML = `
      <strong>This PC LAN IP(s):</strong> <code>${ips}</code><br/>
      <strong>Local AE Title:</strong> <code>${cfg.dicom_scp_ae_title}</code> &nbsp;|&nbsp;
      <strong>Port:</strong> <code>${cfg.dicom_scp_port}</code> &nbsp;|&nbsp;
      <strong>SCP Status:</strong> ${data.scp.running ? '<span style="color:#58e68d">Listening</span>' : `<span style="color:#ff7b72">${data.scp.last_error || "Stopped"}</span>`}
    `;

    const banner = $("#ip-conflict-banner");
    if (data.ip_conflict_on_this_pc) {
      banner.classList.remove("hidden");
      banner.innerHTML = `⚠️ <strong>IP Conflict Detected:</strong> This Windows PC has the same IP (<code>${cfg.ge_machine_ip}</code>) as the GE LOGIQ Totus! Change either the PC IP or the GE machine IP so both are unique on <code>192.168.1.x</code>.`;
    } else {
      banner.classList.add("hidden");
    }
  } catch (e) {
    console.error(e);
  }
}

$("#config-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const payload = {
    dicom_scp_ae_title: fd.get("dicom_scp_ae_title").trim(),
    dicom_scp_port: Number(fd.get("dicom_scp_port")),
    dicom_permissive_ae: true,
    ge_machine_name: fd.get("ge_machine_name").trim(),
    ge_machine_ae_title: fd.get("ge_machine_ae_title").trim(),
    ge_machine_ip: fd.get("ge_machine_ip").trim(),
    ge_machine_port: Number(fd.get("ge_machine_port")),
  };
  const res = await api("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  toast(res.scp.running ? "Configuration saved & DICOM SCP restarted." : `SCP error: ${res.scp.last_error}`);
  loadStatus();
});

$("#btn-test-echo").addEventListener("click", async () => {
  const box = $("#echo-result");
  box.classList.remove("hidden");
  box.textContent = "Testing TCP & DICOM C-ECHO to GE LOGIQ Totus...";
  try {
    const res = await api("/api/machine/echo", { method: "POST" });
    box.style.borderColor = res.ok ? "#1f6f43" : "#7d2c25";
    box.style.color = res.ok ? "#58e68d" : "#ff7b72";
    box.textContent = res.message;
  } catch (err) {
    box.textContent = err.message;
  }
});

$("#btn-run-diag").addEventListener("click", async () => {
  const res = await api("/api/diagnostics/network");
  const banner = $("#ip-conflict-banner");
  banner.classList.remove("hidden");
  if (res.pc_has_same_ip) {
    banner.innerHTML = `⚠️ <strong>IP Conflict:</strong> This PC is using <code>${res.ge_machine_ip}</code>, which conflicts with the GE LOGIQ Totus.`;
  } else if (res.ping_reachable) {
    banner.innerHTML = `✅ <strong>Network OK:</strong> GE LOGIQ Totus (<code>${res.ge_machine_ip}</code>) responds to ping from this PC (<code>${res.recommended_pc_ip}</code>). Now click <strong>Test Connection (C-ECHO)</strong>.`;
  } else {
    banner.innerHTML = `⚠️ <strong>Unreachable:</strong> Cannot ping GE LOGIQ Totus at <code>${res.ge_machine_ip}</code> from this PC (<code>${res.recommended_pc_ip}</code>). Check Ethernet cable, subnet mask (<code>255.255.255.0</code>), and resolve the <code>192.168.1.250</code> IP conflict on the GE Network screen.`;
  }
});

$("#btn-query-machine").addEventListener("click", async () => {
  const list = $("#machine-studies-list");
  list.innerHTML = `<div class="muted">Querying GE LOGIQ Totus via C-FIND...</div>`;
  try {
    const res = await api("/api/machine/query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        patient_name: $("#q-patient-name").value,
        patient_id: $("#q-patient-id").value,
      }),
    });
    if (!res.ok) {
      list.innerHTML = `<div style="color:#ff7b72">${res.message}</div>`;
      return;
    }
    if (!res.studies.length) {
      list.innerHTML = `<div class="muted">No matching studies found on the machine.</div>`;
      return;
    }
    list.innerHTML = "";
    res.studies.forEach((s) => {
      const row = document.createElement("div");
      row.className = "machine-study-item";
      row.innerHTML = `
        <div>
          <strong>${s.patient_name || "Unknown"}</strong> (${s.patient_id || "-"})<br/>
          <span class="muted">${s.study_date || ""} • ${s.study_description || s.modality}</span>
        </div>
        <button class="btn btn-primary btn-sm">Fetch Study</button>
      `;
      row.querySelector("button").addEventListener("click", async () => {
        toast("Fetching study from GE LOGIQ Totus...");
        const f = await api("/api/machine/fetch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ study_instance_uid: s.study_instance_uid }),
        });
        toast(f.message);
        if (f.ok) loadStudies();
      });
      list.appendChild(row);
    });
  } catch (err) {
    list.innerHTML = `<div style="color:#ff7b72">${err.message}</div>`;
  }
});

// --- Studies Worklist ---
async function loadStudies() {
  const q = $("#study-search").value || "";
  const data = await api(`/api/studies?search=${encodeURIComponent(q)}`);
  state.studies = data.studies || [];
  const tbody = $("#studies-tbody");
  if (!state.studies.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="empty-cell">No studies yet. Push images from GE LOGIQ Totus or click "+ Import .DCM".</td></tr>`;
    return;
  }
  tbody.innerHTML = "";
  state.studies.forEach((s) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${s.patient_name || "Unknown"}</strong></td>
      <td>${s.patient_id || "-"}</td>
      <td>${s.patient_sex || "-"} / ${s.patient_birth_date || "-"}</td>
      <td>${s.study_date || "-"}</td>
      <td>${s.study_description || "-"}</td>
      <td><span class="badge">${s.modality || "US"}</span></td>
      <td>${s.image_count || 0} ${s.cine_count ? `(${s.cine_count} cine)` : ""}</td>
      <td>${s.calling_ae_title || "-"} <span class="muted">${s.source_ip || ""}</span></td>
      <td style="display:flex;gap:6px;">
        <button class="btn btn-primary btn-sm btn-open">Open</button>
        <a class="btn btn-secondary btn-sm" href="/api/studies/${encodeURIComponent(s.study_instance_uid)}/report.pdf" target="_blank">PDF</a>
        <button class="btn btn-danger btn-sm btn-del">Del</button>
      </td>
    `;
    tr.querySelector(".btn-open").addEventListener("click", () => openStudy(s.study_instance_uid, true));
    tr.querySelector(".btn-del").addEventListener("click", async () => {
      if (!confirm(`Delete study for ${s.patient_name}?`)) return;
      await api(`/api/studies/${encodeURIComponent(s.study_instance_uid)}`, { method: "DELETE" });
      toast("Study deleted.");
      loadStudies();
    });
    tbody.appendChild(tr);
  });
}

$("#btn-refresh-studies").addEventListener("click", loadStudies);
$("#study-search").addEventListener("input", () => loadStudies());

$("#dcm-upload-input").addEventListener("change", async (e) => {
  const files = Array.from(e.target.files || []);
  if (!files.length) return;
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  const res = await fetch("/api/studies/upload", { method: "POST", body: fd }).then((r) => r.json());
  toast(`Imported ${res.imported?.length || 0} DICOM file(s).`);
  e.target.value = "";
  await loadStudies();
  if (res.imported?.length) {
    openStudy(res.imported[0].study_instance_uid, true);
  }
});

// --- Open Study & Viewer ---
async function openStudy(studyUid, switchToViewer = true) {
  const study = await api(`/api/studies/${encodeURIComponent(studyUid)}`);
  state.currentStudy = study;

  const form = $("#study-meta-form");
  for (const el of form.elements) {
    if (el.name && study[el.name] !== undefined) el.value = study[el.name] || "";
  }

  const strip = $("#filmstrip-list");
  strip.innerHTML = "";
  const instances = study.instances || [];
  $("#filmstrip-count").textContent = instances.length;

  instances.forEach((inst, idx) => {
    const div = document.createElement("div");
    div.className = "thumb-item";
    div.dataset.uid = inst.sop_instance_uid;
    div.innerHTML = `
      <img src="/api/instances/${encodeURIComponent(inst.sop_instance_uid)}/frame/0" alt="Frame" />
      <div class="thumb-meta">
        <span>#${inst.instance_number || idx + 1}</span>
        <span>${inst.number_of_frames > 1 ? `🎬 ${inst.number_of_frames}f` : `${inst.columns}×${inst.rows}`}</span>
      </div>
    `;
    div.addEventListener("click", () => selectInstance(inst));
    strip.appendChild(div);
  });

  if (switchToViewer) switchTab("viewer");
  if (instances.length) selectInstance(instances[0]);
}

async function selectInstance(inst) {
  stopCine();
  state.currentInstance = inst;
  state.frameIndex = 0;
  state.zoom = 1;
  state.panX = 0;
  state.panY = 0;
  state.annotations = Array.isArray(inst.annotations) ? JSON.parse(JSON.stringify(inst.annotations)) : [];
  state.anglePts = [];

  const adj = inst.adjustments || {};
  state.adj = {
    wc: adj.wc ?? inst.window_center ?? null,
    ww: adj.ww ?? inst.window_width ?? null,
    invert: Boolean(adj.invert),
    rotate: Number(adj.rotate || 0),
    flip_h: Boolean(adj.flip_h),
    flip_v: Boolean(adj.flip_v),
    brightness: Number(adj.brightness || 1.0),
    contrast: Number(adj.contrast || 1.0),
    colormap: adj.colormap || "none",
  };

  $("#range-brightness").value = state.adj.brightness;
  $("#range-contrast").value = state.adj.contrast;
  $("#select-colormap").value = state.adj.colormap;

  $$(".thumb-item").forEach((el) => el.classList.toggle("active", el.dataset.uid === inst.sop_instance_uid));

  const nFrames = Number(inst.number_of_frames || 1);
  if (nFrames > 1) {
    $("#cine-controls").classList.remove("hidden");
    $("#cine-scrubber").max = nFrames - 1;
    $("#cine-scrubber").value = 0;
    $("#cine-frame-label").textContent = `1 / ${nFrames}`;
  } else {
    $("#cine-controls").classList.add("hidden");
  }

  await loadCurrentFrame();
  loadInstanceTags(inst.sop_instance_uid);
}

async function loadInstanceTags(sopUid) {
  const data = await api(`/api/instances/${encodeURIComponent(sopUid)}/tags`);
  state.currentTags = data.tags || [];
  renderTags();
}

function renderTags() {
  const q = ($("#tag-filter").value || "").toLowerCase();
  const box = $("#tags-list");
  box.innerHTML = "";
  state.currentTags
    .filter((t) => !q || t.name.toLowerCase().includes(q) || t.tag.toLowerCase().includes(q) || t.value.toLowerCase().includes(q))
    .forEach((t) => {
      const row = document.createElement("div");
      row.className = "tag-row";
      row.innerHTML = `<div class="tag-name">${t.tag} ${t.name} (${t.vr})</div><div class="tag-val">${t.value}</div>`;
      box.appendChild(row);
    });
}
$("#tag-filter").addEventListener("input", renderTags);

function buildFrameUrl() {
  const inst = state.currentInstance;
  const p = new URLSearchParams();
  if (state.adj.wc !== null) p.set("wc", state.adj.wc);
  if (state.adj.ww !== null) p.set("ww", state.adj.ww);
  if (state.adj.invert) p.set("invert", "true");
  if (state.adj.rotate) p.set("rotate", state.adj.rotate);
  if (state.adj.flip_h) p.set("flip_h", "true");
  if (state.adj.flip_v) p.set("flip_v", "true");
  p.set("brightness", state.adj.brightness);
  p.set("contrast", state.adj.contrast);
  p.set("colormap", state.adj.colormap);
  return `/api/instances/${encodeURIComponent(inst.sop_instance_uid)}/frame/${state.frameIndex}?${p.toString()}`;
}

function loadCurrentFrame() {
  return new Promise((resolve) => {
    if (!state.currentInstance) return resolve();
    const img = new Image();
    img.onload = () => {
      state.imgObj = img;
      drawCanvas();
      resolve();
    };
    img.src = buildFrameUrl();
  });
}

// --- Canvas Rendering & Measurements ---
const canvas = $("#dicom-canvas");
const ctx = canvas.getContext("2d");

function resizeCanvas() {
  const stage = $("#canvas-stage");
  if (!stage.clientWidth || !stage.clientHeight) return;
  canvas.width = stage.clientWidth;
  canvas.height = stage.clientHeight;
  drawCanvas();
}
window.addEventListener("resize", resizeCanvas);

function getImageTransform() {
  if (!state.imgObj) return { scale: 1, ox: 0, oy: 0 };
  const fit = Math.min(canvas.width / state.imgObj.width, canvas.height / state.imgObj.height) * 0.94;
  const scale = fit * state.zoom;
  const ox = (canvas.width - state.imgObj.width * scale) / 2 + state.panX;
  const oy = (canvas.height - state.imgObj.height * scale) / 2 + state.panY;
  return { scale, ox, oy };
}

function canvasToImage(cx, cy) {
  const { scale, ox, oy } = getImageTransform();
  return [(cx - ox) / scale, (cy - oy) / scale];
}

function imageToCanvas(ix, iy) {
  const { scale, ox, oy } = getImageTransform();
  return [ox + ix * scale, oy + iy * scale];
}

function formatDistance(dxPx, dyPx) {
  const inst = state.currentInstance;
  const sx = inst?.pixel_spacing_x || 0;
  const sy = inst?.pixel_spacing_y || 0;
  if (sx > 0 && sy > 0) {
    const mm = Math.hypot(dxPx * sx, dyPx * sy);
    return mm >= 10 ? `${(mm / 10).toFixed(2)} cm` : `${mm.toFixed(1)} mm`;
  }
  return `${Math.hypot(dxPx, dyPx).toFixed(1)} px`;
}

function formatEllipseArea(rxPx, ryPx) {
  const inst = state.currentInstance;
  const sx = inst?.pixel_spacing_x || 0;
  const sy = inst?.pixel_spacing_y || 0;
  if (sx > 0 && sy > 0) {
    const areaCm2 = Math.PI * (rxPx * sx / 10) * (ryPx * sy / 10);
    return `${areaCm2.toFixed(2)} cm²`;
  }
  return `${Math.round(Math.PI * rxPx * ryPx)} px²`;
}

function drawAnnotation(ann) {
  ctx.save();
  ctx.strokeStyle = ann.color || "#00e5ff";
  ctx.fillStyle = ann.color || "#00e5ff";
  ctx.lineWidth = 2;
  ctx.font = "13px Consolas, monospace";

  if (ann.type === "line" || ann.type === "arrow") {
    const [x1, y1] = imageToCanvas(ann.x1, ann.y1);
    const [x2, y2] = imageToCanvas(ann.x2, ann.y2);
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(x1, y1, 3.5, 0, Math.PI * 2);
    ctx.arc(x2, y2, 3.5, 0, Math.PI * 2);
    ctx.fill();
    if (ann.label) ctx.fillText(ann.label, (x1 + x2) / 2 + 6, (y1 + y2) / 2 - 6);
  } else if (ann.type === "ellipse") {
    const [x1, y1] = imageToCanvas(ann.x1, ann.y1);
    const [x2, y2] = imageToCanvas(ann.x2, ann.y2);
    const cx = (x1 + x2) / 2, cy = (y1 + y2) / 2;
    const rx = Math.abs(x2 - x1) / 2, ry = Math.abs(y2 - y1) / 2;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
    ctx.stroke();
    if (ann.label) ctx.fillText(ann.label, Math.min(x1, x2), Math.min(y1, y2) - 6);
  } else if (ann.type === "angle" && ann.points?.length >= 2) {
    const pts = ann.points.map(([px, py]) => imageToCanvas(px, py));
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    ctx.lineTo(pts[1][0], pts[1][1]);
    if (pts[2]) ctx.lineTo(pts[2][0], pts[2][1]);
    ctx.stroke();
    if (ann.label && pts[1]) ctx.fillText(ann.label, pts[1][0] + 8, pts[1][1] - 8);
  } else if (ann.type === "text") {
    const [x, y] = imageToCanvas(ann.x, ann.y);
    ctx.fillText(ann.text || ann.label || "", x, y);
  }
  ctx.restore();
}

function drawCanvas() {
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  if (!state.imgObj || !state.currentInstance) {
    $("#overlay-tl").textContent = "No image selected";
    $("#overlay-tr").textContent = "";
    $("#overlay-bl").textContent = "";
    return;
  }

  const { scale, ox, oy } = getImageTransform();
  ctx.drawImage(state.imgObj, ox, oy, state.imgObj.width * scale, state.imgObj.height * scale);

  state.annotations.forEach(drawAnnotation);
  if (state.draftAnn) drawAnnotation(state.draftAnn);

  const st = state.currentStudy || {};
  const inst = state.currentInstance;
  $("#overlay-tl").innerHTML = `
    <strong>${st.patient_name || "Unknown"}</strong> (${st.patient_id || "-"})<br/>
    ${st.study_date || ""} • ${st.study_description || inst.photometric_interpretation || ""}
  `;
  $("#overlay-tr").innerHTML = `
    Zoom: ${(state.zoom * 100).toFixed(0)}%<br/>
    W/L: ${Math.round(state.adj.ww ?? 256)} / ${Math.round(state.adj.wc ?? 128)}
  `;
  $("#overlay-bl").textContent =
    inst.pixel_spacing_x > 0
      ? `Calibrated: ${inst.pixel_spacing_x.toFixed(3)} mm/px`
      : "Uncalibrated (px)";
}

// Mouse Interactions
canvas.addEventListener("mousedown", (e) => {
  if (!state.imgObj) return;
  const rect = canvas.getBoundingClientRect();
  const cx = e.clientX - rect.left;
  const cy = e.clientY - rect.top;
  const [ix, iy] = canvasToImage(cx, cy);

  if (state.tool === "text") {
    const txt = prompt("Enter annotation text:");
    if (txt) {
      state.annotations.push({ type: "text", x: ix, y: iy, text: txt, color: "#00e5ff" });
      drawCanvas();
    }
    return;
  }

  if (state.tool === "angle") {
    state.anglePts.push([ix, iy]);
    if (state.anglePts.length === 3) {
      const [a, b, c] = state.anglePts;
      const v1 = [a[0] - b[0], a[1] - b[1]];
      const v2 = [c[0] - b[0], c[1] - b[1]];
      const dot = v1[0] * v2[0] + v1[1] * v2[1];
      const mag = Math.hypot(v1[0], v1[1]) * Math.hypot(v2[0], v2[1]);
      const deg = mag > 0 ? (Math.acos(Math.max(-1, Math.min(1, dot / mag))) * 180) / Math.PI : 0;
      state.annotations.push({
        type: "angle",
        points: state.anglePts,
        label: `${deg.toFixed(1)}°`,
        color: "#ffd166",
      });
      state.anglePts = [];
      state.draftAnn = null;
    } else {
      state.draftAnn = { type: "angle", points: [...state.anglePts], color: "#ffd166" };
    }
    drawCanvas();
    return;
  }

  state.dragging = true;
  state.dragStart = { x: cx, y: cy, ix, iy, panX: state.panX, panY: state.panY };
  state.wlStart = { wc: state.adj.wc ?? 128, ww: state.adj.ww ?? 256 };
});

canvas.addEventListener("mousemove", (e) => {
  if (!state.dragging) return;
  const rect = canvas.getBoundingClientRect();
  const cx = e.clientX - rect.left;
  const cy = e.clientY - rect.top;
  const [ix, iy] = canvasToImage(cx, cy);

  if (state.tool === "pan") {
    state.panX = state.dragStart.panX + (cx - state.dragStart.x);
    state.panY = state.dragStart.panY + (cy - state.dragStart.y);
    drawCanvas();
  } else if (state.tool === "wl") {
    state.adj.ww = Math.max(10, state.wlStart.ww + (cx - state.dragStart.x) * 1.5);
    state.adj.wc = state.wlStart.wc + (cy - state.dragStart.y) * 1.0;
    loadCurrentFrame();
  } else if (state.tool === "line") {
    state.draftAnn = {
      type: "line",
      x1: state.dragStart.ix,
      y1: state.dragStart.iy,
      x2: ix,
      y2: iy,
      label: formatDistance(ix - state.dragStart.ix, iy - state.dragStart.iy),
      color: "#00e5ff",
    };
    drawCanvas();
  } else if (state.tool === "ellipse") {
    state.draftAnn = {
      type: "ellipse",
      x1: state.dragStart.ix,
      y1: state.dragStart.iy,
      x2: ix,
      y2: iy,
      label: formatEllipseArea(Math.abs(ix - state.dragStart.ix) / 2, Math.abs(iy - state.dragStart.iy) / 2),
      color: "#58e68d",
    };
    drawCanvas();
  } else if (state.tool === "arrow") {
    state.draftAnn = {
      type: "arrow",
      x1: state.dragStart.ix,
      y1: state.dragStart.iy,
      x2: ix,
      y2: iy,
      label: "",
      color: "#ff7b72",
    };
    drawCanvas();
  }
});

window.addEventListener("mouseup", () => {
  if (!state.dragging) return;
  state.dragging = false;
  if (state.draftAnn && state.tool !== "angle") {
    state.annotations.push(state.draftAnn);
    state.draftAnn = null;
    drawCanvas();
  }
});

canvas.addEventListener("wheel", (e) => {
  e.preventDefault();
  const factor = e.deltaY < 0 ? 1.1 : 0.9;
  state.zoom = Math.max(0.25, Math.min(8, state.zoom * factor));
  drawCanvas();
});

// Toolbar Buttons
$$(".tool-btn[data-tool]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.tool = btn.dataset.tool;
    $$(".tool-btn[data-tool]").forEach((b) => b.classList.toggle("active", b === btn));
  });
});

$("#btn-undo-ann").addEventListener("click", () => {
  state.annotations.pop();
  drawCanvas();
});
$("#btn-clear-ann").addEventListener("click", () => {
  state.annotations = [];
  drawCanvas();
});
$("#btn-rotate").addEventListener("click", () => {
  state.adj.rotate = (state.adj.rotate + 90) % 360;
  loadCurrentFrame();
});
$("#btn-fliph").addEventListener("click", () => {
  state.adj.flip_h = !state.adj.flip_h;
  loadCurrentFrame();
});
$("#btn-flipv").addEventListener("click", () => {
  state.adj.flip_v = !state.adj.flip_v;
  loadCurrentFrame();
});
$("#btn-invert").addEventListener("click", () => {
  state.adj.invert = !state.adj.invert;
  loadCurrentFrame();
});
$("#select-colormap").addEventListener("change", (e) => {
  state.adj.colormap = e.target.value;
  loadCurrentFrame();
});
$("#range-brightness").addEventListener("input", (e) => {
  state.adj.brightness = Number(e.target.value);
  loadCurrentFrame();
});
$("#range-contrast").addEventListener("input", (e) => {
  state.adj.contrast = Number(e.target.value);
  loadCurrentFrame();
});
$("#btn-reset-view").addEventListener("click", () => {
  state.zoom = 1;
  state.panX = 0;
  state.panY = 0;
  state.adj = {
    wc: state.currentInstance?.window_center ?? null,
    ww: state.currentInstance?.window_width ?? null,
    invert: false,
    rotate: 0,
    flip_h: false,
    flip_v: false,
    brightness: 1.0,
    contrast: 1.0,
    colormap: "none",
  };
  $("#range-brightness").value = 1.0;
  $("#range-contrast").value = 1.0;
  $("#select-colormap").value = "none";
  loadCurrentFrame();
});

// Cine Loop
function stopCine() {
  if (state.cineTimer) {
    clearInterval(state.cineTimer);
    state.cineTimer = null;
  }
  $("#btn-cine-play").textContent = "▶ Play Cine";
}

$("#btn-cine-play").addEventListener("click", () => {
  if (!state.currentInstance) return;
  if (state.cineTimer) {
    stopCine();
    return;
  }
  const nFrames = Number(state.currentInstance.number_of_frames || 1);
  $("#btn-cine-play").textContent = "⏸ Pause";
  state.cineTimer = setInterval(() => {
    state.frameIndex = (state.frameIndex + 1) % nFrames;
    $("#cine-scrubber").value = state.frameIndex;
    $("#cine-frame-label").textContent = `${state.frameIndex + 1} / ${nFrames}`;
    loadCurrentFrame();
  }, 110);
});

$("#cine-scrubber").addEventListener("input", (e) => {
  stopCine();
  state.frameIndex = Number(e.target.value);
  const nFrames = Number(state.currentInstance?.number_of_frames || 1);
  $("#cine-frame-label").textContent = `${state.frameIndex + 1} / ${nFrames}`;
  loadCurrentFrame();
});

// Save & Export
$("#btn-save-edits").addEventListener("click", async () => {
  if (!state.currentInstance) return;
  await api(`/api/instances/${encodeURIComponent(state.currentInstance.sop_instance_uid)}/edits`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ annotations: state.annotations, adjustments: state.adj }),
  });
  state.currentInstance.annotations = state.annotations;
  state.currentInstance.adjustments = state.adj;
  toast("Annotations & image adjustments saved.");
});

$("#btn-export-dcm").addEventListener("click", async () => {
  if (!state.currentInstance) return;
  await $("#btn-save-edits").click();
  window.open(`/api/instances/${encodeURIComponent(state.currentInstance.sop_instance_uid)}/export.dcm?burn=true`, "_blank");
});

$("#btn-export-png").addEventListener("click", async () => {
  if (!state.currentInstance) return;
  await $("#btn-save-edits").click();
  window.open(`/api/instances/${encodeURIComponent(state.currentInstance.sop_instance_uid)}/export.png?frame_index=${state.frameIndex}`, "_blank");
});

$("#btn-export-pdf").addEventListener("click", () => {
  if (!state.currentStudy) return;
  window.open(`/api/studies/${encodeURIComponent(state.currentStudy.study_instance_uid)}/report.pdf`, "_blank");
});

$("#study-meta-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.currentStudy) return;
  const fd = new FormData(e.target);
  const payload = Object.fromEntries(fd.entries());
  await api(`/api/studies/${encodeURIComponent(state.currentStudy.study_instance_uid)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  Object.assign(state.currentStudy, payload);
  drawCanvas();
  loadStudies();
  toast("Patient information & clinical notes saved.");
});

// --- Logs ---
async function loadLogs() {
  const data = await api("/api/logs?limit=120");
  const tbody = $("#logs-tbody");
  tbody.innerHTML = "";
  (data.logs || []).forEach((l) => {
    const cls = l.status === "OK" ? "badge-ok" : l.status === "ERROR" ? "badge-err" : "badge-warn";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${l.timestamp}</td>
      <td><strong>${l.event_type}</strong></td>
      <td><span class="badge ${cls}">${l.status}</span></td>
      <td>${l.remote_ae || "-"}</td>
      <td>${l.remote_ip || "-"}</td>
      <td>${l.message}</td>
    `;
    tbody.appendChild(tr);
  });
}
$("#btn-refresh-logs").addEventListener("click", loadLogs);

// Init
loadStatus();
loadStudies();
connectWebSocket();
