const state = {
  user: null,
  ws: null,
  unreadStudies: new Set(),
  unreadInstances: new Set(),
  studies: [],
  worklistPage: 1,
  worklistTotal: 0,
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
  if (res.status === 401 && !url.startsWith("/api/auth/login")) {
    showLogin();
    throw new Error("Authentication required");
  }
  if (!res.ok) {
    const txt = await res.text();
    throw new Error(txt || `HTTP ${res.status}`);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return res.json();
  return res;
}

function hasScreen(screen) {
  if (!state.user) return false;
  if (state.user.is_admin) return true;
  return (state.user.screens || []).includes(screen);
}

function hasRight(right) {
  if (!state.user) return false;
  if (state.user.is_admin) return true;
  return (state.user.rights || []).includes(right);
}

function switchTab(tabName) {
  $$(".nav-step").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
  if (tabName === "logs") loadLogs();
  if (tabName === "network") loadStatus();
  if (tabName === "admin") loadAdminPanel();
  if (tabName === "masters") loadDiagnosisMasters();
  if (tabName === "report-layout") loadReportLayout();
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

// --- WebSocket Live Updates & Incoming Image Popup ---
function updateNotifBadge() {
  const pill = $("#notif-pill");
  if (!pill) return;
  const count = state.unreadStudies.size;
  pill.classList.toggle("hidden", count === 0);
  pill.textContent = `🔔 ${count} New`;
}

function playIncomingChime() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(784, ctx.currentTime);
    osc.frequency.setValueAtTime(1046, ctx.currentTime + 0.12);
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.35);
  } catch {}
}

function showIncomingAlert(info) {
  const container = $("#incoming-alert-container");
  if (!container) return;
  const card = document.createElement("div");
  card.className = "incoming-alert";
  const nowStr = new Date().toLocaleTimeString();
  card.innerHTML = `
    <div class="incoming-alert-hdr">
      <span>📥 New DICOM Image Received</span>
      <button type="button" class="tour-x" title="Dismiss">&times;</button>
    </div>
    <div class="incoming-alert-body">
      <strong>Patient:</strong> ${info.patient_name || "Unknown"}<br/>
      <strong>Modality:</strong> ${info.modality || "US"} &nbsp;•&nbsp; <strong>Time:</strong> ${nowStr}
    </div>
    <div class="incoming-alert-actions">
      <button type="button" class="btn btn-secondary btn-sm btn-alert-dismiss">Dismiss</button>
      ${hasScreen("viewer") ? '<button type="button" class="btn btn-primary btn-sm btn-alert-open">Open Image</button>' : ""}
    </div>
  `;
  const removeCard = () => card.remove();
  card.querySelector(".tour-x").addEventListener("click", removeCard);
  card.querySelector(".btn-alert-dismiss").addEventListener("click", removeCard);
  const openBtn = card.querySelector(".btn-alert-open");
  if (openBtn) {
    openBtn.addEventListener("click", () => {
      removeCard();
      openStudy(info.study_instance_uid, true);
    });
  }
  container.prepend(card);
  // Keep at most 4 alert cards stacked
  while (container.children.length > 4) container.lastChild.remove();
}

$("#notif-pill")?.addEventListener("click", () => {
  if (hasScreen("worklist")) switchTab("studies");
});

function connectWebSocket() {
  if (!state.user) return;
  if (state.ws) {
    try { state.ws.close(); } catch {}
  }
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  state.ws = ws;
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "new_image") {
        state.unreadStudies.add(msg.data.study_instance_uid);
        if (msg.data.sop_instance_uid) state.unreadInstances.add(msg.data.sop_instance_uid);
        updateNotifBadge();
        showIncomingAlert(msg.data);
        playIncomingChime();
        if (hasScreen("worklist")) loadStudies();
        if (state.currentStudy && state.currentStudy.study_instance_uid === msg.data.study_instance_uid) {
          openStudy(state.currentStudy.study_instance_uid, false);
        }
      } else if (msg.type === "study_fetched") {
        toast("Study fetched from imaging machine!");
        if (hasScreen("worklist")) loadStudies();
      }
    } catch {}
  };
  ws.onclose = () => {
    if (state.user) setTimeout(connectWebSocket, 3000);
  };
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

    const banner = $("#connector-status-banner");
    if (banner) {
      banner.classList.remove("hidden", "ok", "warn");
      if (data.scp.running) {
        banner.classList.add("ok");
        banner.innerHTML = `✅ <strong>DICOM Connector Ready:</strong> Listening on <code>${ips}</code> (AE Title: <code>${cfg.dicom_scp_ae_title}</code>, Port: <code>${cfg.dicom_scp_port}</code>). Configure your scanner's <strong>Dicom</strong> screen to send to this IP &amp; Port.`;
      } else {
        banner.classList.add("warn");
        banner.innerHTML = `⚠️ <strong>DICOM Connector Stopped:</strong> ${data.scp.last_error || "Port unavailable. Change Local DICOM Port and click Save & Restart DICOM SCP."}`;
      }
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
  box.textContent = "Testing TCP & DICOM C-ECHO to imaging machine...";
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
  const banner = $("#connector-status-banner");
  banner.classList.remove("hidden", "ok", "warn");
  if (res.ping_reachable) {
    banner.classList.add("ok");
    banner.innerHTML = `✅ <strong>Connector Reachable:</strong> Scanner (<code>${res.ge_machine_ip}</code>) is reachable on the network from this PC (<code>${res.recommended_pc_ip}</code>). Click <strong>Test Connection (C-ECHO)</strong> to verify DICOM.`;
  } else {
    banner.classList.add("warn");
    banner.innerHTML = `⚠️ <strong>Machine Not Reachable:</strong> Could not reach scanner at <code>${res.ge_machine_ip}</code> from this PC (<code>${res.recommended_pc_ip}</code>). Verify both devices are powered on and connected to the same LAN.`;
  }
});

$("#btn-query-machine").addEventListener("click", async () => {
  const list = $("#machine-studies-list");
  list.innerHTML = `<div class="muted">Querying imaging machine via C-FIND...</div>`;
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
        toast("Fetching study from imaging machine...");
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

// --- Studies Worklist (with Hospital, Date & Modality Grouping, Row Click) ---
function _formatStudyDate(raw) {
  const s = (raw || "").trim();
  if (/^\d{8}$/.test(s)) return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`;
  return s || "Unknown Date";
}

function _buildStudyRow(s) {
  const isNew = state.unreadStudies.has(s.study_instance_uid);
  const hospital = (s.institution_name || "").trim() || (s.calling_ae_title || "").trim() || "-";
  const tr = document.createElement("tr");
  tr.className = isNew ? "study-row new-row" : "study-row";
  tr.title = hasScreen("viewer") ? "Click row to open in Viewer & Editor" : "";
  tr.innerHTML = `
    <td><strong>${s.patient_name || "Unknown"}</strong>${isNew ? '<span class="badge-new">NEW</span>' : ""}</td>
    <td>${s.patient_id || "-"}</td>
    <td>${hospital}</td>
    <td>${s.patient_sex || "-"} / ${s.patient_birth_date || "-"}</td>
    <td>${_formatStudyDate(s.study_date)}</td>
    <td>${s.study_description || "-"}</td>
    <td><span class="badge">${s.modality || "US"}</span></td>
    <td>${s.image_count || 0} ${s.cine_count ? `(${s.cine_count} cine)` : ""}</td>
    <td>${s.calling_ae_title || "-"} <span class="muted">${s.source_ip || ""}</span></td>
    <td style="display:flex;gap:6px;">
      <button type="button" class="btn btn-secondary btn-sm btn-pdf-row">PDF</button>
      ${hasRight("delete") ? '<button class="btn btn-danger btn-sm btn-del">Del</button>' : ""}
    </td>
  `;
  if (hasScreen("viewer")) {
    tr.addEventListener("click", () => openStudy(s.study_instance_uid, true));
  }
  const pdfBtn = tr.querySelector(".btn-pdf-row");
  if (pdfBtn) {
    pdfBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      openPdfPreview(
        `/api/studies/${encodeURIComponent(s.study_instance_uid)}/report.pdf`,
        `Radiology Report — ${s.patient_name || "Patient"}`,
        `${(s.patient_name || "Patient").replace(/\s+/g, "_")}_Report.pdf`
      );
    });
  }
  const delBtn = tr.querySelector(".btn-del");
  if (delBtn) {
    delBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!confirm(`Delete study for ${s.patient_name}?`)) return;
      await api(`/api/studies/${encodeURIComponent(s.study_instance_uid)}`, { method: "DELETE" });
      toast("Study deleted.");
      loadStudies();
    });
  }
  return tr;
}

async function loadStudies() {
  const groupBy = $("#study-group-by")?.value || "date_modality";
  const pageSize = Number($("#study-page-size")?.value || 100);
  const p = new URLSearchParams({
    patient_id: $("#f-patient-id")?.value.trim() || "",
    patient_name: $("#f-patient-name")?.value.trim() || "",
    hospital: $("#f-hospital")?.value.trim() || "",
    study_date: $("#f-study-date")?.value.trim() || "",
    description: $("#f-description")?.value.trim() || "",
    page: String(state.worklistPage || 1),
    page_size: String(pageSize),
  });
  const data = await api(`/api/studies?${p.toString()}`);
  state.studies = data.studies || [];
  state.worklistTotal = Number(data.total || 0);
  const totalPages = Math.max(1, Math.ceil(state.worklistTotal / pageSize));
  if (state.worklistPage > totalPages) state.worklistPage = totalPages;

  if ($("#study-page-info")) {
    $("#study-page-info").textContent = `Page ${state.worklistPage} of ${totalPages} (${state.worklistTotal} studies)`;
  }
  if ($("#btn-page-prev")) $("#btn-page-prev").disabled = state.worklistPage <= 1;
  if ($("#btn-page-next")) $("#btn-page-next").disabled = state.worklistPage >= totalPages;

  const tbody = $("#studies-tbody");
  if (!state.studies.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-cell">No matching studies found.</td></tr>`;
    return;
  }
  tbody.innerHTML = "";

  if (groupBy === "none") {
    state.studies.forEach((s) => tbody.appendChild(_buildStudyRow(s)));
    return;
  }

  if (groupBy === "date_modality") {
    const byDate = new Map();
    state.studies.forEach((s) => {
      const dKey = _formatStudyDate(s.study_date);
      if (!byDate.has(dKey)) byDate.set(dKey, []);
      byDate.get(dKey).push(s);
    });
    const sortedDates = Array.from(byDate.keys()).sort((a, b) => b.localeCompare(a));
    sortedDates.forEach((dateKey) => {
      const dateList = byDate.get(dateKey);
      const hdr = document.createElement("tr");
      hdr.className = "group-hdr-row";
      hdr.innerHTML = `<td colspan="10">📅 Date: ${dateKey} (${dateList.length} ${dateList.length === 1 ? "study" : "studies"})</td>`;
      tbody.appendChild(hdr);

      const byMod = new Map();
      dateList.forEach((s) => {
        const mKey = (s.modality || "US").toUpperCase();
        if (!byMod.has(mKey)) byMod.set(mKey, []);
        byMod.get(mKey).push(s);
      });
      Array.from(byMod.keys()).sort().forEach((modKey) => {
        const modList = byMod.get(modKey);
        const sub = document.createElement("tr");
        sub.className = "subgroup-hdr-row";
        sub.innerHTML = `<td colspan="10">🩻 Modality: ${modKey} (${modList.length})</td>`;
        tbody.appendChild(sub);
        modList.forEach((s) => tbody.appendChild(_buildStudyRow(s)));
      });
    });
    return;
  }

  const groups = new Map();
  state.studies.forEach((s) => {
    let key = "";
    if (groupBy === "date") key = `📅 ${_formatStudyDate(s.study_date)}`;
    else if (groupBy === "modality") key = `🩻 Modality: ${(s.modality || "US").toUpperCase()}`;
    else if (groupBy === "hospital") key = `🏥 Hospital: ${(s.institution_name || s.calling_ae_title || "Unknown").trim()}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(s);
  });
  Array.from(groups.keys()).sort().forEach((k) => {
    const list = groups.get(k);
    const hdr = document.createElement("tr");
    hdr.className = "group-hdr-row";
    hdr.innerHTML = `<td colspan="10">${k} (${list.length})</td>`;
    tbody.appendChild(hdr);
    list.forEach((s) => tbody.appendChild(_buildStudyRow(s)));
  });
}

$("#btn-refresh-studies").addEventListener("click", loadStudies);
$("#study-group-by")?.addEventListener("change", () => loadStudies());
["#f-patient-id", "#f-patient-name", "#f-hospital", "#f-study-date", "#f-description"].forEach((sel) => {
  $(sel)?.addEventListener("input", () => {
    state.worklistPage = 1;
    loadStudies();
  });
});
$("#btn-clear-filters")?.addEventListener("click", () => {
  ["#f-patient-id", "#f-patient-name", "#f-hospital", "#f-study-date", "#f-description"].forEach((sel) => {
    if ($(sel)) $(sel).value = "";
  });
  state.worklistPage = 1;
  loadStudies();
});
$("#study-page-size")?.addEventListener("change", () => {
  state.worklistPage = 1;
  loadStudies();
});
$("#btn-page-prev")?.addEventListener("click", () => {
  if (state.worklistPage > 1) {
    state.worklistPage -= 1;
    loadStudies();
  }
});
$("#btn-page-next")?.addEventListener("click", () => {
  const pageSize = Number($("#study-page-size")?.value || 100);
  const totalPages = Math.max(1, Math.ceil(state.worklistTotal / pageSize));
  if (state.worklistPage < totalPages) {
    state.worklistPage += 1;
    loadStudies();
  }
});

// Top Nav Hover Edge Auto-Slide (no ugly scrollbar)
(() => {
  const nav = $("#main-nav");
  if (!nav) return;
  let scrollDir = 0;
  let rafId = null;
  function tick() {
    if (scrollDir !== 0) {
      nav.scrollLeft += scrollDir * 6;
      rafId = requestAnimationFrame(tick);
    } else {
      rafId = null;
    }
  }
  nav.addEventListener("mousemove", (e) => {
    const rect = nav.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const edge = Math.min(70, rect.width * 0.22);
    if (nav.scrollWidth <= nav.clientWidth) {
      scrollDir = 0;
      return;
    }
    if (x < edge) scrollDir = -1;
    else if (x > rect.width - edge) scrollDir = 1;
    else scrollDir = 0;
    if (scrollDir !== 0 && !rafId) rafId = requestAnimationFrame(tick);
  });
  nav.addEventListener("mouseleave", () => { scrollDir = 0; });
})();

async function uploadSelectedDicomFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  toast("Uploading & processing DICOM...");
  const res = await fetch("/api/studies/upload", { method: "POST", body: fd }).then((r) => r.json());
  const count = res.imported?.length || 0;
  const modLabel = res.imported?.[0]?.modality_label || res.imported?.[0]?.modality || "DICOM";
  toast(count ? `Detected ${modLabel}: imported ${count} image(s) under 1 patient study.` : "No valid DICOM files found.");
  await loadStudies();
  if (res.imported?.length) {
    openStudy(res.imported[0].study_instance_uid, true);
  }
}

$("#btn-upload-menu")?.addEventListener("click", (e) => {
  e.stopPropagation();
  $("#upload-menu-dropdown")?.classList.toggle("hidden");
});
document.addEventListener("click", (e) => {
  if (!e.target.closest("#btn-upload-wrap")) {
    $("#upload-menu-dropdown")?.classList.add("hidden");
  }
});
$("#btn-upload-single")?.addEventListener("click", () => {
  $("#upload-menu-dropdown")?.classList.add("hidden");
  $("#dcm-upload-single")?.click();
});
$("#btn-upload-zip")?.addEventListener("click", () => {
  $("#upload-menu-dropdown")?.classList.add("hidden");
  $("#dcm-upload-zip")?.click();
});
$("#dcm-upload-single")?.addEventListener("change", async (e) => {
  await uploadSelectedDicomFiles(e.target.files);
  e.target.value = "";
});
$("#dcm-upload-zip")?.addEventListener("change", async (e) => {
  await uploadSelectedDicomFiles(e.target.files);
  e.target.value = "";
});

// --- Open Study & Viewer ---
async function openStudy(studyUid, switchToViewer = true) {
  if (switchToViewer) {
    state.unreadStudies.delete(studyUid);
    updateNotifBadge();
    if (hasScreen("worklist")) loadStudies();
  }
  const study = await api(`/api/studies/${encodeURIComponent(studyUid)}`);
  state.currentStudy = study;

  const form = $("#study-meta-form");
  for (const el of form.elements) {
    if (el.name && study[el.name] !== undefined) el.value = study[el.name] || "";
  }

  // Always load ALL active Diagnosis Master templates into dropdown above Doctor Findings
  const masterSel = $("#select-diagnosis-master");
  if (masterSel) {
    try {
      const mData = await api("/api/diagnosis-masters?active_only=true");
      state.crMasters = mData.masters || [];
      masterSel.innerHTML = `<option value="">-- Select Diagnosis Template --</option>`;
      state.crMasters.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m.id;
        opt.textContent = `${m.name} (${m.modality_type})`;
        masterSel.appendChild(opt);
      });
    } catch {}
  }

  const strip = $("#filmstrip-list");
  strip.innerHTML = "";
  const instances = study.instances || [];
  const seriesList = study.series || [];

  // Group instances by Series / Phase (Plain, Arterial, Venous, Delayed, T1, T2, etc.)
  const groupsMap = new Map();
  seriesList.forEach((s) => {
    groupsMap.set(s.series_instance_uid, {
      series_instance_uid: s.series_instance_uid,
      series_number: s.series_number || "1",
      series_description: s.series_description || `Series ${s.series_number || 1}`,
      modality: s.modality || study.modality || "CT",
      instances: [],
    });
  });
  instances.forEach((inst) => {
    const suid = inst.series_instance_uid || "__default__";
    if (!groupsMap.has(suid)) {
      groupsMap.set(suid, {
        series_instance_uid: suid,
        series_number: "1",
        series_description: study.study_description || "Series 1",
        modality: study.modality || "CT",
        instances: [],
      });
    }
    groupsMap.get(suid).instances.push(inst);
  });
  const seriesGroups = Array.from(groupsMap.values()).filter((g) => g.instances.length > 0);
  state.seriesGroups = seriesGroups;
  state.activeSeriesUid = seriesGroups[0]?.series_instance_uid || null;

  const isMultiPhaseOrStack = seriesGroups.length > 1 || instances.length > 8;
  $("#filmstrip-count").textContent = isMultiPhaseOrStack ? `${seriesGroups.length} Phases` : instances.length;

  if (isMultiPhaseOrStack) {
    // RadiAnt / Stradus style: 1 Series/Phase card per phase instead of cluttering with 350 individual slices
    seriesGroups.forEach((grp, gIdx) => {
      const first = grp.instances[0];
      const div = document.createElement("div");
      div.className = `thumb-item ${gIdx === 0 ? "active" : ""}`;
      div.dataset.seriesUid = grp.series_instance_uid;
      div.innerHTML = `
        <img src="/api/instances/${encodeURIComponent(first.sop_instance_uid)}/frame/0" alt="Phase" />
        <div class="thumb-meta">
          <span>Se ${grp.series_number}: ${grp.series_description.slice(0, 14)}</span>
          <span>${grp.instances.length} im</span>
        </div>
      `;
      div.addEventListener("click", () => {
        state.activeSeriesUid = grp.series_instance_uid;
        $$("#filmstrip-list .thumb-item").forEach((t) => t.classList.toggle("active", t.dataset.seriesUid === grp.series_instance_uid));
        selectInstance(grp.instances[0]);
      });
      strip.appendChild(div);
    });
  } else {
    instances.forEach((inst, idx) => {
      const isNewInst = state.unreadInstances.has(inst.sop_instance_uid);
      const div = document.createElement("div");
      div.className = isNewInst ? "thumb-item thumb-unseen" : "thumb-item";
      div.dataset.uid = inst.sop_instance_uid;
      div.innerHTML = `
        ${isNewInst ? '<span class="thumb-new-tag">NEW</span>' : ""}
        <img src="/api/instances/${encodeURIComponent(inst.sop_instance_uid)}/frame/0" alt="Frame" />
        <div class="thumb-meta">
          <span>#${inst.instance_number || idx + 1}</span>
          <span>${inst.number_of_frames > 1 ? `🎬 ${inst.number_of_frames}f` : `${inst.columns}×${inst.rows}`}</span>
        </div>
      `;
      div.addEventListener("click", () => selectInstance(inst));
      strip.appendChild(div);
    });
  }

  // Enable/disable Phases button when >= 2 phases exist
  const phBtn = $("#btn-phases-toggle");
  if (phBtn) phBtn.classList.toggle("hidden", seriesGroups.length < 2);
  if (typeof phasesState !== "undefined" && phasesState.active) {
    phasesState.active = false;
    $("#phases-view")?.classList.add("hidden");
    phBtn?.classList.remove("active");
  }

  if (switchToViewer) switchTab("viewer");
  if (instances.length) selectInstance(instances[0]);
}

function syncAdjustmentSliders(pMin = null, pMax = null) {
  const wcEl = $("#range-wc");
  const wwEl = $("#range-ww");
  if (pMin !== null && pMax !== null && pMax > pMin) {
    const span = Math.max(256, Math.ceil(pMax - pMin));
    wcEl.min = Math.floor(pMin);
    wcEl.max = Math.ceil(pMax);
    wwEl.min = 1;
    wwEl.max = Math.ceil(span * 1.5);
  }
  const wcVal = Math.round(state.adj.wc ?? 128);
  const wwVal = Math.round(state.adj.ww ?? 256);
  if (wcVal > Number(wcEl.max)) wcEl.max = wcVal * 2;
  if (wcVal < Number(wcEl.min)) wcEl.min = wcVal;
  if (wwVal > Number(wwEl.max)) wwEl.max = wwVal * 2;
  wcEl.value = wcVal;
  wwEl.value = wwVal;
  $("#val-wc").textContent = wcVal;
  $("#val-ww").textContent = wwVal;
  $("#range-brightness").value = state.adj.brightness;
  $("#range-contrast").value = state.adj.contrast;
  $("#val-brightness").textContent = Number(state.adj.brightness).toFixed(2);
  $("#val-contrast").textContent = Number(state.adj.contrast).toFixed(2);
}

let _syncPostTimer = null;
let _tagsFetchTimer = null;
const _autoWinCache = {};

async function selectInstance(inst, fastScroll = false) {
  stopCine();
  state.unreadInstances.delete(inst.sop_instance_uid);
  state.currentInstance = inst;
  if (state.currentStudy && state.user) {
    clearTimeout(_syncPostTimer);
    const studyUid = state.currentStudy.study_instance_uid;
    const sopUid = inst.sop_instance_uid;
    _syncPostTimer = setTimeout(() => {
      fetch("/api/sync/state", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ study_uid: studyUid, sop_uid: sopUid, frame_index: 0 }),
      }).catch(() => {});
    }, fastScroll ? 250 : 0);
  }
  state.frameIndex = 0;
  if (!fastScroll) {
    state.zoom = 1;
    state.panX = 0;
    state.panY = 0;
  }
  state.annotations = Array.isArray(inst.annotations) ? JSON.parse(JSON.stringify(inst.annotations)) : [];
  state.anglePts = [];

  const adj = inst.adjustments || {};
  const hasSavedWl = adj.wc !== undefined && adj.wc !== null && adj.ww !== undefined && adj.ww !== null;
  if (!fastScroll || state.adj.wc === null || state.adj.ww === null || hasSavedWl) {
    state.adj = {
      wc: hasSavedWl ? adj.wc : inst.window_center ?? state.adj.wc ?? null,
      ww: hasSavedWl ? adj.ww : inst.window_width ?? state.adj.ww ?? null,
      invert: Boolean(adj.invert),
      rotate: Number(adj.rotate || 0),
      flip_h: Boolean(adj.flip_h),
      flip_v: Boolean(adj.flip_v),
      brightness: Number(adj.brightness || 1.0),
      contrast: Number(adj.contrast || 1.0),
      colormap: adj.colormap || "none",
    };
  }

  let pMin = 0;
  let pMax = 255;
  const cachedAw = _autoWinCache[inst.sop_instance_uid];
  if (cachedAw) {
    state.autoWin = cachedAw;
    pMin = cachedAw.min;
    pMax = cachedAw.max;
    if (!hasSavedWl && (pMax - pMin > 300 || state.adj.wc === null || state.adj.ww === null)) {
      state.adj.wc = cachedAw.wc;
      state.adj.ww = cachedAw.ww;
    }
  } else if (!fastScroll) {
    try {
      const aw = await api(`/api/instances/${encodeURIComponent(inst.sop_instance_uid)}/auto-window`);
      _autoWinCache[inst.sop_instance_uid] = aw;
      state.autoWin = aw;
      pMin = aw.min;
      pMax = aw.max;
      // If no custom W/L saved (or old DB stored default 128/256 for a high-bit CR image), use auto-window
      if (!hasSavedWl && (pMax - pMin > 300 || state.adj.wc === null || state.adj.ww === null)) {
        state.adj.wc = aw.wc;
        state.adj.ww = aw.ww;
      }
    } catch {}
  }

  $("#select-colormap").value = state.adj.colormap;
  syncAdjustmentSliders(pMin, pMax);

  $$(".thumb-item").forEach((el) => {
    const isSel = el.dataset.uid === inst.sop_instance_uid;
    el.classList.toggle("active", isSel);
    if (isSel) {
      el.classList.remove("thumb-unseen");
      el.querySelector(".thumb-new-tag")?.remove();
    }
  });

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
  clearTimeout(_tagsFetchTimer);
  _tagsFetchTimer = setTimeout(() => loadInstanceTags(inst.sop_instance_uid), fastScroll ? 250 : 0);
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

// Mouse & Touch Interactions
function _touchToMouse(type, touchEvent) {
  const t = touchEvent.touches[0] || touchEvent.changedTouches[0];
  if (!t) return;
  canvas.dispatchEvent(new MouseEvent(type, { clientX: t.clientX, clientY: t.clientY, bubbles: true }));
}
canvas.addEventListener("touchstart", (e) => { e.preventDefault(); _touchToMouse("mousedown", e); }, { passive: false });
canvas.addEventListener("touchmove", (e) => { e.preventDefault(); _touchToMouse("mousemove", e); }, { passive: false });
canvas.addEventListener("touchend", (e) => { e.preventDefault(); _touchToMouse("mouseup", e); }, { passive: false });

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
  } else if (state.tool === "scroll") {
    const dy = cy - state.dragStart.y;
    if (Math.abs(dy) >= 10) {
      stepSliceOrFrame(dy > 0 ? 1 : -1);
      state.dragStart.y = cy;
    }
  } else if (state.tool === "wl") {
    const step = Math.max(1, state.wlStart.ww * 0.005);
    state.adj.ww = Math.max(1, state.wlStart.ww + (cx - state.dragStart.x) * step);
    state.adj.wc = state.wlStart.wc + (cy - state.dragStart.y) * step;
    syncAdjustmentSliders();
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
  const totalInst = state.currentStudy?.instances?.length || 0;
  if (state.tool === "scroll" || (totalInst > 1 && !e.ctrlKey && !e.shiftKey)) {
    const mult = Math.max(1, Math.round(Math.abs(e.deltaY) / 50)) * (e.shiftKey ? 4 : 1);
    stepSliceOrFrame((e.deltaY > 0 ? 1 : -1) * mult, true);
    return;
  }
  const factor = e.deltaY < 0 ? 1.1 : 0.9;
  state.zoom = Math.max(0.25, Math.min(8, state.zoom * factor));
  drawCanvas();
});

function stepSliceOrFrame(delta, fastScroll = false) {
  if (!state.currentStudy) return;
  if (state.currentInstance && (state.currentInstance.number_of_frames || 1) > 1) {
    const maxF = state.currentInstance.number_of_frames - 1;
    const nextF = Math.max(0, Math.min(maxF, state.frameIndex + delta));
    if (nextF !== state.frameIndex) {
      state.frameIndex = nextF;
      const sc = $("#cine-scrubber");
      if (sc) sc.value = String(nextF);
      const lbl = $("#cine-frame-label");
      if (lbl) lbl.textContent = `${nextF + 1} / ${maxF + 1}`;
      loadCurrentFrame();
    }
    return;
  }
  const activeGrp = (state.seriesGroups || []).find((g) => g.series_instance_uid === state.activeSeriesUid);
  const insts = activeGrp?.instances?.length ? activeGrp.instances : (state.currentStudy.instances || []);
  if (insts.length > 1 && state.currentInstance) {
    const curIdx = insts.findIndex((x) => x.sop_instance_uid === state.currentInstance.sop_instance_uid);
    const nextIdx = Math.max(0, Math.min(insts.length - 1, curIdx + delta));
    if (nextIdx !== curIdx) {
      selectInstance(insts[nextIdx], fastScroll);
    }
  }
}

// --- Combined Multi-Phase Overlay & Synced Grid View (Plain / Arterial / Venous / Delayed) ---
const phasesState = {
  active: false,
  mode: "overlay", // overlay | grid
  sliceIdx: 0,
};

function renderPhasesView() {
  if (!phasesState.active || !state.seriesGroups?.length) return;
  const groups = state.seriesGroups;
  const maxSlices = Math.max(...groups.map((g) => g.instances.length), 1);
  phasesState.sliceIdx = Math.max(0, Math.min(maxSlices - 1, phasesState.sliceIdx));
  $("#phase-slice-lbl").textContent = `Slice ${phasesState.sliceIdx + 1} / ${maxSlices}`;

  const ovStage = $("#phase-overlay-stage");
  const syncGrid = $("#phase-sync-grid");
  const ovCtrls = $("#phase-overlay-controls");

  if (phasesState.mode === "overlay") {
    ovStage.classList.remove("hidden");
    ovCtrls.classList.remove("hidden");
    syncGrid.classList.add("hidden");
    const idxA = parseInt($("#phase-sel-a").value || "0", 10);
    const idxB = parseInt($("#phase-sel-b").value || "1", 10);
    const gA = groups[idxA] || groups[0];
    const gB = groups[idxB] || groups[Math.min(1, groups.length - 1)];
    const instA = gA.instances[Math.min(phasesState.sliceIdx, gA.instances.length - 1)];
    const instB = gB.instances[Math.min(phasesState.sliceIdx, gB.instances.length - 1)];
    const alpha = (Number($("#phase-blend-range").value || 50)) / 100.0;
    $("#phase-blend-val").textContent = `${Math.round(alpha * 100)}%`;

    const imgA = new Image();
    const imgB = new Image();
    let loaded = 0;
    const drawBlend = () => {
      if (++loaded < 2) return;
      const cv = $("#phase-overlay-canvas");
      const rect = ovStage.getBoundingClientRect();
      cv.width = Math.max(200, Math.floor(rect.width));
      cv.height = Math.max(200, Math.floor(rect.height));
      const ctx = cv.getContext("2d");
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, cv.width, cv.height);
      const scale = Math.min(cv.width / imgA.width, cv.height / imgA.height);
      const dw = imgA.width * scale, dh = imgA.height * scale;
      const dx = (cv.width - dw) / 2, dy = (cv.height - dh) / 2;
      ctx.globalAlpha = 1.0;
      ctx.drawImage(imgA, dx, dy, dw, dh);
      ctx.globalAlpha = alpha;
      ctx.drawImage(imgB, dx, dy, dw, dh);
      ctx.globalAlpha = 1.0;
      ctx.fillStyle = "#38bdf8";
      ctx.font = "bold 12px Segoe UI, sans-serif";
      ctx.fillText(`Base: ${gA.series_description}  +  Overlay (${Math.round(alpha * 100)}%): ${gB.series_description}`, 12, 22);
    };
    imgA.onload = drawBlend;
    imgB.onload = drawBlend;
    imgA.src = `/api/instances/${encodeURIComponent(instA.sop_instance_uid)}/frame/0`;
    imgB.src = `/api/instances/${encodeURIComponent(instB.sop_instance_uid)}/frame/0`;
  } else {
    ovStage.classList.add("hidden");
    ovCtrls.classList.add("hidden");
    syncGrid.classList.remove("hidden");
    syncGrid.innerHTML = groups.map((g) => {
      const inst = g.instances[Math.min(phasesState.sliceIdx, g.instances.length - 1)];
      return `
        <div class="phase-cell">
          <span class="mpr-tag">Se ${g.series_number}: ${g.series_description} (${Math.min(phasesState.sliceIdx + 1, g.instances.length)}/${g.instances.length})</span>
          <img src="/api/instances/${encodeURIComponent(inst.sop_instance_uid)}/frame/0" alt="${g.series_description}" />
        </div>
      `;
    }).join("");
  }
}

$("#btn-phases-toggle")?.addEventListener("click", () => {
  const view = $("#phases-view");
  if (!view || !state.seriesGroups || state.seriesGroups.length < 2) return;
  if (phasesState.active) {
    phasesState.active = false;
    view.classList.add("hidden");
    $("#btn-phases-toggle").classList.remove("active");
    return;
  }
  if (mprState.active) {
    mprState.active = false;
    $("#mpr-grid")?.classList.add("hidden");
    $("#btn-mpr-toggle")?.classList.remove("active");
  }
  const opts = state.seriesGroups.map((g, i) => `<option value="${i}">Se ${g.series_number}: ${g.series_description} (${g.instances.length} im)</option>`).join("");
  $("#phase-sel-a").innerHTML = opts;
  $("#phase-sel-b").innerHTML = opts;
  $("#phase-sel-a").value = "0";
  $("#phase-sel-b").value = String(Math.min(1, state.seriesGroups.length - 1));
  phasesState.sliceIdx = 0;
  phasesState.active = true;
  view.classList.remove("hidden");
  $("#btn-phases-toggle").classList.add("active");
  renderPhasesView();
});

$("#btn-phase-mode-overlay")?.addEventListener("click", () => {
  phasesState.mode = "overlay";
  $("#btn-phase-mode-overlay").className = "btn btn-sm btn-primary";
  $("#btn-phase-mode-grid").className = "btn btn-sm btn-secondary";
  renderPhasesView();
});
$("#btn-phase-mode-grid")?.addEventListener("click", () => {
  phasesState.mode = "grid";
  $("#btn-phase-mode-grid").className = "btn btn-sm btn-primary";
  $("#btn-phase-mode-overlay").className = "btn btn-sm btn-secondary";
  renderPhasesView();
});
$("#phase-sel-a")?.addEventListener("change", renderPhasesView);
$("#phase-sel-b")?.addEventListener("change", renderPhasesView);
$("#phase-blend-range")?.addEventListener("input", renderPhasesView);
$("#phases-view")?.addEventListener("wheel", (e) => {
  if (!phasesState.active) return;
  e.preventDefault();
  phasesState.sliceIdx += (e.deltaY > 0 ? 1 : -1);
  renderPhasesView();
});

// --- 3-Pane MPR Mode (Sagittal, Axial, Coronal with Crosshairs) ---
const mprState = {
  active: false,
  info: null,
  axial: 0,
  sagittal: 0,
  coronal: 0,
  images: {},
  inFlight: {},
  pending: {},
  lastBox: {},
  draggingPlane: null,
};

async function loadMprPane(plane) {
  if (!mprState.active || !state.currentStudy) return;
  if (mprState.inFlight[plane]) {
    mprState.pending[plane] = true;
    return;
  }
  mprState.inFlight[plane] = true;
  mprState.pending[plane] = false;
  const idx = mprState[plane] || 0;
  const uid = encodeURIComponent(state.currentStudy.study_instance_uid);
  const wc = Math.round(state.adj.wc ?? mprState.info?.wc ?? 40);
  const ww = Math.round(state.adj.ww ?? mprState.info?.ww ?? 350);
  const img = new Image();
  img.onload = () => {
    mprState.images[plane] = img;
    drawMprPane(plane);
    mprState.inFlight[plane] = false;
    if (mprState.pending[plane]) loadMprPane(plane);
  };
  img.onerror = () => {
    mprState.inFlight[plane] = false;
    if (mprState.pending[plane]) loadMprPane(plane);
  };
  img.src = `/api/studies/${uid}/mpr/slice?plane=${plane}&index=${idx}&wc=${wc}&ww=${ww}`;
}

function drawMprPane(plane) {
  const cv = $(`#mpr-canvas-${plane}`);
  const img = mprState.images[plane];
  if (!cv || !img || !mprState.info?.dims) return;
  const rect = cv.parentElement.getBoundingClientRect();
  cv.width = Math.max(100, Math.floor(rect.width));
  cv.height = Math.max(100, Math.floor(rect.height));
  const ctx = cv.getContext("2d");
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, cv.width, cv.height);

  const scale = Math.min(cv.width / img.width, cv.height / img.height);
  const dw = img.width * scale;
  const dh = img.height * scale;
  const dx = (cv.width - dw) / 2;
  const dy = (cv.height - dh) / 2;
  mprState.lastBox[plane] = { dx, dy, dw, dh };
  ctx.drawImage(img, dx, dy, dw, dh);

  const { z, y, x } = mprState.info.dims;
  const axN = mprState.axial / Math.max(1, z - 1);
  const corN = mprState.coronal / Math.max(1, y - 1);
  const sagN = mprState.sagittal / Math.max(1, x - 1);

  ctx.lineWidth = 1.4;
  if (plane === "axial") {
    // Pink horizontal (coronal) + Blue vertical (sagittal)
    ctx.strokeStyle = "#f472b6";
    ctx.beginPath(); ctx.moveTo(dx, dy + corN * dh); ctx.lineTo(dx + dw, dy + corN * dh); ctx.stroke();
    ctx.strokeStyle = "#38bdf8";
    ctx.beginPath(); ctx.moveTo(dx + sagN * dw, dy); ctx.lineTo(dx + sagN * dw, dy + dh); ctx.stroke();
  } else if (plane === "sagittal") {
    // Yellow horizontal (axial) + Pink vertical (coronal)
    ctx.strokeStyle = "#facc15";
    ctx.beginPath(); ctx.moveTo(dx, dy + axN * dh); ctx.lineTo(dx + dw, dy + axN * dh); ctx.stroke();
    ctx.strokeStyle = "#f472b6";
    ctx.beginPath(); ctx.moveTo(dx + corN * dw, dy); ctx.lineTo(dx + corN * dw, dy + dh); ctx.stroke();
  } else if (plane === "coronal") {
    // Yellow horizontal (axial) + Blue vertical (sagittal)
    ctx.strokeStyle = "#facc15";
    ctx.beginPath(); ctx.moveTo(dx, dy + axN * dh); ctx.lineTo(dx + dw, dy + axN * dh); ctx.stroke();
    ctx.strokeStyle = "#38bdf8";
    ctx.beginPath(); ctx.moveTo(dx + sagN * dw, dy); ctx.lineTo(dx + sagN * dw, dy + dh); ctx.stroke();
  }
}

function jumpMprFromPointer(plane, clientX, clientY) {
  const cv = $(`#mpr-canvas-${plane}`);
  const box = mprState.lastBox[plane];
  const dims = mprState.info?.dims;
  if (!cv || !box || !dims || !mprState.active) return;
  const r = cv.getBoundingClientRect();
  const nx = Math.max(0, Math.min(1, (clientX - r.left - box.dx) / Math.max(1, box.dw)));
  const ny = Math.max(0, Math.min(1, (clientY - r.top - box.dy) / Math.max(1, box.dh)));
  if (plane === "axial") {
    mprState.sagittal = Math.round(nx * (dims.x - 1));
    mprState.coronal = Math.round(ny * (dims.y - 1));
    loadMprPane("sagittal");
    loadMprPane("coronal");
    drawMprPane("axial");
  } else if (plane === "sagittal") {
    mprState.coronal = Math.round(nx * (dims.y - 1));
    mprState.axial = Math.round(ny * (dims.z - 1));
    loadMprPane("coronal");
    loadMprPane("axial");
    drawMprPane("sagittal");
  } else if (plane === "coronal") {
    mprState.sagittal = Math.round(nx * (dims.x - 1));
    mprState.axial = Math.round(ny * (dims.z - 1));
    loadMprPane("sagittal");
    loadMprPane("axial");
    drawMprPane("coronal");
  }
}

["axial", "sagittal", "coronal"].forEach((plane) => {
  const cv = $(`#mpr-canvas-${plane}`);
  if (!cv) return;
  cv.addEventListener("wheel", (e) => {
    if (!mprState.active || !mprState.info?.dims) return;
    e.preventDefault();
    const dims = mprState.info.dims;
    const maxMap = { axial: dims.z - 1, coronal: dims.y - 1, sagittal: dims.x - 1 };
    const step = Math.max(1, Math.round(Math.abs(e.deltaY) / 35)) * (e.shiftKey ? 5 : 1);
    mprState[plane] = Math.max(0, Math.min(maxMap[plane], mprState[plane] + (e.deltaY > 0 ? step : -step)));
    loadMprPane(plane);
    ["axial", "sagittal", "coronal"].forEach((p) => drawMprPane(p));
  }, { passive: false });
  cv.addEventListener("mousedown", (e) => {
    if (!mprState.active) return;
    mprState.draggingPlane = plane;
    jumpMprFromPointer(plane, e.clientX, e.clientY);
  });
  cv.addEventListener("mousemove", (e) => {
    if (mprState.draggingPlane === plane) {
      jumpMprFromPointer(plane, e.clientX, e.clientY);
    }
  });
});

window.addEventListener("mouseup", () => {
  mprState.draggingPlane = null;
});

$("#btn-mpr-toggle")?.addEventListener("click", async () => {
  const grid = $("#mpr-grid");
  if (!grid || !state.currentStudy) return;
  if (mprState.active) {
    mprState.active = false;
    grid.classList.add("hidden");
    $("#btn-mpr-toggle").classList.remove("active");
    return;
  }
  try {
    toast("Building 3D MPR volume...");
    const info = await api(`/api/studies/${encodeURIComponent(state.currentStudy.study_instance_uid)}/mpr/info`);
    if (!info.available) {
      toast(info.reason || "MPR requires at least 3 CT/MRI slices.");
      return;
    }
    mprState.info = info;
    mprState.axial = Math.floor(info.dims.z / 2);
    mprState.coronal = Math.floor(info.dims.y / 2);
    mprState.sagittal = Math.floor(info.dims.x / 2);
    mprState.active = true;
    grid.classList.remove("hidden");
    $("#btn-mpr-toggle").classList.add("active");
    ["axial", "sagittal", "coronal"].forEach(loadMprPane);
  } catch (err) {
    toast(err.message);
  }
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
$("#range-wc").addEventListener("input", (e) => {
  state.adj.wc = Number(e.target.value);
  $("#val-wc").textContent = Math.round(state.adj.wc);
  loadCurrentFrame();
});
$("#range-ww").addEventListener("input", (e) => {
  state.adj.ww = Math.max(1, Number(e.target.value));
  $("#val-ww").textContent = Math.round(state.adj.ww);
  loadCurrentFrame();
});
$("#btn-auto-wl").addEventListener("click", async () => {
  if (!state.currentInstance) return;
  try {
    const aw = await api(`/api/instances/${encodeURIComponent(state.currentInstance.sop_instance_uid)}/auto-window?frame_index=${state.frameIndex}`);
    state.autoWin = aw;
    state.adj.wc = aw.wc;
    state.adj.ww = aw.ww;
    syncAdjustmentSliders(aw.min, aw.max);
    loadCurrentFrame();
  } catch (err) {
    toast(err.message);
  }
});
$("#range-brightness").addEventListener("input", (e) => {
  state.adj.brightness = Number(e.target.value);
  $("#val-brightness").textContent = state.adj.brightness.toFixed(2);
  loadCurrentFrame();
});
$("#range-contrast").addEventListener("input", (e) => {
  state.adj.contrast = Number(e.target.value);
  $("#val-contrast").textContent = state.adj.contrast.toFixed(2);
  loadCurrentFrame();
});
$("#btn-reset-view").addEventListener("click", () => {
  state.zoom = 1;
  state.panX = 0;
  state.panY = 0;
  const aw = state.autoWin;
  state.adj = {
    wc: aw ? aw.wc : state.currentInstance?.window_center ?? null,
    ww: aw ? aw.ww : state.currentInstance?.window_width ?? null,
    invert: false,
    rotate: 0,
    flip_h: false,
    flip_v: false,
    brightness: 1.0,
    contrast: 1.0,
    colormap: "none",
  };
  $("#select-colormap").value = "none";
  syncAdjustmentSliders(aw?.min ?? null, aw?.max ?? null);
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

function openPdfPreview(pdfUrl, title, filename) {
  const qs = new URLSearchParams({ url: pdfUrl, title, filename });
  window.open(`/pdf-preview.html?${qs.toString()}`, "_blank");
}

$("#btn-export-pdf").addEventListener("click", () => {
  if (!state.currentStudy) return;
  const pname = (state.currentStudy.patient_name || "Patient").replace(/\^/g, " ").trim();
  const incHeader = $("#chk-pdf-header")?.checked ? "1" : "0";
  openPdfPreview(
    `/api/studies/${encodeURIComponent(state.currentStudy.study_instance_uid)}/report.pdf?include_header=${incHeader}`,
    `Radiology Report — ${pname}`,
    `${pname.replace(/\s+/g, "_")}_Report.pdf`
  );
});

$("#btn-picture-slides")?.addEventListener("click", () => {
  if (!state.currentStudy) return;
  $("#slides-modal").classList.remove("hidden");
});
$("#btn-slides-cancel")?.addEventListener("click", () => {
  $("#slides-modal").classList.add("hidden");
});
$("#slides-form")?.addEventListener("submit", (e) => {
  e.preventDefault();
  if (!state.currentStudy) return;
  const cols = Math.max(1, Math.min(4, Number($("#slides-cols").value || 2)));
  const rows = Math.max(1, Math.min(6, Number($("#slides-rows").value || 3)));
  $("#slides-modal").classList.add("hidden");
  const pname = (state.currentStudy.patient_name || "Patient").replace(/\^/g, " ").trim();
  openPdfPreview(
    `/api/studies/${encodeURIComponent(state.currentStudy.study_instance_uid)}/slides.pdf?cols=${cols}&rows=${rows}`,
    `Picture Slides (${cols}×${rows}) — ${pname}`,
    `${pname.replace(/\s+/g, "_")}_PictureSlides.pdf`
  );
});

// --- Send Report (Email / Telegram / WhatsApp) ---
$("#btn-send-report")?.addEventListener("click", () => {
  if (!state.currentStudy) return;
  $("#send-report-status").classList.add("hidden");
  $("#send-report-modal").classList.remove("hidden");
});
$("#btn-send-cancel")?.addEventListener("click", () => {
  $("#send-report-modal").classList.add("hidden");
});
$("#send-report-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.currentStudy) return;
  const statusBox = $("#send-report-status");
  const btn = $("#btn-send-submit");
  btn.disabled = true;
  btn.textContent = "Sending...";
  statusBox.classList.remove("hidden");
  statusBox.style.borderColor = "var(--border)";
  statusBox.style.color = "var(--text)";
  statusBox.textContent = "Sending report...";
  try {
    const res = await api(`/api/studies/${encodeURIComponent(state.currentStudy.study_instance_uid)}/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        channel: $("#send-channel").value,
        recipient: $("#send-recipient").value.trim(),
        message: $("#send-message").value.trim(),
      }),
    });
    statusBox.style.borderColor = "#1f6f43";
    statusBox.style.color = "#58e68d";
    statusBox.textContent = res.message || "Sent!";
    if (res.wa_url) window.open(res.wa_url, "_blank");
  } catch (err) {
    statusBox.style.borderColor = "#7d2c25";
    statusBox.style.color = "#ff7b72";
    statusBox.textContent = err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "Send Now";
  }
});

// --- Movable Rich-Text Editor (Shared for Doctor Findings & Diagnosis Master Template) ---
let rteTargetTextarea = null;

function openRichEditorFor(textareaEl, titleText) {
  rteTargetTextarea = textareaEl;
  const rte = $("#rte-area");
  if (rte && textareaEl) rte.innerText = textareaEl.value || "";
  const hdrSpan = $("#notes-modal-header span");
  if (hdrSpan) hdrSpan.textContent = titleText;
  $("#notes-editor-modal").classList.remove("hidden");
}

$("#btn-expand-notes")?.addEventListener("click", () => {
  openRichEditorFor($("#clinical-notes-textarea"), "📝 Doctor Findings / Clinical Notes Editor (Drag to Move)");
});
$("#btn-expand-master-template")?.addEventListener("click", () => {
  openRichEditorFor($("#m-template"), "📝 Diagnosis Report Template Editor (Drag to Move)");
});
$("#btn-notes-close-x")?.addEventListener("click", () => $("#notes-editor-modal").classList.add("hidden"));
$("#btn-notes-cancel")?.addEventListener("click", () => $("#notes-editor-modal").classList.add("hidden"));
$("#btn-notes-apply")?.addEventListener("click", () => {
  const rte = $("#rte-area");
  if (rteTargetTextarea && rte) rteTargetTextarea.value = rte.innerText;
  $("#notes-editor-modal").classList.add("hidden");
  toast("Applied changes from Rich-Text Editor.");
});

$$(".rich-toolbar [data-cmd]").forEach((btn) => {
  btn.addEventListener("click", () => {
    $("#rte-area").focus();
    document.execCommand(btn.dataset.cmd, false, null);
  });
});
$("#rte-heading")?.addEventListener("change", (e) => {
  $("#rte-area").focus();
  document.execCommand("formatBlock", false, e.target.value);
});
$("#rte-font")?.addEventListener("change", (e) => {
  $("#rte-area").focus();
  document.execCommand("fontName", false, e.target.value);
});
$("#rte-size")?.addEventListener("change", (e) => {
  $("#rte-area").focus();
  document.execCommand("fontSize", false, e.target.value);
});
$("#rte-color")?.addEventListener("input", (e) => {
  $("#rte-area").focus();
  document.execCommand("foreColor", false, e.target.value);
});
$("#rte-weight")?.addEventListener("change", (e) => {
  const w = e.target.value;
  $("#rte-area").focus();
  const sel = window.getSelection();
  if (sel && sel.rangeCount > 0 && !sel.isCollapsed) {
    const span = document.createElement("span");
    span.style.fontWeight = w;
    try {
      const range = sel.getRangeAt(0);
      span.appendChild(range.extractContents());
      range.insertNode(span);
    } catch {}
  } else {
    $("#rte-area").style.fontWeight = w;
  }
});

// Make #notes-editor-modal draggable by its header AND resizable from all edges/corners
(() => {
  const modal = $("#notes-editor-modal");
  const hdr = $("#notes-modal-header");
  if (!modal || !hdr) return;
  let dragging = false, startX = 0, startY = 0, origL = 0, origT = 0;
  let resizingDir = "", origW = 0, origH = 0;

  hdr.addEventListener("mousedown", (e) => {
    if (e.target.closest("button")) return;
    dragging = true;
    const rect = modal.getBoundingClientRect();
    modal.style.transform = "none";
    modal.style.left = `${rect.left}px`;
    modal.style.top = `${rect.top}px`;
    origL = rect.left;
    origT = rect.top;
    startX = e.clientX;
    startY = e.clientY;
  });

  modal.querySelectorAll(".resize-handle").forEach((rh) => {
    rh.addEventListener("mousedown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      resizingDir = rh.dataset.resize || "";
      const rect = modal.getBoundingClientRect();
      modal.style.transform = "none";
      modal.style.left = `${rect.left}px`;
      modal.style.top = `${rect.top}px`;
      modal.style.width = `${rect.width}px`;
      modal.style.height = `${rect.height}px`;
      origL = rect.left;
      origT = rect.top;
      origW = rect.width;
      origH = rect.height;
      startX = e.clientX;
      startY = e.clientY;
    });
  });

  window.addEventListener("mousemove", (e) => {
    const dx = e.clientX - startX;
    const dy = e.clientY - startY;
    if (dragging) {
      modal.style.left = `${Math.max(0, origL + dx)}px`;
      modal.style.top = `${Math.max(0, origT + dy)}px`;
    } else if (resizingDir) {
      let newW = origW, newH = origH, newL = origL, newT = origT;
      if (resizingDir.includes("e")) newW = Math.max(360, Math.min(window.innerWidth - origL - 8, origW + dx));
      if (resizingDir.includes("s")) newH = Math.max(280, Math.min(window.innerHeight - origT - 8, origH + dy));
      if (resizingDir.includes("w")) {
        const w = Math.max(360, origW - dx);
        newL = origL + (origW - w);
        if (newL >= 4) { newW = w; } else { newL = 4; newW = origL + origW - 4; }
      }
      if (resizingDir.includes("n")) {
        const h = Math.max(280, origH - dy);
        newT = origT + (origH - h);
        if (newT >= 4) { newH = h; } else { newT = 4; newH = origT + origH - 4; }
      }
      modal.style.width = `${newW}px`;
      modal.style.height = `${newH}px`;
      modal.style.left = `${newL}px`;
      modal.style.top = `${newT}px`;
    }
  });
  window.addEventListener("mouseup", () => {
    dragging = false;
    resizingDir = "";
  });
})();

$("#select-diagnosis-master")?.addEventListener("change", (e) => {
  const id = Number(e.target.value);
  if (!id || !state.crMasters) return;
  const found = state.crMasters.find((m) => m.id === id);
  if (found) {
    const ta = $("#clinical-notes-textarea");
    if (ta) ta.value = found.template_text;
    toast(`Loaded '${found.name}' template into Doctor Findings.`);
  }
});

$("#btn-reset-to-master")?.addEventListener("click", () => {
  const sel = $("#select-diagnosis-master");
  const ta = $("#clinical-notes-textarea");
  if (!ta) return;
  const id = Number(sel?.value || 0);
  if (id && state.crMasters) {
    const found = state.crMasters.find((m) => m.id === id);
    if (found) {
      ta.value = found.template_text;
      toast(`Reset Doctor Findings to '${found.name}' default template.`);
      return;
    }
  }
  if (confirm("No master template selected. Clear Doctor Findings?")) {
    ta.value = "";
  }
});

$("#masters-import-input")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/diagnosis-masters/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Import failed");
    toast(`Imported ${data.imported_count} diagnosis template(s).`);
    loadDiagnosisMasters();
  } catch (err) {
    toast(err.message);
  } finally {
    e.target.value = "";
  }
});

// --- Diagnosis Masters Management ---
function resetMasterForm() {
  $("#edit-master-id").value = "";
  $("#master-form-title").textContent = "Add Diagnosis Master";
  $("#btn-save-master").textContent = "Save Template";
  $("#m-name").value = "";
  $("#m-modality").value = "CR";
  $("#m-template").value = "";
  $("#m-active").checked = true;
}

function editMaster(m) {
  $("#edit-master-id").value = m.id;
  $("#master-form-title").textContent = `Edit Master: ${m.name}`;
  $("#btn-save-master").textContent = "Update Template";
  $("#m-name").value = m.name;
  $("#m-modality").value = m.modality_type || "CR";
  $("#m-template").value = m.template_text || "";
  $("#m-active").checked = Boolean(m.is_active);
}

async function loadDiagnosisMasters() {
  try {
    const data = await api("/api/diagnosis-masters");
    const tbody = $("#masters-tbody");
    tbody.innerHTML = "";
    (data.masters || []).forEach((m) => {
      const tr = document.createElement("tr");
      const preview = (m.template_text || "").replace(/\s+/g, " ").slice(0, 80);
      tr.innerHTML = `
        <td><strong>${m.name}</strong></td>
        <td><span class="badge">${m.modality_type}</span></td>
        <td><span class="badge ${m.is_active ? "badge-ok" : "badge-err"}">${m.is_active ? "Active" : "Inactive"}</span></td>
        <td class="muted">${preview}${m.template_text.length > 80 ? "..." : ""}</td>
        <td style="display:flex;gap:6px;">
          ${hasRight("write") ? '<button class="btn btn-secondary btn-sm btn-m-edit">Edit</button>' : ""}
          ${hasRight("delete") ? '<button class="btn btn-danger btn-sm btn-m-del">Del</button>' : ""}
        </td>
      `;
      tr.querySelector(".btn-m-edit")?.addEventListener("click", () => editMaster(m));
      tr.querySelector(".btn-m-del")?.addEventListener("click", async () => {
        if (!confirm(`Delete template '${m.name}'?`)) return;
        await api(`/api/diagnosis-masters/${m.id}`, { method: "DELETE" });
        toast("Template deleted.");
        loadDiagnosisMasters();
      });
      tbody.appendChild(tr);
    });
  } catch (err) {
    toast(err.message);
  }
}

$("#btn-refresh-masters")?.addEventListener("click", loadDiagnosisMasters);
$("#btn-reset-master")?.addEventListener("click", resetMasterForm);

$("#master-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const editId = $("#edit-master-id").value;
  const payload = {
    name: $("#m-name").value.trim(),
    modality_type: $("#m-modality").value,
    template_text: $("#m-template").value,
    is_active: $("#m-active").checked,
  };
  try {
    if (editId) {
      await api(`/api/diagnosis-masters/${editId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Diagnosis master updated.");
    } else {
      await api("/api/diagnosis-masters", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Diagnosis master created.");
    }
    resetMasterForm();
    loadDiagnosisMasters();
  } catch (err) {
    toast(err.message);
  }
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

// --- Admin Panel ---
function resetUserForm() {
  $("#edit-user-id").value = "";
  $("#user-form-title").textContent = "Add New User";
  $("#btn-save-user").textContent = "Create User";
  $("#u-username").value = "";
  $("#u-username").disabled = false;
  $("#u-fullname").value = "";
  $("#u-password").value = "";
  $("#pw-hint").textContent = "(Encrypted with PBKDF2-SHA256)";
  $("#u-active").checked = true;
  $("#u-active").disabled = false;
  $$("#u-screens-group input").forEach((c) => {
    c.checked = c.value === "worklist" || c.value === "viewer";
    c.disabled = false;
  });
  $$("#u-rights-group input").forEach((c) => {
    c.checked = c.value === "read";
    c.disabled = false;
  });
}

function editUser(u) {
  $("#edit-user-id").value = u.id;
  $("#user-form-title").textContent = `Edit User: ${u.username}`;
  $("#btn-save-user").textContent = "Update User";
  $("#u-username").value = u.username;
  $("#u-username").disabled = true;
  $("#u-fullname").value = u.full_name || "";
  $("#u-password").value = "";
  $("#pw-hint").textContent = "(Leave blank to keep existing password)";
  $("#u-active").checked = Boolean(u.is_active);
  $("#u-active").disabled = Boolean(u.is_admin);
  $$("#u-screens-group input").forEach((c) => {
    c.checked = (u.screens || []).includes(c.value);
    c.disabled = Boolean(u.is_admin);
  });
  $$("#u-rights-group input").forEach((c) => {
    c.checked = (u.rights || []).includes(c.value);
    c.disabled = Boolean(u.is_admin);
  });
}

let authLogsPage = 1;
let authLogsPageSize = 20;
let authLogsTotalPages = 1;

function renderAuthLogs(lData) {
  const atbody = $("#auth-logs-tbody");
  if (!atbody) return;
  atbody.innerHTML = "";
  (lData.logs || []).forEach((l) => {
    const cls =
      l.action.includes("SUCCESS") || l.action.includes("CREATED")
        ? "badge-ok"
        : l.action.includes("FAILED") || l.action.includes("DELETED")
        ? "badge-err"
        : "badge-warn";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${l.timestamp}</td>
      <td><strong>${l.username}</strong></td>
      <td><span class="badge ${cls}">${l.action}</span></td>
      <td>${l.ip_address || "-"}</td>
      <td>${l.details || "-"}</td>
    `;
    atbody.appendChild(tr);
  });
  authLogsPage = lData.page || 1;
  authLogsTotalPages = lData.total_pages || 1;
  const infoEl = $("#auth-logs-page-info");
  if (infoEl) infoEl.textContent = `Page ${authLogsPage} / ${authLogsTotalPages} (${lData.total ?? 0} total)`;
  const prevBtn = $("#btn-auth-logs-prev");
  const nextBtn = $("#btn-auth-logs-next");
  if (prevBtn) prevBtn.disabled = authLogsPage <= 1;
  if (nextBtn) nextBtn.disabled = authLogsPage >= authLogsTotalPages;
}

async function loadAuthLogs() {
  if (!hasScreen("admin")) return;
  try {
    const lData = await api(`/api/admin/auth-logs?page=${authLogsPage}&page_size=${authLogsPageSize}`);
    renderAuthLogs(lData);
  } catch (err) {
    toast(err.message);
  }
}

$("#auth-logs-page-size")?.addEventListener("change", (e) => {
  authLogsPageSize = parseInt(e.target.value, 10) || 20;
  authLogsPage = 1;
  loadAuthLogs();
});

$("#btn-auth-logs-prev")?.addEventListener("click", () => {
  if (authLogsPage > 1) {
    authLogsPage -= 1;
    loadAuthLogs();
  }
});

$("#btn-auth-logs-next")?.addEventListener("click", () => {
  if (authLogsPage < authLogsTotalPages) {
    authLogsPage += 1;
    loadAuthLogs();
  }
});

async function loadAdminPanel() {
  if (!hasScreen("admin")) return;
  try {
    const [uData, lData, kData, mData, dbData] = await Promise.all([
      api("/api/admin/users"),
      api(`/api/admin/auth-logs?page=${authLogsPage}&page_size=${authLogsPageSize}`),
      api("/api/admin/odoo-keys"),
      api("/api/admin/messaging"),
      api("/api/admin/db/list"),
    ]);
    const dbtbody = $("#db-list-tbody");
    if (dbtbody) {
      dbtbody.innerHTML = "";
      (dbData.databases || []).forEach((d) => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td><strong>${d.name}</strong></td>
          <td>${d.size_kb} KB</td>
          <td>${d.modified_at}</td>
          <td><span class="badge ${d.is_active ? "badge-ok" : ""}">${d.is_active ? "Active" : "Available"}</span></td>
          <td>${d.is_active ? '<span class="muted">Current</span>' : '<button type="button" class="btn btn-primary btn-sm btn-db-switch">Switch</button>'}</td>
        `;
        tr.querySelector(".btn-db-switch")?.addEventListener("click", async () => {
          if (!confirm(`Switch active database to '${d.name}'? You will be logged out and required to sign in again.`)) return;
          await api("/api/admin/db/switch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ db_id: d.id }),
          });
          toast(`Switched to '${d.name}'. Please sign in.`);
          showLogin();
        });
        dbtbody.appendChild(tr);
      });
    }
    const mc = mData.config || {};
    if ($("#msg-smtp-host")) {
      $("#msg-smtp-host").value = mc.smtp_host || "";
      $("#msg-smtp-port").value = mc.smtp_port || 587;
      $("#msg-smtp-user").value = mc.smtp_user || "";
      $("#msg-smtp-pass").value = mc.smtp_password || "";
      $("#msg-smtp-from").value = mc.smtp_from || "";
      $("#msg-smtp-tls").checked = mc.smtp_tls !== false;
      $("#msg-tg-token").value = mc.telegram_bot_token || "";
      $("#msg-tg-chat").value = mc.telegram_default_chat_id || "";
      $("#msg-wa-provider").value = mc.whatsapp_provider || "wa_web_link";
      $("#msg-wa-phone-id").value = mc.whatsapp_phone_number_id || "";
      $("#msg-wa-token").value = mc.whatsapp_access_token || "";
    }
    const tbody = $("#admin-users-tbody");
    tbody.innerHTML = "";
    (uData.users || []).forEach((u) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><strong>${u.username}</strong> ${u.username === "superadmin" ? '<span class="badge badge-ok">SUPERADMIN</span>' : u.is_admin ? '<span class="badge badge-ok">ADMIN</span>' : ""}</td>
        <td>${u.full_name || "-"}</td>
        <td>${(u.screens || []).join(", ")}</td>
        <td>${(u.rights || []).join(", ")}</td>
        <td><span class="badge ${u.is_active ? "badge-ok" : "badge-err"}">${u.is_active ? "Active" : "Disabled"}</span></td>
        <td style="display:flex;gap:6px;">
          <button class="btn btn-secondary btn-sm btn-u-edit">Edit</button>
          ${u.is_admin ? '<span class="badge">Protected</span>' : '<button class="btn btn-danger btn-sm btn-u-del">Delete</button>'}
        </td>
      `;
      tr.querySelector(".btn-u-edit").addEventListener("click", () => editUser(u));
      const del = tr.querySelector(".btn-u-del");
      if (del) {
        del.addEventListener("click", async () => {
          if (!confirm(`Delete user '${u.username}'?`)) return;
          await api(`/api/admin/users/${u.id}`, { method: "DELETE" });
          toast(`User '${u.username}' deleted.`);
          loadAdminPanel();
        });
      }
      tbody.appendChild(tr);
    });

    renderAuthLogs(lData);

    const ktbody = $("#odoo-keys-tbody");
    ktbody.innerHTML = "";
    (kData.keys || []).forEach((k) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><strong>${k.label}</strong></td>
        <td><code>${k.key_prefix}</code></td>
        <td>${k.created_at}</td>
        <td>${k.last_used_at || "Never"}</td>
        <td><button class="btn btn-danger btn-sm btn-k-rev">Revoke</button></td>
      `;
      tr.querySelector(".btn-k-rev").addEventListener("click", async () => {
        if (!confirm(`Revoke Odoo API key '${k.label}'?`)) return;
        await api(`/api/admin/odoo-keys/${k.id}`, { method: "DELETE" });
        toast("Odoo API key revoked.");
        loadAdminPanel();
      });
      ktbody.appendChild(tr);
    });
  } catch (err) {
    toast(err.message);
  }
}

$("#messaging-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/admin/messaging", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        smtp_host: $("#msg-smtp-host").value.trim(),
        smtp_port: Number($("#msg-smtp-port").value || 587),
        smtp_user: $("#msg-smtp-user").value.trim(),
        smtp_password: $("#msg-smtp-pass").value,
        smtp_from: $("#msg-smtp-from").value.trim(),
        smtp_tls: $("#msg-smtp-tls").checked,
        telegram_bot_token: $("#msg-tg-token").value.trim(),
        telegram_default_chat_id: $("#msg-tg-chat").value.trim(),
        whatsapp_provider: $("#msg-wa-provider").value,
        whatsapp_phone_number_id: $("#msg-wa-phone-id").value.trim(),
        whatsapp_access_token: $("#msg-wa-token").value.trim(),
      }),
    });
    toast("Messaging settings saved.");
  } catch (err) {
    toast(err.message);
  }
});

$("#db-import-input")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/admin/db/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Database import failed");
    toast(`Imported database as '${data.database.name}' (existing databases preserved).`);
    loadAdminPanel();
  } catch (err) {
    toast(err.message);
  } finally {
    e.target.value = "";
  }
});

$("#btn-gen-odoo-key").addEventListener("click", async () => {
  const label = ($("#odoo-key-label").value || "Odoo Connector").trim();
  const res = await api("/api/admin/odoo-keys", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label }),
  });
  const box = $("#odoo-new-key-box");
  box.classList.remove("hidden");
  box.style.borderColor = "#1f6f43";
  box.innerHTML = `
    <strong>Save this API Key now (shown only once):</strong><br/>
    <code>${res.api_key}</code><br/><br/>
    <strong>Odoo Read-Only Zoom Viewer URL:</strong><br/>
    <code>${location.origin}/api/odoo/viewer?api_key=${res.api_key}&amp;patient_id=&lt;PATIENT_ID&gt;</code>
  `;
  $("#odoo-key-label").value = "";
  loadAdminPanel();
});

$("#btn-refresh-admin").addEventListener("click", loadAdminPanel);

$$("#admin-notebook-tabs .admin-nb-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    const target = btn.dataset.adminPage;
    $$("#admin-notebook-tabs .admin-nb-tab").forEach((b) => b.classList.toggle("active", b === btn));
    $$("#tab-admin .admin-nb-page").forEach((p) => p.classList.toggle("active", p.dataset.adminPage === target));
  });
});
$("#btn-reset-user-form").addEventListener("click", resetUserForm);

$("#user-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const editId = $("#edit-user-id").value;
  const screens = $$("#u-screens-group input:checked").map((c) => c.value);
  const rights = $$("#u-rights-group input:checked").map((c) => c.value);
  const pw = $("#u-password").value;

  try {
    if (editId) {
      const payload = {
        full_name: $("#u-fullname").value,
        screens,
        rights,
        is_active: $("#u-active").checked,
      };
      if (pw) payload.password = pw;
      await api(`/api/admin/users/${editId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("User updated.");
    } else {
      if (!pw || pw.length < 4) {
        toast("Password must be at least 4 characters.");
        return;
      }
      await api("/api/admin/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("#u-username").value.trim(),
          full_name: $("#u-fullname").value.trim(),
          password: pw,
          screens,
          rights,
          is_active: $("#u-active").checked,
        }),
      });
      toast("User created.");
    }
    resetUserForm();
    loadAdminPanel();
  } catch (err) {
    toast(err.message);
  }
});

// --- Branding (Company Logo & Name) ---
function applyBranding(b) {
  const name = (b && b.company_name) || "Medical Imaging Center";
  const logo = (b && b.company_logo) || "";

  $("#login-hero-company").textContent = name;
  $("#login-card-company").textContent = name;
  $("#header-company-name").textContent = name;
  if ($("#b-company-name")) $("#b-company-name").value = name;

  const hasLogo = Boolean(logo);
  ["#login-hero-logo", "#login-card-logo", "#header-company-logo", "#b-logo-preview"].forEach((sel) => {
    const img = $(sel);
    if (!img) return;
    if (hasLogo) {
      img.src = logo;
      img.classList.remove("hidden");
    } else {
      img.removeAttribute("src");
      img.classList.add("hidden");
    }
  });
  $("#login-hero-logo-fallback")?.classList.toggle("hidden", hasLogo);
  $("#header-logo-fallback")?.classList.toggle("hidden", hasLogo);
}

async function loadBranding() {
  try {
    const res = await fetch("/api/branding");
    if (res.ok) applyBranding(await res.json());
  } catch {}
}

$("#branding-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData();
  fd.append("company_name", $("#b-company-name").value.trim() || "Medical Imaging Center");
  fd.append("clear_logo", $("#b-clear-logo").checked ? "true" : "false");
  const file = $("#b-logo-file").files?.[0];
  if (file) fd.append("logo_file", file);

  const res = await fetch("/api/admin/branding", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) {
    toast(data.detail || "Failed to update branding");
    return;
  }
  applyBranding(data.branding);
  $("#b-logo-file").value = "";
  $("#b-clear-logo").checked = false;
  toast("Company branding updated.");
});

$("#btn-toggle-pw")?.addEventListener("click", () => {
  const inp = $("#login-password");
  inp.type = inp.type === "password" ? "text" : "password";
});

// --- Guided Tutorial & Welcome Popup ---
const tourState = { steps: [], idx: 0 };

async function saveTutorialSkipped(skipped) {
  try {
    await api("/api/auth/tutorial", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ skipped: Boolean(skipped) }),
    });
    if (state.user) state.user.tutorial_skipped = Boolean(skipped);
  } catch {}
}

function buildTourSteps() {
  const all = [
    {
      sel: "#tour-brand",
      title: "Clinic Branding & Workstation",
      desc: "Displays your clinic logo and name alongside CliniView DICOM Web.",
    },
    {
      sel: '[data-tab="studies"]',
      screen: "worklist",
      title: "Studies Worklist",
      desc: "View all imaging studies received from your DICOM scanners, search patients, or download PDF reports.",
    },
    {
      sel: "#btn-upload-wrap",
      right: "create",
      title: "Import Local DICOM Files",
      desc: "Upload .dcm files directly from a USB drive or local folder into the workstation.",
    },
    {
      sel: '[data-tab="viewer"]',
      screen: "viewer",
      title: "DICOM Viewer & Doctor Editor",
      desc: "Zoom, adjust Window/Level, play cine loops, measure distances/areas/angles, edit patient notes, and export modified .dcm or PDF.",
    },
    {
      sel: '[data-tab="network"]',
      screen: "network",
      title: "Machine & Network Setup",
      desc: "Configure your DICOM machine connection, run C-ECHO tests, and fetch studies directly from the scanner.",
    },
    {
      sel: '[data-tab="logs"]',
      screen: "logs",
      title: "DICOM Audit Logs",
      desc: "Monitor live C-ECHO, C-STORE, C-FIND, and C-MOVE events between the scanner and this PC.",
    },
    {
      sel: '[data-tab="admin"]',
      screen: "admin",
      title: "Admin Panel & Odoo Gateway",
      desc: "Manage users and access rights, upload your company logo, view login/logout logs, and generate Odoo Read-Only API keys.",
    },
    {
      sel: "#scp-pill",
      title: "Live DICOM Receiver Status",
      desc: "Shows whether the local DICOM SCP listener is online and ready to receive images from the scanner.",
    },
    {
      sel: "#btn-logout",
      title: "Account & Sign Out",
      desc: "Always sign out when leaving the workstation. Every login and logout is recorded for security.",
    },
  ];
  return all.filter((s) => {
    if (s.screen && !hasScreen(s.screen)) return false;
    if (s.right && !hasRight(s.right)) return false;
    const el = document.querySelector(s.sel);
    return el && !el.classList.contains("hidden") && el.offsetParent !== null;
  });
}

function renderTourStep() {
  const step = tourState.steps[tourState.idx];
  if (!step) return closeGuidedTour();
  const el = document.querySelector(step.sel);
  if (!el) return closeGuidedTour();

  const rect = el.getBoundingClientRect();
  const pad = 6;
  const spot = $("#tour-spotlight");
  spot.style.left = `${Math.max(4, rect.left - pad)}px`;
  spot.style.top = `${Math.max(4, rect.top - pad)}px`;
  spot.style.width = `${rect.width + pad * 2}px`;
  spot.style.height = `${rect.height + pad * 2}px`;

  $("#tour-step-badge").textContent = `Step ${tourState.idx + 1} of ${tourState.steps.length}`;
  $("#tour-title").textContent = step.title;
  $("#tour-desc").textContent = step.desc;
  $("#tour-prev").disabled = tourState.idx === 0;
  $("#tour-next").textContent = tourState.idx === tourState.steps.length - 1 ? "Finish ✓" : "Next →";

  const tip = $("#tour-tooltip");
  const arrow = $("#tour-arrow");
  const tipW = 340;
  let left = rect.left + rect.width / 2 - tipW / 2;
  left = Math.max(12, Math.min(window.innerWidth - tipW - 12, left));
  const placeBelow = rect.bottom + 18 + 200 < window.innerHeight;
  const top = placeBelow ? rect.bottom + 16 : Math.max(12, rect.top - 210);

  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;

  const arrowLeft = Math.max(18, Math.min(tipW - 30, rect.left + rect.width / 2 - left - 6));
  arrow.style.left = `${arrowLeft}px`;
  if (placeBelow) {
    arrow.style.top = "-7px";
    arrow.style.bottom = "";
    arrow.style.transform = "rotate(45deg)";
  } else {
    arrow.style.top = "";
    arrow.style.bottom = "-7px";
    arrow.style.transform = "rotate(225deg)";
  }
}

function startGuidedTour() {
  tourState.steps = buildTourSteps();
  if (!tourState.steps.length) return;
  tourState.idx = 0;
  $("#chk-skip-tutorial-tour").checked = Boolean(state.user?.tutorial_skipped);
  $("#tour-overlay").classList.remove("hidden");
  renderTourStep();
}

async function closeGuidedTour() {
  const skipChecked = $("#chk-skip-tutorial-tour").checked;
  $("#tour-overlay").classList.add("hidden");
  if (skipChecked) await saveTutorialSkipped(true);
}

$("#tour-next").addEventListener("click", () => {
  if (tourState.idx < tourState.steps.length - 1) {
    tourState.idx += 1;
    renderTourStep();
  } else {
    closeGuidedTour();
  }
});
$("#tour-prev").addEventListener("click", () => {
  if (tourState.idx > 0) {
    tourState.idx -= 1;
    renderTourStep();
  }
});
$("#tour-skip").addEventListener("click", closeGuidedTour);
$("#tour-close-x").addEventListener("click", closeGuidedTour);
$("#btn-start-tour").addEventListener("click", startGuidedTour);
window.addEventListener("resize", () => {
  if (!$("#tour-overlay").classList.contains("hidden")) renderTourStep();
});

$("#btn-welcome-start").addEventListener("click", async () => {
  const skip = $("#chk-skip-tutorial-welcome").checked;
  $("#tutorial-welcome-modal").classList.add("hidden");
  if (skip) await saveTutorialSkipped(true);
  startGuidedTour();
});
$("#btn-welcome-skip").addEventListener("click", async () => {
  const skip = $("#chk-skip-tutorial-welcome").checked;
  $("#tutorial-welcome-modal").classList.add("hidden");
  if (skip) await saveTutorialSkipped(true);
});

// --- Auth Gatekeeper ---
// --- Settings Dropdown & PDF Report Layout Master ---
$("#settings-menu-btn")?.addEventListener("click", (e) => {
  e.stopPropagation();
  $("#settings-menu-dropdown")?.classList.toggle("hidden");
  $("#user-menu-dropdown")?.classList.add("hidden");
});
$$("#settings-menu-dropdown [data-settings-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    $("#settings-menu-dropdown")?.classList.add("hidden");
    switchTab(btn.dataset.settingsTab);
  });
});

function updateReportLayoutPreview() {
  const frame = $("#rl-preview-frame");
  if (!frame) return;
  const qs = new URLSearchParams({
    header_mode: $("#rl-header-mode")?.value || "both",
    header_align: $("#rl-header-align")?.value || "left",
    show_header_line: $("#rl-header-line")?.checked ? "true" : "false",
    show_barcode: $("#rl-show-barcode")?.checked ? "true" : "false",
    patient_layout: $("#rl-patient-layout")?.value || "classic_split",
    consultant_position: $("#rl-consultant-pos")?.value || "both",
    consultant_align: $("#rl-consultant-align")?.value || "right",
    _t: String(Date.now()),
  });
  frame.src = `/api/report-layout/preview.pdf?${qs.toString()}#toolbar=0&navpanes=0`;
}

async function loadReportLayout() {
  try {
    const data = await api("/api/report-layout");
    const c = data.config || {};
    if ($("#rl-header-mode")) $("#rl-header-mode").value = c.header_mode || "both";
    if ($("#rl-header-align")) $("#rl-header-align").value = c.header_align || "left";
    if ($("#rl-patient-layout")) $("#rl-patient-layout").value = c.patient_layout || "classic_split";
    if ($("#rl-consultant-pos")) $("#rl-consultant-pos").value = c.consultant_position || "both";
    if ($("#rl-consultant-align")) $("#rl-consultant-align").value = c.consultant_align || "right";
    if ($("#rl-header-line")) $("#rl-header-line").checked = c.show_header_line !== false;
    if ($("#rl-show-barcode")) $("#rl-show-barcode").checked = c.show_barcode !== false;
    updateReportLayoutPreview();
  } catch (err) {
    toast(err.message);
  }
}

["#rl-header-mode", "#rl-header-align", "#rl-patient-layout", "#rl-consultant-pos", "#rl-consultant-align", "#rl-header-line", "#rl-show-barcode"].forEach((sel) => {
  $(sel)?.addEventListener("change", updateReportLayoutPreview);
});
$("#btn-rl-refresh")?.addEventListener("click", updateReportLayoutPreview);

$("#report-layout-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/report-layout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        header_mode: $("#rl-header-mode").value,
        header_align: $("#rl-header-align").value,
        show_header_line: $("#rl-header-line").checked,
        show_barcode: $("#rl-show-barcode").checked,
        patient_layout: $("#rl-patient-layout").value,
        consultant_position: $("#rl-consultant-pos").value,
        consultant_align: $("#rl-consultant-align").value,
      }),
    });
    toast("PDF Report Layout Master saved.");
    updateReportLayoutPreview();
  } catch (err) {
    toast(err.message);
  }
});

// --- Header User Dropdown Menu ---
$("#user-menu-btn")?.addEventListener("click", (e) => {
  e.stopPropagation();
  $("#user-menu-dropdown").classList.toggle("hidden");
  $("#settings-menu-dropdown")?.classList.add("hidden");
});
document.addEventListener("click", () => {
  $("#user-menu-dropdown")?.classList.add("hidden");
  $("#settings-menu-dropdown")?.classList.add("hidden");
});

function applyPermissions(user) {
  state.user = user;
  if ($("#current-user-name")) $("#current-user-name").textContent = user.username;
  $("#current-user-pill").textContent = `${user.username}${user.is_admin ? " (Admin)" : ""}`;

  // Show/hide nav tabs by screen permission
  const tabScreenMap = { studies: "worklist", viewer: "viewer", network: "network", admin: "admin" };
  $$("#settings-menu-dropdown [data-settings-tab]").forEach((item) => {
    const scr = item.dataset.screen;
    item.classList.toggle("hidden", scr && !hasScreen(scr));
  });
  const anySettingsVisible = $$("#settings-menu-dropdown [data-settings-tab]").some((el) => !el.classList.contains("hidden"));
  $("#settings-menu-wrap")?.classList.toggle("hidden", !anySettingsVisible);
  let firstAllowedTab = null;
  $$(".nav-step").forEach((btn) => {
    const scr = tabScreenMap[btn.dataset.tab];
    const allowed = hasScreen(scr);
    btn.classList.toggle("hidden", !allowed);
    if (allowed && !firstAllowedTab) firstAllowedTab = btn.dataset.tab;
  });
  $$(".step-line[data-screen-line]").forEach((line) => {
    line.classList.toggle("hidden", !hasScreen(line.dataset.screenLine));
  });

  // Hide/disable action buttons based on CRUD rights
  $("#btn-upload-wrap").classList.toggle("hidden", !hasRight("create"));
  $("#btn-save-edits").classList.toggle("hidden", !hasRight("write"));
  const metaBtn = $("#study-meta-form button[type='submit']");
  if (metaBtn) metaBtn.classList.toggle("hidden", !hasRight("write"));
  const cfgBtn = $("#config-form button[type='submit']");
  if (cfgBtn) cfgBtn.classList.toggle("hidden", !hasRight("write"));

  if (firstAllowedTab) switchTab(firstAllowedTab);
}

async function loadLoginDatabases() {
  const wrap = $("#login-db-wrap");
  const sel = $("#login-db-select");
  if (!wrap || !sel) return;
  try {
    const res = await fetch("/api/databases");
    if (!res.ok) return;
    const data = await res.json();
    const dbs = data.databases || [];
    if (dbs.length <= 1) {
      wrap.classList.add("hidden");
      sel.innerHTML = "";
      return;
    }
    sel.innerHTML = dbs
      .map((d) => `<option value="${d.id}" ${d.is_active ? "selected" : ""}>${d.name} (${d.size_kb} KB)${d.is_active ? " [Active]" : ""}</option>`)
      .join("");
    wrap.classList.remove("hidden");
  } catch {}
}

function showLogin() {
  state.user = null;
  if (state.ws) {
    try { state.ws.close(); } catch {}
    state.ws = null;
  }
  $("#tutorial-welcome-modal").classList.add("hidden");
  $("#tour-overlay").classList.add("hidden");
  $("#app-shell").classList.add("hidden");
  $("#login-screen").classList.remove("hidden");
  $("#login-password").value = "";
  loadLoginDatabases();
}

function enterApp(user) {
  $("#login-error").classList.add("hidden");
  $("#login-screen").classList.add("hidden");
  $("#app-shell").classList.remove("hidden");
  applyPermissions(user);
  loadStatus();
  if (hasScreen("worklist")) loadStudies();
  connectWebSocket();
  if (!user.tutorial_skipped) {
    $("#chk-skip-tutorial-welcome").checked = false;
    $("#tutorial-welcome-modal").classList.remove("hidden");
  }
}

$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = $("#login-error");
  errEl.classList.add("hidden");
  try {
    const dbWrap = $("#login-db-wrap");
    const dbSel = $("#login-db-select");
    const payload = {
      username: $("#login-username").value.trim(),
      password: $("#login-password").value,
    };
    if (dbWrap && !dbWrap.classList.contains("hidden") && dbSel?.value) {
      payload.db_id = dbSel.value;
    }
    const res = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      errEl.textContent = data.detail || "Login failed";
      errEl.classList.remove("hidden");
      return;
    }
    enterApp(data.user);
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  }
});

$("#btn-logout").addEventListener("click", async () => {
  try {
    await fetch("/api/auth/logout", { method: "POST" });
  } catch {}
  showLogin();
});

async function checkSession() {
  await loadBranding();
  try {
    const res = await fetch("/api/auth/me");
    if (res.ok) {
      const data = await res.json();
      enterApp(data.user);
      return;
    }
  } catch {}
  showLogin();
}

$("#btn-license-corner")?.addEventListener("click", () => {
  $("#license-info-modal")?.classList.remove("hidden");
});
$("#btn-license-close")?.addEventListener("click", () => {
  $("#license-info-modal")?.classList.add("hidden");
});

// Init
checkSession();
