/* CineWeave Studio — Frontend Controller (Minimalist Adobe Workspace + CapCut Multi-Track Timeline) */

const state = Object.assign(window.CineWorkspaceState || {}, {
  projects: [],
  project: null,
  voices: [],
  selectedCueId: null,
  selectedTargets: [], // [{ track: 'sub'|'tts'|'blur'|'video', idx: number, id?: string }]
  activeBlurIdx: 0,
  pxPerSec: 85,
  snapEnabled: true,
  undoStack: [],
  redoStack: [],
  activeTtsCueId: null,
  saveTimer: null,
  cuePage: 1,
  cuePageSize: 80,
  cueSearchQuery: "",
  tlCustomWindowStartSec: null,
  progressTimer: null,
  progressStartTime: 0,
  quotaCountdownTimer: null,
  quotaRemainSec: 0,
  lastSavedExportPath: "",
  workspace: "translate",
});

// DOM Elements
const el = (id) => document.getElementById(id);

function showToast(msg, isError = false) {
  const banner = el("toastBanner");
  if (!banner) return;
  banner.style.display = "flex";
  banner.style.borderLeftColor = isError ? "#f43f5e" : "#6366f1";
  banner.textContent = msg;
  clearTimeout(banner._timer);
  banner._timer = setTimeout(() => {
    banner.style.display = "none";
  }, 4200);
}

// ---------------------------------------------------------------------------
// REAL-TIME PROGRESS BAR & QUOTA COUNTDOWN MANAGER
// ---------------------------------------------------------------------------
function startProgressPolling(projectId, initialTitle = "Đang xử lý tác vụ...", reattached = false) {
  clearTimeout(state.progressHideTimer);
  clearTimeout(state.dlHideTimer);
  state.progressHideTimer = null;
  state.dlHideTimer = null;
  if (state.progressTimer) {
    clearInterval(state.progressTimer);
    state.progressTimer = null;
  }
  state.progressFinalDetail = "";
  state.activeJobProjectId = projectId;
  state.progressReattached = Boolean(reattached);
  state.jobCancelled = false;
  state.progressStartTime = Date.now();
  const isDlModal = projectId === "global_import" && Boolean(el("dlModalProgressWrap"));
  const wrap = el("taskProgressWrap");
  const dlWrap = el("dlModalProgressWrap");

  if (isDlModal && dlWrap) {
    if (wrap) wrap.classList.remove("active");
    dlWrap.style.display = "flex";
    el("dlModalProgressTitle").textContent = initialTitle;
    if (!reattached) {
      el("dlModalProgressPct").textContent = "1%";
      el("dlModalProgressFill").style.width = "1%";
      el("dlModalProgressStep").textContent = "Đang khởi tạo tiến trình...";
      el("dlModalProgressEta").textContent = "";
    }
  } else if (wrap) {
    wrap.classList.add("active");
    el("taskProgressTitleText").textContent = initialTitle;
    if (!reattached) {
      el("taskProgressPctText").textContent = "1%";
      el("taskProgressFill").style.width = "1%";
      el("taskProgressStepText").textContent = "Đang khởi tạo tiến trình...";
      el("taskProgressEtaText").textContent = "";
    }
  }

  let seenActive = Boolean(reattached);
  const pollOnce = async () => {
    if (!projectId) return;
    try {
      const res = await fetch(`/api/projects/${projectId}/progress`);
      if (!res.ok) return;
      const job = await res.json();
      if (!job || timer !== state.progressTimer || state.progressFinalDetail) return;
      if (job.active === false) {
        if (seenActive && job.status === "completed" && !job.quota_paused) {
          state.progressFinalDetail = job.detail || "✅ Hoàn tất.";
          const prefix = isDlModal ? "dlModalProgress" : "taskProgress";
          const suffix = isDlModal ? "" : "Text";
          el(prefix + "Step" + suffix).textContent = state.progressFinalDetail;
          el(prefix + "Pct" + suffix).textContent = "100%";
          el(prefix + "Fill").style.width = "100%";
          el(prefix + "Eta" + suffix).textContent = "";
        }
        if (job.cancelled) {
          state.jobCancelled = true;
          stopProgressPolling(true);
          showToast('Đã dừng tác vụ.');
        } else if (job.status === "failed") {
          state.jobFailed = true;
          stopProgressPolling(true);
          showToast(job.detail || job.error || 'Tác vụ thất bại.', true);
        } else if (state.progressReattached && seenActive) {
          stopProgressPolling(false);
          if (state.project && state.project.id === projectId) {
            loadProject(projectId).catch(() => {});
          }
        }
        return;
      }
      seenActive = true;

      const pct = Math.max(0, Math.min(100, Number(job.percent || 0)));
      const pctLabel = `${pct.toFixed(pct % 1 === 0 ? 0 : 1)}%`;
      const fillWidth = `${Math.max(2, pct)}%`;
      const titleText = job.title || initialTitle;
      const stepText = job.detail || job.step || "";
      let etaText = "";
      if (job.eta_sec && job.eta_sec > 0) {
        const rmMin = Math.floor(job.eta_sec / 60);
        const rmSec = job.eta_sec % 60;
        etaText = rmMin > 0 ? `Còn ~${rmMin}p ${rmSec}s` : `Còn ~${rmSec}s`;
      } else if (pct > 3 && pct < 99.5) {
        const elapsedSec = (Date.now() - state.progressStartTime) / 1000;
        const totalEstSec = (elapsedSec / pct) * 100;
        const remainSec = Math.max(1, Math.round(totalEstSec - elapsedSec));
        const rmMin = Math.floor(remainSec / 60);
        const rmSec = remainSec % 60;
        etaText = rmMin > 0 ? `Còn ~${rmMin}p ${rmSec}s` : `Còn ~${rmSec}s`;
      }

      clearTimeout(state.progressHideTimer);
      clearTimeout(state.dlHideTimer);
      if (isDlModal && dlWrap) {
        if (wrap) wrap.classList.remove("active");
        dlWrap.style.display = "flex";
        el("dlModalProgressTitle").textContent = titleText;
        el("dlModalProgressPct").textContent = pctLabel;
        el("dlModalProgressFill").style.width = fillWidth;
        el("dlModalProgressStep").textContent = stepText;
        el("dlModalProgressEta").textContent = etaText;
      } else if (wrap) {
        wrap.classList.add("active");
        el("taskProgressTitleText").textContent = titleText;
        el("taskProgressPctText").textContent = pctLabel;
        el("taskProgressFill").style.width = fillWidth;
        el("taskProgressStepText").textContent = stepText;
        el("taskProgressEtaText").textContent = etaText;
      }
    } catch (_) {}
  };

  const timer = setInterval(pollOnce, 420);
  state.progressTimer = timer;
  if (reattached) pollOnce();
}

async function syncActiveProjectProgress(projectId) {
  if (!projectId) return;
  try {
    const res = await fetch(`/api/projects/${projectId}/progress`);
    if (!res.ok) return;
    const job = await res.json();
    if (job && job.active) {
      if (!state.progressTimer || state.activeJobProjectId !== projectId) {
        startProgressPolling(projectId, job.title || "Đang xử lý tác vụ...", true);
      } else {
        const wrap = el("taskProgressWrap");
        if (wrap) wrap.classList.add("active");
      }
    }
  } catch (_) {}
}

const _extraProgressCards = new Map();

function upsertProgressCard(key, opts = {}) {
  const stack = el("taskProgressStack");
  if (!stack) return;
  let entry = _extraProgressCards.get(key);
  if (!entry) {
    const card = document.createElement("div");
    card.className = "task-progress-bar-wrap active";
    card.dataset.progressKey = key;
    card.innerHTML = `
      <div class="task-progress-header">
        <div class="task-progress-title">
          <span class="spinner"></span>
          <span class="tp-title"></span>
        </div>
        <div style="display:flex; align-items:center; gap:8px;">
          <span class="task-progress-pct tabular-nums tp-pct">0%</span>
          <button type="button" class="btn btn-sm btn-danger tp-cancel" style="display:none;"></button>
        </div>
      </div>
      <div class="task-progress-track">
        <div class="task-progress-fill tp-fill" style="width:2%;"></div>
      </div>
      <div class="task-progress-sub">
        <span class="tp-step"></span>
        <span class="tp-eta"></span>
      </div>`;
    stack.appendChild(card);
    entry = {
      card,
      titleEl: card.querySelector(".tp-title"),
      pctEl: card.querySelector(".tp-pct"),
      fillEl: card.querySelector(".tp-fill"),
      stepEl: card.querySelector(".tp-step"),
      etaEl: card.querySelector(".tp-eta"),
      cancelBtn: card.querySelector(".tp-cancel"),
      hideTimer: null,
      startedAt: Date.now(),
      onCancel: null,
    };
    entry.cancelBtn.addEventListener("click", async () => {
      if (typeof entry.onCancel === "function") {
        entry.cancelBtn.disabled = true;
        try { await entry.onCancel(); } finally { entry.cancelBtn.disabled = false; }
      }
    });
    _extraProgressCards.set(key, entry);
  }
  clearTimeout(entry.hideTimer);
  entry.hideTimer = null;
  entry.card.classList.add("active");
  const pct = Math.max(0, Math.min(100, Number(opts.percent ?? 0)));
  entry.titleEl.textContent = opts.title || (window.t ? window.t("ws.processing") : "Processing...");
  entry.pctEl.textContent = `${pct.toFixed(pct % 1 === 0 ? 0 : 1)}%`;
  entry.fillEl.style.width = `${Math.max(2, pct)}%`;
  entry.stepEl.textContent = opts.detail || "";
  entry.etaEl.textContent = opts.eta || "";
  entry.onCancel = opts.onCancel || null;
  if (opts.cancellable && opts.onCancel) {
    entry.cancelBtn.style.display = "";
    entry.cancelBtn.textContent = window.t ? window.t("ws.stop") : "Stop";
  } else {
    entry.cancelBtn.style.display = "none";
  }
}

function finishProgressCard(key, hideImmediate = false) {
  const entry = _extraProgressCards.get(key);
  if (!entry) return;
  clearTimeout(entry.hideTimer);
  if (hideImmediate) {
    entry.card.remove();
    _extraProgressCards.delete(key);
    return;
  }
  entry.pctEl.textContent = "100%";
  entry.fillEl.style.width = "100%";
  entry.hideTimer = setTimeout(() => {
    entry.card.remove();
    _extraProgressCards.delete(key);
  }, 900);
}

let _globalJobsTick = 0;
let _globalJobsHadActive = false;
const _managedRemoteKeys = new Set();

async function pollAllActiveJobs() {
  if (document.hidden) return;
  try {
    const res = await fetch("/api/jobs/active", { headers: { "X-Cineweave": "workspace" } });
    if (!res.ok) return;
    const data = await res.json();
    const jobs = Array.isArray(data.jobs) ? data.jobs : [];
    _globalJobsHadActive = jobs.length > 0;
    const primaryKey = state.progressTimer && state.activeJobProjectId ? `proj:${state.activeJobProjectId}` : "";
    const seen = new Set();
    for (const j of jobs) {
      if (!j || !j.key || j.key === primaryKey) continue;
      if (j.id === "global_import" && el("dlModalProgressWrap") && el("dlModalProgressWrap").style.display !== "none") {
        continue;
      }
      seen.add(j.key);
      _managedRemoteKeys.add(j.key);
      let eta = "";
      if (j.eta_sec && j.eta_sec > 0) {
        const rmMin = Math.floor(j.eta_sec / 60);
        const rmSec = j.eta_sec % 60;
        eta = rmMin > 0 ? `~${rmMin}m ${rmSec}s` : `~${rmSec}s`;
      }
      upsertProgressCard(j.key, {
        title: j.title,
        percent: j.percent,
        detail: j.detail,
        eta,
        cancellable: Boolean(j.cancellable),
        onCancel: j.cancellable
          ? async () => {
              const url =
                j.source === "workspace"
                  ? `/api/workspace/jobs/${encodeURIComponent(j.id)}/cancel`
                  : `/api/projects/${encodeURIComponent(j.id)}/cancel-job`;
              await fetch(url, { method: "POST", headers: { "X-Cineweave": "workspace" } });
              pollAllActiveJobs();
            }
          : null,
      });
    }
    for (const oldKey of Array.from(_managedRemoteKeys)) {
      if (!seen.has(oldKey)) {
        _managedRemoteKeys.delete(oldKey);
        finishProgressCard(oldKey, oldKey === primaryKey);
      }
    }
  } catch (_) {}
}

setInterval(() => {
  _globalJobsTick++;
  if (_globalJobsHadActive || _managedRemoteKeys.size > 0 || _globalJobsTick % 3 === 0) {
    pollAllActiveJobs();
  }
}, 1000);

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && state.project?.id) {
    syncActiveProjectProgress(state.project.id);
    pollAllActiveJobs();
  }
});
window.addEventListener("focus", () => {
  if (state.project?.id && !state.progressTimer) {
    syncActiveProjectProgress(state.project.id);
  }
  pollAllActiveJobs();
});

function stopProgressPolling(hideImmediate = true) {
  hideImmediate = hideImmediate || Boolean(state.jobCancelled);
  clearTimeout(state.progressHideTimer);
  clearTimeout(state.dlHideTimer);
  state.progressHideTimer = null;
  state.dlHideTimer = null;
  if (state.progressTimer) {
    clearInterval(state.progressTimer);
    state.progressTimer = null;
  }
  state.progressReattached = false;
  const wrap = el("taskProgressWrap");
  const dlWrap = el("dlModalProgressWrap");
  if (dlWrap && dlWrap.style.display !== "none") {
    if (hideImmediate) {
      dlWrap.style.display = "none";
    } else {
      el("dlModalProgressStep").textContent = state.progressFinalDetail || "✅ Hoàn tất.";
      el("dlModalProgressEta").textContent = "";
      el("dlModalProgressPct").textContent = "100%";
      el("dlModalProgressFill").style.width = "100%";
      state.dlHideTimer = setTimeout(() => {
        if (dlWrap && !state.progressTimer) dlWrap.style.display = "none";
      }, 700);
    }
  }
  if (!wrap) return;
  if (hideImmediate) {
    wrap.classList.remove("active");
  } else if (wrap.classList.contains("active")) {
    el("taskProgressStepText").textContent = state.progressFinalDetail || "✅ Hoàn tất.";
    el("taskProgressEtaText").textContent = "";
    el("taskProgressPctText").textContent = "100%";
    el("taskProgressFill").style.width = "100%";
    state.progressHideTimer = setTimeout(() => {
      if (!state.progressTimer) wrap.classList.remove("active");
    }, 900);
  }
}

function showQuotaCountdown(data, onAutoResumeCallback) {
  const card = el("quotaCountdownCard");
  if (!card) return;
  clearInterval(state.quotaCountdownTimer);
  state.quotaRemainSec = Math.max(5, parseInt(data.quota_reset_seconds || 45, 10));

  el("quotaCountdownMsg").textContent =
    data.message ||
    `Đã dịch và lưu an toàn ${data.translated_cues || 0}/${data.total_cues || 0} câu. Đang chờ Google Gemini mở lại hạn mức miễn phí...`;

  const renderTimer = () => {
    const hrs = Math.floor(state.quotaRemainSec / 3600);
    const mins = Math.floor((state.quotaRemainSec % 3600) / 60);
    const secs = state.quotaRemainSec % 60;
    el("quotaTimerDisplay").textContent =
      hrs > 0
        ? `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
        : `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  };

  renderTimer();
  card.classList.add("active");

  state.quotaCountdownTimer = setInterval(() => {
    state.quotaRemainSec = Math.max(0, state.quotaRemainSec - 1);
    renderTimer();
    if (state.quotaRemainSec <= 0) {
      clearInterval(state.quotaCountdownTimer);
      state.quotaCountdownTimer = null;
      if (el("chkQuotaAutoResume") && el("chkQuotaAutoResume").checked) {
        card.classList.remove("active");
        showToast("Hết thời gian chờ. Đang tiếp tục dịch...");
        if (typeof onAutoResumeCallback === "function") {
          onAutoResumeCallback();
        }
      }
    }
  }, 1000);
}

function hideQuotaCountdown() {
  clearInterval(state.quotaCountdownTimer);
  state.quotaCountdownTimer = null;
  const card = el("quotaCountdownCard");
  if (card) card.classList.remove("active");
}

// ---------------------------------------------------------------------------
// ADOBE PREMIERE-STYLE WORKSPACE LAYOUT SWITCHER
// ---------------------------------------------------------------------------
function setWorkspace(wsMode) {
  state.workspace = wsMode;
  document.body.classList.remove("ws-hide-left", "ws-hide-right");

  if (wsMode === "minimal") {
    document.body.classList.add("ws-hide-left", "ws-hide-right");
  } else if (wsMode === "translate") {
    document.body.classList.add("ws-hide-right");
    const subTab = document.querySelector('[data-left-tab="tab-subs"]');
    if (subTab) subTab.click();
  } else if (wsMode === "audio") {
    const voiceTab = document.querySelector('[data-left-tab="tab-voices"]');
    const audTab = document.querySelector('[data-right-tab="rtab-audio"]');
    if (voiceTab) voiceTab.click();
    if (audTab) audTab.click();
  } else if (wsMode === "color_sub" || wsMode === "effects") {
    document.body.classList.add("ws-hide-left");
    const subStyleTab = document.querySelector('[data-right-tab="rtab-substyle"]');
    if (subStyleTab) subStyleTab.click();
  } else if (wsMode === "full") {
    // Both left and right panels visible
  }

  document.querySelectorAll("[data-ws], [data-workspace]").forEach((btn) => {
    const mode = btn.dataset.ws || btn.dataset.workspace;
    btn.classList.toggle(
      "active",
      mode === wsMode || (wsMode === "color_sub" && mode === "effects") || (wsMode === "effects" && mode === "color_sub")
    );
  });
  syncWorkspaceToggleButtons();
  setTimeout(() => {
    renderVideoOverlays();
    renderTimeline();
  }, 60);
}

function syncWorkspaceToggleButtons() {
  const leftHidden = document.body.classList.contains("ws-hide-left");
  const rightHidden = document.body.classList.contains("ws-hide-right");
  if (el("btnToggleLeftPane")) {
    el("btnToggleLeftPane").classList.toggle("panel-toggle-active", !leftHidden);
    el("btnToggleLeftPane").setAttribute("aria-pressed", String(!leftHidden));
  }
  if (el("btnToggleRightPane")) {
    el("btnToggleRightPane").classList.toggle("panel-toggle-active", !rightHidden);
    el("btnToggleRightPane").setAttribute("aria-pressed", String(!rightHidden));
  }
}

function formatTimeMs(ms) {
  const totalSec = Math.max(0, (ms || 0) / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = (totalSec % 60).toFixed(1).padStart(4, "0");
  return `${String(mins).padStart(2, "0")}:${secs}`;
}

function _getUndoMaxDepth() {
  const cueLen = state.project && Array.isArray(state.project.cues) ? state.project.cues.length : 0;
  return cueLen > 1000 ? 25 : 40;
}

function _captureUndoSnapshot() {
  return JSON.stringify({
    cues: state.project.cues,
    blur_regions: state.project.blur_regions,
    subtitle_style: state.project.subtitle_style,
    audio_settings: state.project.audio_settings,
    glossary: state.project.glossary,
    tracks_state: state.project.tracks_state,
    bgm_file: state.project.bgm_file || null,
    bgm_name: state.project.bgm_name || null,
    bgm_url: state.project.bgm_url || null,
  });
}

function updateUndoRedoButtons() {
  const btnU = el("btnUndo");
  const btnR = el("btnRedo");
  if (btnU) {
    btnU.disabled = state.undoStack.length === 0;
    btnU.title = state.undoStack.length
      ? `Hoàn tác (Ctrl+Z · ${state.undoStack.length} bước)`
      : "Hoàn tác (Ctrl+Z)";
  }
  if (btnR) {
    btnR.disabled = state.redoStack.length === 0;
    btnR.title = state.redoStack.length
      ? `Làm lại (Ctrl+Y · ${state.redoStack.length} bước)`
      : "Làm lại (Ctrl+Y)";
  }
}

function pushUndoSnapshot() {
  if (!state.project) return;
  const snap = _captureUndoSnapshot();
  if (state.undoStack.length && state.undoStack[state.undoStack.length - 1] === snap) {
    updateUndoRedoButtons();
    return;
  }
  const maxDepth = _getUndoMaxDepth();
  state.undoStack.push(snap);
  while (state.undoStack.length > maxDepth) state.undoStack.shift();
  state.redoStack = [];
  updateUndoRedoButtons();
}

let _lastUndoGestureKey = "";
let _lastUndoGestureTs = 0;
function pushUndoSnapshotForGesture(gestureKey, cooldownMs = 1000) {
  const now = Date.now();
  if (gestureKey !== _lastUndoGestureKey || now - _lastUndoGestureTs > cooldownMs) {
    pushUndoSnapshot();
  }
  _lastUndoGestureKey = gestureKey;
  _lastUndoGestureTs = now;
}

window.pushUndoSnapshot = pushUndoSnapshot;
window.pushUndoSnapshotForGesture = pushUndoSnapshotForGesture;

function cancelPendingAutosave() {
  if (state.saveTimer) {
    clearTimeout(state.saveTimer);
    state.saveTimer = null;
  }
}

let activeAutosave = null;
let failedAutosaveId = null;

async function putTimelineSnapshot(id, body) {
  const result = await fetch(`/api/projects/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body,
  });
  if (!result.ok) throw Error("Không lưu được timeline; workspace được giữ lại.");
}

function scheduleSaveProject() {
  if (!state.project) return;
  cancelPendingAutosave();
  const targetId = state.project.id;
  state.saveTimer = setTimeout(async () => {
    state.saveTimer = null;
    if (!state.project || state.project.id !== targetId) return;
    const snapshot = JSON.stringify(state.project);
    const preceding = activeAutosave;
    const write = (async () => {
      if (preceding) await preceding;
      try {
        await putTimelineSnapshot(targetId, snapshot);
        if (failedAutosaveId === targetId) failedAutosaveId = null;
      } catch (e) {
        failedAutosaveId = targetId;
        console.error("Autosave error:", e);
      }
    })();
    activeAutosave = write;
    await write;
    if (activeAutosave === write) activeAutosave = null;
  }, 450);
}

async function flushTimelineEdits() {
  const hadScheduledSave = Boolean(state.saveTimer);
  cancelPendingAutosave();
  if (activeAutosave) await activeAutosave;
  const project = state.project;
  if (!project || (!hadScheduledSave && failedAutosaveId !== project.id)) return;
  failedAutosaveId = project.id;
  await putTimelineSnapshot(project.id, JSON.stringify(project));
  if (failedAutosaveId === project.id) failedAutosaveId = null;
}

let timelineFlush = null;
window.cinePrepareClose = async () => {
  if (timelineFlush) return timelineFlush;
  timelineFlush = flushTimelineEdits();
  try { await timelineFlush; }
  finally { timelineFlush = null; }
};

// ---------------------------------------------------------------------------
// INITIALIZATION
// ---------------------------------------------------------------------------
function updateTranslationModelField() {
  const mode = el("translateModeSelect").value;
  const isGemini = mode === "gemini" || mode === "hybrid";
  const isDeepSeek = mode === "deepseek" || mode === "hybrid_deepseek";
  el("geminiModelField").style.display = isGemini ? "" : "none";
  el("deepseekModelField").style.display = isDeepSeek ? "" : "none";
  const box = el("deepseekPeakWarning");
  if (!box) return;
  if (!isDeepSeek) {
    box.style.display = "none";
    return;
  }
  const now = new Date();
  const utcDay = now.getUTCDay(); // 0=Sun, 6=Sat
  const utcMins = now.getUTCHours() * 60 + now.getUTCMinutes();
  const isWeekday = utcDay >= 1 && utcDay <= 5;
  const isPeak = isWeekday && (
    (utcMins >= 1 * 60 && utcMins < 4 * 60) ||
    (utcMins >= 6 * 60 && utcMins < 10 * 60)
  );
  box.style.display = "block";
  if (isPeak) {
    box.style.background = "rgba(239, 68, 68, 0.14)";
    box.style.borderColor = "rgba(239, 68, 68, 0.65)";
    box.style.color = "#fca5a5";
    box.textContent =
      "⚠️ CẢNH BÁO GIỜ CAO ĐIỂM DEEPSEEK (T2–T6: 08:00–11:00 & 13:00–17:00 giờ VN): Chi phí tính x2 token! Khuyên dùng Gemini API (#1) hoặc chờ giờ thấp điểm (trưa 11:00–13:00, tối/đêm 17:00–08:00, T7–CN).";
  } else {
    box.style.background = "rgba(245, 158, 11, 0.12)";
    box.style.borderColor = "rgba(245, 158, 11, 0.50)";
    box.style.color = "#fcd34d";
    box.textContent =
      "ℹ️ DeepSeek đang ở giờ thấp điểm (giảm 50%). Lưu ý giờ cao điểm x2 token: T2–T6 khung 08:00–11:00 & 13:00–17:00 giờ VN.";
  }
}

const TM_GENRES = [
  "tien_hiep", "vo_hiep", "cung_dau", "hien_dai", "tong_tai", "hoc_duong",
  "trinh_tham", "kinh_di", "khoa_hoc_vien_tuong", "game_he_thong",
  "hai_doi_thuong", "hoat_hinh", "xuyen_khong", "review_phim",
];

function tmLabel(key, vars = {}) {
  return Object.entries(vars).reduce((s, [k, v]) => s.replaceAll(`{${k}}`, String(v)),
    window.t?.(`tm.${key}`) || key);
}

function tmLearnPayload(project, cue, previous) {
  const translated = (cue.translated_text || "").trim();
  return {
    project_id: project.id,
    cue_id: cue.id,
    source_text: cue.source_text,
    translated_text: cue.translated_text,
    old_translated_text: previous !== translated ? previous : "",
    style_profile: project.style_profile || "",
    speaker: cue.speaker || "",
    listener: cue.listener || "",
    scene_genre: cue.scene_genre || "",
  };
}

async function tmSaveCue(payload) {
  const response = await fetch("/api/knowledge/save-cue", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || !result.saved) {
    throw new Error(typeof result?.detail === "string" ? result.detail : tmLabel("learnError"));
  }
  if (typeof refreshKnowledgeStats === "function") refreshKnowledgeStats();
}

function tmParseTerms(text) {
  const pairs = new Map();
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const eq = line.indexOf("=");
    const zh = eq >= 0 ? line.slice(0, eq).trim() : "";
    const vi = eq >= 0 ? line.slice(eq + 1).trim() : "";
    if (!zh || !vi || zh.length > 80 || vi.length > 120 || /[\u3400-\u9fff]/u.test(vi)) return null;
    pairs.set(zh, vi);
  }
  if (pairs.size > 50) return null;
  return [...pairs].map(([zh, vi]) => ({zh, vi, kind: "term"}));
}

function tmApplyGenreRange(cues, first, last, genre) {
  if (!Number.isInteger(first) || !Number.isInteger(last) || first < 1 ||
      last < first || last > cues.length || (genre && !TM_GENRES.includes(genre))) return 0;
  for (const cue of cues.slice(first - 1, last)) {
    if (genre) cue.scene_genre = genre;
    else delete cue.scene_genre;
  }
  return last - first + 1;
}

function selectedTmCue() {
  return (state.project?.cues || []).find(cue => cue.id === state.selectedCueId);
}

function syncTmCueUI() {
  if (!el("tmContextFields")) return;
  const cues = state.project?.cues || [];
  const cue = selectedTmCue();
  el("tmSelectedCue").textContent = cue ? tmLabel("cue", {n: cues.indexOf(cue) + 1}) : tmLabel("noCue");
  for (const [id, key] of [["tmCueSpeaker", "speaker"], ["tmCueListener", "listener"]]) {
    el(id).disabled = !cue;
    el(id).value = cue?.[key] || "";
  }
  el("tmSceneGenre").value = cue?.scene_genre || "";
  const position = cue ? cues.indexOf(cue) + 1 : "";
  for (const id of ["tmSceneFirst", "tmSceneLast"]) {
    el(id).max = cues.length;
    el(id).value = position;
  }
  el("tmApplyScene").disabled = !cues.length;
  el("tmApproveCue").disabled = !cue;
}

let tmTermsView = null;

function tmSeriesView() {
  const project = state.project;
  return project ? JSON.stringify([project.id, project.name_scope || project.id]) : null;
}
let tmTermsRequest = 0;
let tmTermsRevision = null;

async function loadTmTerms(projectId) {
  const request = ++tmTermsRequest;
  tmTermsRevision = null;
  const field = el("tmLockedTerms"), save = el("tmSaveTerms");
  field.disabled = save.disabled = true;
  field.value = "";
  field.setCustomValidity("");
  if (!projectId) return;
  try {
    const response = await fetch(`/api/projects/${encodeURIComponent(projectId)}/tm-terms`);
    if (!response.ok) throw new Error();
    const {terms, revision} = await response.json();
    if (tmTermsRequest !== request || state.project?.id !== projectId) return;
    if (typeof revision !== "string") throw new Error();
    tmTermsRevision = revision;
    field.value = (Array.isArray(terms) ? terms : [])
      .filter(t => t?.zh && t.vi).map(t => `${t.zh}=${t.vi}`).join("\n");
    field.disabled = save.disabled = false;
  } catch {
    if (tmTermsRequest === request && state.project?.id === projectId) showToast(tmLabel("termsFailed"), true);
  }
}

async function showTmConflicts() {
  const view = tmSeriesView();
  const projectId = state.project?.id;
  if (!projectId) return;
  const button = el("tmViewConflicts"), results = el("tmConflictResults");
  button.disabled = true;
  results.replaceChildren();
  try {
    const res = await fetch(`/api/projects/${encodeURIComponent(projectId)}/tm-conflicts`);
    if (!res.ok) throw new Error();
    const {conflicts} = await res.json();
    if (tmSeriesView() !== view) return;
    if (!Array.isArray(conflicts) || !conflicts.length) {
      results.textContent = tmLabel("conflictsEmpty");
      return;
    }
    const info = document.createElement("p");
    info.textContent = tmLabel("conflictsHow");
    results.appendChild(info);
    const cap = value => String(value ?? "").slice(0, 300);
    for (const item of conflicts.slice(0, 30)) {
      const row = document.createElement("div");
      row.className = "tm-conflict-row";
      const genre = TM_GENRES.includes(item.genre) ? tmLabel(`genre.${item.genre}`) : cap(item.genre);
      for (const text of [
        [genre, cap(item.speaker), cap(item.listener)].filter(Boolean).join(" · "),
        cap(item.source_text),
        `${tmLabel("conflictCurrent")}: ${cap(item.current)}`,
        `${tmLabel("conflictAlt")}: ${cap(item.alternative)}`,
      ]) {
        if (!text) continue;
        const line = document.createElement("span");
        line.textContent = text;
        row.appendChild(line);
      }
      results.appendChild(row);
    }
  } catch {
    if (tmSeriesView() === view) results.textContent = tmLabel("conflictsError");
  } finally {
    button.disabled = false;
  }
}

function syncTmProjectUI() {
  if (!el("tmContextFields")) return;
  const project = state.project;
  el("tmContextFields").disabled = !project;
  el("tmPrimaryGenre").value = TM_GENRES.includes(project?.genre) ? project.genre : "auto";
  const tags = Array.isArray(project?.genre_tags) ? project.genre_tags : [];
  for (const option of el("tmSecondaryGenres").options) option.selected = tags.includes(option.value);
  const view = tmSeriesView();
  if (tmTermsView !== view) {
    tmTermsView = view;
    el("tmConflictResults").replaceChildren();
    loadTmTerms(project?.id || null);
  }
  syncTmCueUI();
}

function setupTmContext() {
  if (!el("tmContextFields")) return;
  const choices = TM_GENRES.map(id => [id, `genre.${id}`]);
  for (const [id, entries] of [
    ["tmPrimaryGenre", [["auto", "automatic"], ...choices]],
    ["tmSecondaryGenres", choices],
    ["tmSceneGenre", [["", "inherit"], ...choices]],
  ]) {
    el(id).replaceChildren(...entries.map(([key, label]) => {
      const option = document.createElement("option");
      option.value = key;
      option.dataset.i18n = `tm.${label}`;
      option.textContent = tmLabel(label);
      return option;
    }));
  }
  el("tmPrimaryGenre").addEventListener("change", e => {
    if (!state.project) return;
    state.project.genre = e.target.value;
    state.project.genre_tags = (Array.isArray(state.project.genre_tags) ? state.project.genre_tags : [])
      .filter(v => v !== e.target.value);
    // Force the story-bible detector or manual preset to use the new choice.
    state.project.auto_context_bible = null;
    state.project.style_profile = "";
    syncTmProjectUI();
    scheduleSaveProject();
  });
  el("tmSecondaryGenres").addEventListener("change", e => {
    if (!state.project) return;
    state.project.genre_tags = [...e.target.selectedOptions].map(o => o.value)
      .filter(id => id !== state.project.genre && TM_GENRES.includes(id));
    for (const option of e.target.options) option.selected = state.project.genre_tags.includes(option.value);
    scheduleSaveProject();
  });
  const terms = el("tmLockedTerms");
  terms.addEventListener("input", () => terms.setCustomValidity(""));
  el("tmLoadTerms").addEventListener("click", () => loadTmTerms(state.project?.id));
  el("tmViewConflicts").addEventListener("click", showTmConflicts);
  el("tmSaveTerms").addEventListener("click", async () => {
    const projectId = state.project?.id;
    if (!projectId || terms.disabled) return;
    const pairs = tmParseTerms(terms.value);
    terms.setCustomValidity(pairs ? "" : tmLabel("termsError"));
    if (!pairs) {
      terms.reportValidity();
      return;
    }
    const request = tmTermsRequest;
    const save = el("tmSaveTerms");
    save.disabled = true;
    const load = el("tmLoadTerms");
    load.disabled = true;
    try {
      const response = await fetch(`/api/projects/${encodeURIComponent(projectId)}/tm-terms`, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({terms: pairs, revision: tmTermsRevision}),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || typeof result.revision !== "string") {
        throw new Error(typeof result.detail === "string" ? result.detail : tmLabel("termsFailed"));
      }
      if (tmTermsRequest === request && state.project?.id === projectId) {
        tmTermsRevision = result.revision;
        showToast(tmLabel("termsSaved"));
      }
    } catch (error) {
      if (tmTermsRequest === request && state.project?.id === projectId) showToast(error.message || tmLabel("termsFailed"), true);
    } finally {
      load.disabled = false;
      if (tmTermsRequest === request && state.project?.id === projectId) save.disabled = false;
    }
  });
  for (const [id, key] of [["tmCueSpeaker", "speaker"], ["tmCueListener", "listener"]]) {
    el(id).addEventListener("change", e => {
      const cue = selectedTmCue();
      if (!cue) return;
      pushUndoSnapshot();
      cue[key] = e.target.value.trim();
      e.target.value = cue[key];
      renderCueList();
      renderTimeline();
      scheduleSaveProject();
    });
  }
  el("tmApproveCue").addEventListener("click", async () => {
    const project = state.project, cue = selectedTmCue();
    if (!project || !cue?.source_text?.trim() || !cue?.translated_text?.trim()) {
      showToast(tmLabel("noTranslation"), true);
      return;
    }
    const payload = tmLearnPayload(project, cue, "");
    const button = el("tmApproveCue");
    button.disabled = true;
    try {
      await window.cinePrepareClose?.();
      if (state.project !== project) return;
      await tmSaveCue(payload);
      if (state.project === project) showToast(tmLabel("approved"));
    } catch (e) {
      if (state.project === project) showToast(e.message, true);
    } finally {
      button.disabled = !selectedTmCue();
    }
  });
  el("tmApplyScene").addEventListener("click", () => {
    const cues = state.project?.cues || [];
    const first = Number(el("tmSceneFirst").value), last = Number(el("tmSceneLast").value);
    if (!Number.isInteger(first) || !Number.isInteger(last) || first < 1 || last < first || last > cues.length) {
      showToast(tmLabel("rangeError"), true);
      return;
    }
    pushUndoSnapshot();
    const n = tmApplyGenreRange(cues, first, last, el("tmSceneGenre").value);
    if (!n) return;
    syncTmCueUI();
    scheduleSaveProject();
    showToast(tmLabel("rangeSaved", {n}));
  });
  window.CineI18n?.onChange(syncTmCueUI);
  syncTmProjectUI();
}

async function initApp() {
  el("translateModeSelect").addEventListener("change", updateTranslationModelField);
  updateTranslationModelField();
  setupTabs();
  initSubtitleCustomizer();
  setupInspectorBindings();
  setupTmContext();
  setupVideoOverlayDragging();
  setupTimelineInteractions();
  setupTopbarActions();
  setupPaneResizers();
  setupKeyboardShortcuts();

  try {
    const [settingsRes, voicesRes, projectsRes] = await Promise.all([
      fetch("/api/settings").then((r) => r.json()),
      fetch("/api/voices").then((r) => r.json()),
      fetch("/api/projects").then((r) => r.json()),
    ]);

    if (settingsRes.gemini_api_keys) {
      el("geminiApiKeysInput").value = settingsRes.gemini_api_keys.join("\n");
    }
    if (settingsRes.default_model) {
      el("geminiModelSelect").value = settingsRes.default_model;
    }
    if (settingsRes.deepseek_api_keys && el("deepseekApiKeysInput")) {
      el("deepseekApiKeysInput").value = settingsRes.deepseek_api_keys.join("\n");
    }
    if (settingsRes.deepseek_base_url && el("deepseekBaseUrlInput")) {
      el("deepseekBaseUrlInput").value = settingsRes.deepseek_base_url;
    }
    if (settingsRes.deepseek_model && el("deepseekModelSelect")) {
      el("deepseekModelSelect").value = settingsRes.deepseek_model;
    }
    if (el("vaultStatusText")) {
      const v = settingsRes.vault || {};
      const dsCount = v.deepseek_key_count || 0;
      const dsNote = dsCount > 0 ? ` + ${dsCount} DeepSeek` : "";
      const active = settingsRes.gemini_api_keys?.length || settingsRes.deepseek_api_keys?.length;
      el("vaultStatusText").textContent = active
        ? `Đã nạp ${settingsRes.gemini_api_keys?.length || 0} khóa Gemini và ${settingsRes.deepseek_api_keys?.length || 0} khóa DeepSeek. Không cần mở két lại.`
        : v.exists
        ? `Két key đã mã hóa (${v.key_count || 0} Gemini${dsNote}). Nhập mật khẩu và bấm Mở để dùng.`
        : "Chưa khóa két key. Nhập mật khẩu rồi bấm Khóa để lưu an toàn.";
    }

window.updateAutoContextBadge = function (proj) {
  const badge = el("autoContextBadge");
  if (!badge) return;
  const bible = proj && proj.auto_context_bible;
  if (bible && bible.bucket) {
    const sLbl = bible.setting_label || "Tự động";
    const nLbl = bible.narrative_label || "";
    badge.textContent = nLbl ? `${sLbl} · ${nLbl}` : `${sLbl}`;
    const charCount = Array.isArray(bible.key_characters) ? bible.key_characters.length : 0;
    const summary = bible.setting_summary || sLbl;
    badge.title = `${summary}${charCount ? ` · Đã khóa ${charCount} nhân vật chính` : ""} (${bible.bucket})`;
  } else {
    badge.textContent = window.t ? window.t("st.autoDetect") : "Auto";
    badge.title = "Auto-detect context, characters and pronouns";
  }
  const cfgSum = el("translateConfigSummary");
  if (cfgSum) {
    const mode = el("translateModeSelect")?.value || "gemini";
    const engineLabel = mode === "deepseek" ? "DeepSeek" : "Gemini";
    cfgSum.textContent = `${engineLabel} · ${badge.textContent}`;
  }
};

    state.voices = voicesRes.voices || [];
    renderVoiceList();

    state.projects = projectsRes.projects || [];
    renderProjectSelector();

    if (state.projects.length > 0) {
      const requestedProject = new URLSearchParams(location.search).get("project");
      await loadProject(state.projects.some(p => p.id === requestedProject) ? requestedProject : state.projects[0].id);
    }
  } catch (err) {
    showToast("Lỗi khởi tạo ứng dụng: " + err.message, true);
  }
}

function setupTabs() {
  document.querySelectorAll("[data-left-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-left-tab]").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".panel-left .tab-content").forEach((c) => c.classList.remove("active"));
      btn.classList.add("active");
      el(btn.dataset.leftTab).classList.add("active");
    });
  });

  document.querySelectorAll("[data-right-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-right-tab]").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".panel-right .tab-content").forEach((c) => c.classList.remove("active"));
      btn.classList.add("active");
      el(btn.dataset.rightTab).classList.add("active");
    });
  });
}

function renderProjectSelector() {
  const sel = el("projectSelect");
  sel.innerHTML = "";
  state.projects.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = `${p.name} (${p.cues_count} ${t("st.cuesUnit")})`;
    sel.appendChild(opt);
  });
}

let _loadProjectSeq = 0;

async function loadProject(projectId) {
  const reqSeq = ++_loadProjectSeq;
  try {
    await window.cinePrepareClose();
  } catch (e) {
    if (reqSeq === _loadProjectSeq) showToast(e.message, true);
    return;
  }
  if (reqSeq !== _loadProjectSeq) return;
  window.cineProject?.(projectId);
  const res = await fetch(`/api/projects/${projectId}`);
  if (!res.ok) {
    showToast(`Không tải được dự án (${res.status})`, true);
    return;
  }
  const proj = await res.json();
  if (reqSeq !== _loadProjectSeq) return;
  state.project = proj;
  window.cineProject?.(proj.id, proj.name);
  state.tlCustomWindowStartSec = 0;
  state.tlWindowStartSec = 0;
  state.activeTtsCueId = null;
  state._ttsSched = null;
  if (el("ttsPreviewAudio")) {
    el("ttsPreviewAudio").pause();
    el("ttsPreviewAudio").removeAttribute("src");
  }
  if (el("bgmPreviewAudio")) {
    el("bgmPreviewAudio").pause();
    el("bgmPreviewAudio").currentTime = 0;
  }
  window.resetNameReviewUI?.();
  el("filmZh").value = "";
  el("filmVi").value = "";
  state.undoStack = [];
  state.redoStack = [];
  updateUndoRedoButtons();
  state.selectedCueId = proj.cues && proj.cues.length ? proj.cues[0].id : null;
  if (window.CineWeaveSubtitle && window.CineWeaveSubtitle.store) {
    window.CineWeaveSubtitle.store.loadFromProject(proj, state.selectedCueId);
  }

  el("projectSelect").value = proj.id;
  for (const id of ["ttsInspection", "exportInspection", "projectRecoveryPoints"]) el(id)?.replaceChildren();
  if (typeof window.updateAutoContextBadge === "function") window.updateAutoContextBadge(proj);
  el("chkCondenseDub").checked = proj.condense_for_dubbing !== false;
  if (el("narrationModeSelect")) el("narrationModeSelect").value = "single_narrator";
  el("chkAutoSpeedFit").checked = proj.auto_speed_fit !== false;

  const video = el("mainVideo");
  video.src = proj.video_url + "?t=" + Date.now();
  video.load();

  if (proj.bgm_url) {
    el("bgmPreviewAudio").src = proj.bgm_url;
    el("bgmStatusText").textContent = `Nhạc nền: ${proj.bgm_name || proj.bgm_file}`;
    if (el("btnRemoveBgm")) el("btnRemoveBgm").style.display = "inline-flex";
  } else {
    el("bgmPreviewAudio").pause();
    el("bgmPreviewAudio").removeAttribute("src");
    el("bgmStatusText").textContent = "Chưa chọn nhạc nền";
    if (el("btnRemoveBgm")) el("btnRemoveBgm").style.display = "none";
  }

  syncInspectorFromProject();
  renderAllViews();
  syncActiveProjectProgress(proj.id);
}

function renderAllViews() {
  if (!state.project) return;
  renderCueList();
  renderVoiceList();
  renderExportsList();
  renderVideoOverlays();
  renderTimeline();
}

// ---------------------------------------------------------------------------
// LEFT PANEL: CUES, GLOSSARY, VOICES, EXPORTS
// ---------------------------------------------------------------------------
const translationLabels = {
  approved: "Dùng bản đã duyệt", legacy_memory: "Từ kho cũ",
  ai_with_hint: "AI dịch có gợi ý", ai_new: "AI dịch mới", edited: "Người dùng chỉnh",
};
const translationReasons = {
  same_context: "Khớp bộ phim, thể loại cảnh, người nói và người nghe.",
  missing_roles: "Thiếu người nói hoặc người nghe để tự dùng bản đã duyệt.",
  open_conflict: "Bản cùng bối cảnh đang có xung đột.",
  no_approved_match: "Không có bản đã duyệt khớp bối cảnh.",
  locked_term_mismatch: "Bản trong kho không khớp tên hoặc thuật ngữ đã khóa.",
};
const ttsIssueLabels = {
  missing: "Chưa có giọng", stale: "Giọng đã cũ", timing: "Cần căn lại",
  failed: "Tạo lỗi, cần thử lại", unverified: "Giọng cũ chưa xác minh", over_speed: "Giọng có thể đọc quá nhanh",
};

function displayInspection(target, data, projectId, exportDialog = false) {
  if (!target || state.project?.id !== projectId) return;
  target.replaceChildren();
  for (const line of [...(data.errors || []), ...(data.warnings || [])]) {
    const msg = document.createElement("p");
    msg.textContent = line;
    target.append(msg);
  }
  const issues = data.cue_issues || [];
  if (!issues.length && !target.childElementCount) {
    target.textContent = "Không thấy vấn đề trong các mục đã kiểm.";
  }
  for (const status of Object.keys(ttsIssueLabels)) {
    const group = issues.filter(issue => issue.status === status);
    if (!group.length) continue;
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = `${ttsIssueLabels[status]}: ${group.length} câu`;
    details.append(summary);
    details.addEventListener("toggle", () => {
      if (!details.open || details.childElementCount > 1) return;
      for (const row of group) {
        if (!row.id) continue;
        const item = document.createElement("button");
        item.type = "button";
        item.className = "btn btn-sm";
        item.textContent = `#${row.index}`;
        item.addEventListener("click", () => {
          if (state.project?.id !== projectId) return;
          if (exportDialog) el("btnCancelExportModal")?.click();
          state.cueSearchQuery = "";
          if (el("cueSearchInput")) el("cueSearchInput").value = "";
          selectCue(row.id, true);
        });
        details.append(item);
      }
    });
    target.append(details);
  }
}

function renderCueList() {
  const container = el("cueListContainer");
  const project = state.project;
  const cues = project.cues || [];
  const translatedCount = cues.filter((c) => (c.translated_text || "").trim()).length;
  const ttsCount = cues.filter((c) => Boolean(c.tts_audio_url || c.tts_file)).length;
  const trWord = window.t ? window.t("mod.transBadge") : "translated";
  el("cueCountBadge").textContent = `${translatedCount}/${cues.length} ${trWord}`;
  if (el("ttsCountBadge")) el("ttsCountBadge").textContent = `${ttsCount}/${cues.length} TTS`;
  container.innerHTML = "";

  if (!cues.length) {
    const empty = document.createElement("div");
    empty.className = "cue-empty-state";
    empty.textContent = window.t ? window.t("st.emptySubs") : "No subtitles yet.";
    container.appendChild(empty);
    if (el("cuePageInfo")) el("cuePageInfo").textContent = "1/1";
    if (el("btnCuePrevPage")) el("btnCuePrevPage").disabled = true;
    if (el("btnCueNextPage")) el("btnCueNextPage").disabled = true;
    return;
  }

  const q = (state.cueSearchQuery || "").toLowerCase().trim();
  const indexedCues = cues
    .map((cue, idx) => ({ cue, idx }))
    .filter(({ cue, idx }) => {
      if (!q) return true;
      const hay = `#${idx + 1} ${cue.source_text || ""} ${cue.translated_text || ""} ${cue.speaker || ""}`.toLowerCase();
      return hay.includes(q);
    });

  const totalPages = Math.max(1, Math.ceil(indexedCues.length / state.cuePageSize));
  if (state.cuePage > totalPages) state.cuePage = totalPages;
  if (state.cuePage < 1) state.cuePage = 1;

  const startOffset = (state.cuePage - 1) * state.cuePageSize;
  const pageItems = indexedCues.slice(startOffset, startOffset + state.cuePageSize);

  if (el("cuePageInfo")) {
    el("cuePageInfo").textContent = `${state.cuePage}/${totalPages}`;
    el("cuePageInfo").title = t("st.pageInfoTitle")
      .replace("{page}", state.cuePage)
      .replace("{total}", totalPages)
      .replace("{n}", indexedCues.length);
  }
  if (el("btnCuePrevPage")) el("btnCuePrevPage").disabled = state.cuePage <= 1;
  if (el("btnCueNextPage")) el("btnCueNextPage").disabled = state.cuePage >= totalPages;

  const viVoices = state.voices.filter((v) => v.is_vietnamese);
  const voiceOptionsHtml = (selectedVoice) =>
    viVoices
      .map(
        (v) =>
          `<option value="${v.voice_type}" ${v.voice_type === selectedVoice ? "selected" : ""}>${v.display_name}</option>`
      )
      .join("");

  pageItems.forEach(({ cue, idx }) => {
    const card = document.createElement("div");
    card.className = "cue-item" + (cue.id === state.selectedCueId ? " active" : "");
    const hasTts = Boolean(cue.tts_audio_url);
    const speedTag = (cue.tts_speed && cue.tts_speed > 1.01 ? ` (${cue.tts_speed}x)` : "") + (cue.over_speed ? " (!)" : "");
    const activeVoiceCode = cue.voice_type || state.project.default_voice;
    const matchedVoice = viVoices.find((v) => v.voice_type === activeVoiceCode);
    const shortVoiceName = matchedVoice
      ? matchedVoice.display_name.replace(/^🇻🇳\s*/, "").split(" (")[0]
      : activeVoiceCode;
    const speakerLabel = (cue.speaker || "").trim() || "Nhân vật";

    card.innerHTML = `
      <div class="cue-header">
        <div style="display:flex; align-items:center; gap:5px;">
          <span class="cue-badge">#${idx + 1}</span>
          ${translationLabels[cue.translation_origin] ? `<button type="button" class="cue-badge" data-origin-info title="${translationReasons[cue.translation_reason] || ""}">${translationLabels[cue.translation_origin]}</button>` : ""}
          <span class="tabular-nums" style="cursor:pointer; color:var(--cw-accent-text); font-family:var(--cw-font-mono);" data-seek="${cue.start_ms}">
            ${formatTimeMs(cue.start_ms)} → ${formatTimeMs(cue.end_ms)}
          </span>
        </div>
        <div style="display:flex; gap:6px; align-items:center;">
          ${hasTts ? `
            <button class="btn btn-sm btn-emerald" data-play-tts-idx="${idx}" style="padding:2px 8px; font-size:11px;" title="${t("st.play")}">
              ${t("st.play")}${speedTag}
            </button>
            <button class="btn btn-sm" data-tts-idx="${idx}" style="padding:2px 6px; font-size:11px;" title="${t("st.genVoiceCueTitle")}">
              ↺
            </button>
          ` : `
            <button class="btn btn-sm" data-tts-idx="${idx}" style="padding:2px 8px; font-size:11px;" title="${t("st.genVoiceCueTitle")}">
              ${t("mod.genVoice")}
            </button>
          `}
        </div>
      </div>
      <div class="cue-text-pair">
        <input type="text" class="cue-input-zh" value="${(cue.source_text || "").replace(/"/g, "&quot;")}"
          placeholder="${t("st.srcPlaceholder")}" data-zh-idx="${idx}" />
        <input type="text" class="cue-input-vi" value="${(cue.translated_text || "").replace(/"/g, "&quot;")}"
          placeholder="${t("st.viPlaceholder")}" data-vi-idx="${idx}" />
      </div>
    `;

    card.querySelector("[data-origin-info]")?.addEventListener("click", () => {
      const message = translationReasons[cue.translation_reason] || translationLabels[cue.translation_origin];
      if (message) showToast(`${message} Sửa ô tiếng Việt chỉ đổi câu này; dùng “Duyệt câu” để cập nhật kho.`);
    });
    card.addEventListener("click", (e) => {
      if (["INPUT", "SELECT", "BUTTON"].includes(e.target.tagName)) return;
      selectCue(cue.id, true);
    });

    container.appendChild(card);
  });

  // Event listeners for cue inputs
  container.querySelectorAll("[data-seek]").forEach((sp) => {
    sp.addEventListener("click", () => {
      const ms = parseInt(sp.dataset.seek, 10);
      el("mainVideo").currentTime = ms / 1000.0;
    });
  });

  container.querySelectorAll("[data-zh-idx]").forEach((inp) => {
    inp.addEventListener("input", () => {
      const idx = parseInt(inp.dataset.zhIdx, 10);
      pushUndoSnapshotForGesture(`cue-zh-${idx}`);
      state.project.cues[idx].source_text = inp.value;
      renderVideoOverlays();
      renderTimeline();
      scheduleSaveProject();
    });
  });

  container.querySelectorAll("[data-vi-idx]").forEach((inp) => {
    inp.addEventListener("input", () => {
      const idx = parseInt(inp.dataset.viIdx, 10);
      pushUndoSnapshotForGesture(`cue-vi-${idx}`);
      state.project.cues[idx].translated_text = inp.value;
      state.project.cues[idx].translation_origin = "edited";
      state.project.cues[idx].translation_reason = null;
      renderVideoOverlays();
      renderTimeline();
      scheduleSaveProject();
    });

  });

  container.querySelectorAll("[data-play-tts-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = parseInt(btn.dataset.playTtsIdx, 10);
      const cue = state.project.cues[idx];
      if (cue && cue.tts_audio_url) {
        const aud = el("ttsPreviewAudio");
        aud.src = cue.tts_audio_url + "?t=" + Date.now();
        aud.play();
      }
    });
  });

  container.querySelectorAll("[data-tts-idx]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const idx = parseInt(btn.dataset.ttsIdx, 10);
      const cue = state.project.cues[idx];
      const projectId = state.project.id;
      btn.disabled = true;
      btn.textContent = "Đang tạo...";
      const cueCardKey = `local:tts-cue:${cue.id}`;
      upsertProgressCard(cueCardKey, {
        title: `Đang tạo giọng đọc câu #${idx + 1}...`,
        percent: 35,
        detail: "Đang tổng hợp âm thanh TTS...",
      });
      try {
        await window.cinePrepareClose?.();
        if (state.project?.id !== projectId) {finishProgressCard(cueCardKey, false);return;}
        const res = await fetch(`/api/projects/${projectId}/tts-cue`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            cue_id: cue.id,
            text: cue.translated_text || cue.source_text,
            voice_type: cue.voice_type,
            auto_speed_fit: el("chkAutoSpeedFit") ? el("chkAutoSpeedFit").checked : true,
          }),
        });
        const data = await res.json();
        if (!res.ok && window.showNameReviewBlock?.(data.detail, projectId)) {
          finishProgressCard(cueCardKey, true);
          return;
        }
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Lỗi TTS");
        finishProgressCard(cueCardKey, false);
        if (state.project?.id !== projectId) return;
        state.project = data.project;
        renderCueList();
        renderTimeline();
        const updatedCue = state.project.cues[idx];
        if (updatedCue && updatedCue.tts_audio_url) {
          const aud = el("ttsPreviewAudio");
          aud.src = updatedCue.tts_audio_url + "?t=" + Date.now();
          aud.play();
        }
        showToast(`Đã tạo giọng đọc câu #${idx + 1} (${data.tts_info.applied_speed}x)`);
      } catch (err) {
        finishProgressCard(cueCardKey, true);
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  });
}

function renderVoiceList() {
  const container = el("voiceListContainer");
  if (!container) return;
  const langFilter = el("voiceLangFilter").value;
  const query = (el("voiceSearchInput").value || "").toLowerCase().trim();
  const defVoice = state.project ? state.project.default_voice : "BV074_streaming";

  const curVoiceObj = state.voices.find((v) => v.voice_type === defVoice);
  const curBadge = el("currentNarratorBadge");
  if (curBadge) {
    curBadge.textContent = curVoiceObj
      ? `${curVoiceObj.display_name}`
      : `${defVoice}`;
  }

  // Sync quick narrator dropdown in Subtitles tab
  const quickSel = el("quickNarratorSelect");
  if (quickSel) {
    const viPool = state.voices.filter((v) => v.is_vietnamese);
    const pool = viPool.length ? viPool : state.voices;
    quickSel.innerHTML = pool
      .map(
        (v) =>
          `<option value="${escapeTimelineHtml(v.voice_type)}" ${v.voice_type === defVoice ? "selected" : ""}>${escapeTimelineHtml(v.display_name)}</option>`
      )
      .join("");
    if (defVoice && !pool.some((v) => v.voice_type === defVoice)) {
      const opt = document.createElement("option");
      opt.value = defVoice;
      opt.textContent = curVoiceObj ? curVoiceObj.display_name : defVoice;
      opt.selected = true;
      quickSel.prepend(opt);
    }
    if (!quickSel._cwBound) {
      quickSel._cwBound = true;
      quickSel.addEventListener("change", () => {
        if (!state.project) return;
        const vCode = quickSel.value;
        state.project.default_voice = vCode;
        state.project.narration_mode = "single_narrator";
        (state.project.cues || []).forEach((c) => { c.voice_type = vCode; });
        (state.project.glossary || []).forEach((g) => { g.voice_type = vCode; });
        renderVoiceList();
        renderCueList();
        scheduleSaveProject();
      });
    }
  }
  const quickPreviewBtn = el("btnQuickPreviewNarrator");
  if (quickPreviewBtn && !quickPreviewBtn._cwBound) {
    quickPreviewBtn._cwBound = true;
    quickPreviewBtn.addEventListener("click", async () => {
      const vt = el("quickNarratorSelect")?.value || state.project?.default_voice;
      if (!vt) return;
      quickPreviewBtn.disabled = true;
      try {
        const res = await fetch("/api/voices/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ voice_type: vt }),
        });
        if (!res.ok) throw new Error("Preview failed");
        const blob = await res.blob();
        if (state._lastVoicePreviewBlobUrl) URL.revokeObjectURL(state._lastVoicePreviewBlobUrl);
        const url = URL.createObjectURL(blob);
        state._lastVoicePreviewBlobUrl = url;
        const aud = el("ttsPreviewAudio");
        aud.src = url;
        aud.play().catch(() => {});
      } catch (err) {
        showToast(err.message, true);
      } finally {
        quickPreviewBtn.disabled = false;
      }
    });
  }

  const filtered = state.voices.filter((v) => {
    if (langFilter === "vi-VN" && !v.is_vietnamese) return false;
    if (langFilter === "zh-CN" && !v.lang.toLowerCase().startsWith("zh")) return false;
    if (query && !`${v.display_name} ${v.voice_type}`.toLowerCase().includes(query)) return false;
    return true;
  });

  el("voiceCountBadge").textContent = `${filtered.length} ${window.t ? window.t("st.voicesUnit") : "voices"}`;
  container.innerHTML = "";

  filtered.forEach((v) => {
    const row = document.createElement("div");
    row.className = "voice-item" + (v.voice_type === defVoice ? " selected" : "");
    row.innerHTML = `
      <div>
        <div class="voice-name">${escapeTimelineHtml(v.display_name)}</div>
        <div class="voice-meta">${escapeTimelineHtml(v.voice_type)} · ${escapeTimelineHtml(v.lang)}</div>
      </div>
      <div style="display:flex; gap:6px;">
        <button class="btn btn-sm" data-preview-voice="${escapeTimelineHtml(v.voice_type)}">Nghe thử</button>
        <button class="btn btn-sm ${v.voice_type === defVoice ? "btn-emerald" : "btn-primary"}" data-select-voice="${escapeTimelineHtml(v.voice_type)}">
          ${v.voice_type === defVoice ? "✓ Mặc định" : "Chọn"}
        </button>
      </div>
    `;
    container.appendChild(row);
  });

  container.querySelectorAll("[data-preview-voice]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const vt = btn.dataset.previewVoice;
      btn.disabled = true;
      btn.textContent = "Đang tạo...";
      try {
        const res = await fetch("/api/voices/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ voice_type: vt }),
        });
        if (!res.ok) throw new Error("Không thể tải âm thanh nghe thử");
        const blob = await res.blob();
        if (state._lastVoicePreviewBlobUrl) {
          URL.revokeObjectURL(state._lastVoicePreviewBlobUrl);
        }
        const url = URL.createObjectURL(blob);
        state._lastVoicePreviewBlobUrl = url;
        const aud = el("ttsPreviewAudio");
        aud.src = url;
        aud.play().catch(() => {});
      } catch (err) {
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
        btn.textContent = "Nghe thử";
      }
    });
  });

  container.querySelectorAll("[data-select-voice]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!state.project) return;
      const vCode = btn.dataset.selectVoice;
      state.project.default_voice = vCode;
      state.project.narration_mode = "single_narrator";
      if (state.project.cues) {
        state.project.cues.forEach((c) => {
          c.voice_type = vCode;
        });
      }
      if (state.project.glossary) {
        state.project.glossary.forEach((g) => {
          g.voice_type = vCode;
        });
      }
      renderVoiceList();
      renderCueList();
      scheduleSaveProject();
      const mv = state.voices.find((v) => v.voice_type === vCode);
      showToast(`Đã chọn giọng: ${mv ? mv.display_name : vCode}`);
    });
  });
}

function renderExportsList() {
  const container = el("exportHistoryContainer");
  if (!container) return;
  const exportsList = (state.project && state.project.exports) || [];
  container.innerHTML = "";
  if (!exportsList.length) {
    container.innerHTML = `<div style="font-size:11.5px; color:var(--text-secondary);">${window.t ? window.t("mod.noExports") : "No exports yet."}</div>`;
    return;
  }
  exportsList.forEach((ex) => {
    const item = document.createElement("div");
    item.className = "cue-item";
    const safePath = escapeTimelineHtml(ex.saved_path || "");
    const safeKind = escapeTimelineHtml(ex.kind || "");
    const safeFilename = escapeTimelineHtml(ex.filename || "export.mp4");
    const safeUrl = ex.url ? escapeTimelineHtml(ex.url) : "";
    const savedPathHtml = ex.saved_path
      ? `<div style="font-size:10.5px; color:var(--cw-accent-text); word-break:break-all; margin-top:2px;">${safePath}</div>`
      : "";
    const mediaButtonsHtml = safeUrl
      ? `<a class="btn btn-sm btn-emerald" href="${safeUrl}?download=1" download="${safeFilename}" style="text-decoration:none;">Tải MP4</a>
         <button class="btn btn-sm" data-play-export="${safeUrl}">Xem</button>`
      : "";
    item.innerHTML = `
      <div class="cue-header">
        <strong style="color:var(--cw-text-primary);">${safeKind}</strong>
        <span class="tabular-nums">${ex.size_mb} MB · ${ex.duration_sec}s</span>
      </div>
      ${savedPathHtml}
      <div style="display:flex; gap:6px; margin-top:4px; flex-wrap:wrap;">
        ${mediaButtonsHtml}
        ${
          ex.saved_path
            ? `<button class="btn btn-sm btn-primary" data-open-folder="${safePath}">Mở thư mục</button>`
            : ""
        }
      </div>
    `;
    container.appendChild(item);
  });

  container.querySelectorAll("[data-play-export]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetUrl = btn.dataset.playExport;
      if (!targetUrl) return;
      const video = el("mainVideo");
      video.src = targetUrl + "?t=" + Date.now();
      video.play().catch(() => {});
      showToast("Đang phát video MP4 đã xuất!");
    });
  });

  container.querySelectorAll("[data-open-folder]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await fetch("/api/dialog/open-folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: btn.dataset.openFolder }),
      });
    });
  });
}

// ---------------------------------------------------------------------------
// RIGHT PANEL: INSPECTOR CONTROLS (SUBTITLE STYLE, BLUR REGION, AUDIO MIXER)
// ---------------------------------------------------------------------------
function syncSelectedCueAudioUI() {
  syncTmCueUI();
  if (!state.project) return;
  const cues = state.project.cues || [];
  const cue = cues.find((c) => c.id === state.selectedCueId);
  if (cue) {
    const volPct = Math.round((cue.volume ?? 1.0) * 100);
    const spd = +(cue.tts_speed ?? 1.0).toFixed(2);
    if (el("selectedCueVolRange")) el("selectedCueVolRange").value = volPct;
    if (el("lblSelectedCueVol")) el("lblSelectedCueVol").textContent = volPct;
    if (el("tlClipVolRange")) el("tlClipVolRange").value = volPct;
    if (el("lblTlClipVol")) el("lblTlClipVol").textContent = `${volPct}%`;
    if (el("selectedCueSpeedRange")) el("selectedCueSpeedRange").value = spd;
    if (el("lblSelectedCueSpeed")) el("lblSelectedCueSpeed").textContent = spd;
    if (el("lblSelectedClipBadge")) el("lblSelectedClipBadge").textContent = `Câu #${cue.index}`;
  } else {
    if (el("lblSelectedClipBadge")) el("lblSelectedClipBadge").textContent = "Chưa chọn";
  }
}

function initSubtitleCustomizer() {
  const cw = window.CineWeaveSubtitle;
  if (!cw || !cw.store) return;

  cw.store.bindProjectAccessors(
    () => state.project,
    () => scheduleSaveProject()
  );

  const panelMount = el("subtitleStylePanelMount");
  if (panelMount && cw.SubtitleStylePanel) {
    window.subtitlePanel = new cw.SubtitleStylePanel(panelMount, cw.store);
  }

  const canvasEl = el("subtitlePreviewCanvas");
  const videoEl = el("mainVideo");
  if (canvasEl && videoEl && cw.SubtitlePreviewCanvas) {
    window.subtitlePreview = new cw.SubtitlePreviewCanvas(canvasEl, videoEl, cw.store, () => {
      if (!state.project) return null;
      const tracksState = state.project.tracks_state || {};
      if (tracksState.sub_muted) return null;
      const curMs = (videoEl.currentTime || 0) * 1000;
      return (
        (state.project.cues || []).find((c) => {
          const dur = c.tts_duration_ms || c.end_ms - c.start_ms;
          return curMs >= c.start_ms && curMs <= Math.max(c.end_ms, c.start_ms + dur);
        }) ||
        (state.project.cues || []).find((c) => c.id === state.selectedCueId) ||
        null
      );
    });
  }
}

function syncInspectorFromProject() {
  if (!state.project) return;
  syncTmProjectUI();
  if (window.CineWeaveSubtitle && window.CineWeaveSubtitle.store) {
    window.CineWeaveSubtitle.store.loadFromProject(state.project, state.selectedCueId);
  }

  const blurList = state.project.blur_regions || [];
  if (state.activeBlurIdx >= blurList.length) state.activeBlurIdx = 0;
  const blur = blurList[state.activeBlurIdx] || {
    enabled: true,
    x_pct: 7,
    y_pct: 80.5,
    w_pct: 86,
    h_pct: 7.5,
    sigma: 24,
    mode: "gaussian",
  };
  el("chkBlurEnabled").checked = blur.enabled !== false;
  el("blurModeSelect").value = blur.mode || "gaussian";
  el("blurSigmaRange").value = blur.sigma || 24;
  el("lblBlurSigma").textContent = blur.sigma || 24;
  el("blurXRange").value = blur.x_pct ?? 7;
  el("lblBlurX").textContent = blur.x_pct ?? 7;
  el("blurYRange").value = blur.y_pct ?? 80.5;
  el("lblBlurY").textContent = blur.y_pct ?? 80.5;
  el("blurWRange").value = blur.w_pct ?? 86;
  el("lblBlurW").textContent = blur.w_pct ?? 86;
  el("blurHRange").value = blur.h_pct ?? 7.5;
  el("lblBlurH").textContent = blur.h_pct ?? 7.5;

  const aud = state.project.audio_settings || {};
  el("audioOrigVol").value = Math.round((aud.original_volume ?? 0.25) * 100);
  el("lblOrigVol").textContent = Math.round((aud.original_volume ?? 0.25) * 100);
  el("audioTtsVol").value = Math.round((aud.tts_volume ?? 1.25) * 100);
  el("lblTtsVol").textContent = Math.round((aud.tts_volume ?? 1.25) * 100);
  el("audioBgmVol").value = Math.round((aud.bgm_volume ?? 0.2) * 100);
  el("lblBgmVol").textContent = Math.round((aud.bgm_volume ?? 0.2) * 100);
  el("chkAutoDucking").checked = aud.auto_ducking !== false;
  el("audioDuckRatio").value = Math.round((aud.ducking_ratio ?? 0.2) * 100);
  el("lblDuckRatio").textContent = Math.round((aud.ducking_ratio ?? 0.2) * 100);
  el("chkVocalReduction").checked = Boolean(aud.vocal_reduction);

  syncSelectedCueAudioUI();
}

function setupInspectorBindings() {

  const alignSubtitleToBlur = (b, persist = true) => {
    if (!state.project || !b) return;
    const cx = Math.max(4, Math.min(96, +(Number(b.x_pct || 0) + Number(b.w_pct || 0) / 2).toFixed(1)));
    const cy = Math.max(6, Math.min(95, +(Number(b.y_pct || 0) + Number(b.h_pct || 0) / 2).toFixed(1)));
    state.project.subtitle_style = state.project.subtitle_style || {};
    state.project.subtitle_style.posX = cx;
    state.project.subtitle_style.posY = cy;
    state.project.subtitle_style.pos_x_pct = cx;
    state.project.subtitle_style.pos_y_pct = cy;
    if (window.CineWeaveSubtitle && window.CineWeaveSubtitle.store) {
      window.CineWeaveSubtitle.store.updateStyle({ posX: cx, posY: cy }, { persist });
    }
    if (window.CineWeaveSubtitle && window.CineWeaveSubtitle.preview) {
      window.CineWeaveSubtitle.preview.render();
    }
  };
  window.alignSubtitleToBlur = alignSubtitleToBlur;

  const bindBlur = (e) => {
    if (!state.project) return;
    pushUndoSnapshotForGesture("blur-inspector");
    if (!state.project.blur_regions || !state.project.blur_regions.length) {
      state.project.blur_regions = [{ id: "blur-1", start_ms: 0, end_ms: state.project.duration_ms }];
      state.activeBlurIdx = 0;
    }
    const b = state.project.blur_regions[state.activeBlurIdx] || state.project.blur_regions[0];
    b.enabled = el("chkBlurEnabled").checked;
    b.mode = el("blurModeSelect").value;
    b.user_adjusted = true;
    b.sigma = parseInt(el("blurSigmaRange").value, 10);
    el("lblBlurSigma").textContent = b.sigma;
    b.x_pct = parseFloat(el("blurXRange").value);
    el("lblBlurX").textContent = b.x_pct;
    b.y_pct = parseFloat(el("blurYRange").value);
    el("lblBlurY").textContent = b.y_pct;
    b.w_pct = parseFloat(el("blurWRange").value);
    el("lblBlurW").textContent = b.w_pct;
    b.h_pct = parseFloat(el("blurHRange").value);
    el("lblBlurH").textContent = b.h_pct;
    const isGeomSlider = e && e.target && ["blurXRange", "blurYRange", "blurWRange", "blurHRange"].includes(e.target.id);
    if (isGeomSlider && el("chkSubFollowBlur") && el("chkSubFollowBlur").checked) {
      alignSubtitleToBlur(b, false);
    }
    renderVideoOverlays();
    renderTimeline();
    scheduleSaveProject();
  };

  [
    "chkBlurEnabled",
    "blurModeSelect",
    "blurSigmaRange",
    "blurXRange",
    "blurYRange",
    "blurWRange",
    "blurHRange",
  ].forEach((id) => el(id).addEventListener("input", bindBlur));

  if (el("btnAutoDetectHardsub")) {
    el("btnAutoDetectHardsub").addEventListener("click", async () => {
      if (!state.project) {
        showToast("Hãy mở hoặc nạp video trước khi nhận diện Hardsub.", "warning");
        return;
      }
      const btn = el("btnAutoDetectHardsub");
      const origText = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Đang quét...";
      startProgressPolling(state.project.id, "Đang tìm vùng phụ đề gốc...");
      try {
        const res = await fetch(`/api/projects/${state.project.id}/detect-hardsub?apply=false`, {
          method: "POST",
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Lỗi nhận diện Hardsub");
        stopProgressPolling(false);
        if (!data.detected) {
          showToast(data.message || "Không phát hiện vùng hardsub rõ ràng.", "warning");
          return;
        }

        // Push single Undo snapshot so Ctrl+Z reverts both Blur & Subtitle typography/position
        pushUndoSnapshot();
        const br = data.blur_region;
        const sp = data.subtitle_pos;
        const sf = data.subtitle_fit || {};

        if (!state.project.blur_regions || !state.project.blur_regions.length) {
          state.project.blur_regions = [
            {
              id: "blur-1",
              name: "Che Hardsub Tiếng Trung",
              enabled: true,
              x_pct: br.x_pct,
              y_pct: br.y_pct,
              w_pct: br.w_pct,
              h_pct: br.h_pct,
              sigma: br.sigma || 22,
              mode: "gaussian",
              start_ms: 0,
              end_ms: state.project.duration_ms || 0,
            },
          ];
        }
        const idx = state.activeBlurIdx || 0;
        const targetRegion = state.project.blur_regions[idx] || state.project.blur_regions[0];
        targetRegion.enabled = true;
        targetRegion.auto_detected = true;
        targetRegion.user_adjusted = false;
        targetRegion.x_pct = br.x_pct;
        targetRegion.y_pct = br.y_pct;
        targetRegion.w_pct = br.w_pct;
        targetRegion.h_pct = br.h_pct;
        if (br.sigma != null) targetRegion.sigma = br.sigma;

        if (el("chkBlurEnabled")) el("chkBlurEnabled").checked = true;
        el("blurXRange").value = br.x_pct;
        el("blurYRange").value = br.y_pct;
        el("blurWRange").value = br.w_pct;
        el("blurHRange").value = br.h_pct;
        if (el("lblBlurX")) el("lblBlurX").textContent = br.x_pct;
        if (el("lblBlurY")) el("lblBlurY").textContent = br.y_pct;
        if (el("lblBlurW")) el("lblBlurW").textContent = br.w_pct;
        if (el("lblBlurH")) el("lblBlurH").textContent = br.h_pct;
        if (br.sigma != null) {
          if (el("blurSigmaRange")) el("blurSigmaRange").value = br.sigma;
          if (el("lblBlurSigma")) el("lblBlurSigma").textContent = br.sigma;
        }

        // Sync subtitle position & typography to fit cleanly inside detected Blur region
        state.project.subtitle_style = state.project.subtitle_style || {};
        state.project.subtitle_style.posX = sp.posX;
        state.project.subtitle_style.posY = sp.posY;
        state.project.subtitle_style.pos_x_pct = sp.posX;
        state.project.subtitle_style.pos_y_pct = sp.posY;
        const stylePatch = { posX: sp.posX, posY: sp.posY };
        if (sf.fontSize != null) {
          state.project.subtitle_style.fontSize = sf.fontSize;
          state.project.subtitle_style.font_size_pct = sf.fontSize;
          stylePatch.fontSize = sf.fontSize;
        }
        if (sf.strokeWidth != null) {
          state.project.subtitle_style.strokeWidth = sf.strokeWidth;
          state.project.subtitle_style.stroke_width = sf.strokeWidth;
          stylePatch.strokeWidth = sf.strokeWidth;
        }
        if (sf.bgOpacity != null) {
          state.project.subtitle_style.bgOpacity = sf.bgOpacity;
          state.project.subtitle_style.bg_opacity = sf.bgOpacity > 1 ? Math.max(0, Math.min(1, sf.bgOpacity / 100.0)) : sf.bgOpacity;
          stylePatch.bgOpacity = sf.bgOpacity;
        }
        if (window.CineWeaveSubtitle && window.CineWeaveSubtitle.store) {
          const st = window.CineWeaveSubtitle.store;
          const prevScope = st.editScope;
          st.editScope = "global";
          st.updateStyle(stylePatch, { recordUndo: false });
          st.editScope = prevScope;
        }

        renderVideoOverlays();
        renderTimeline();
        scheduleSaveProject();
        showToast(`${data.message}`);
      } catch (err) {
        stopProgressPolling(true);
        showToast(err.message || "Không thể nhận diện Hardsub", "error");
      } finally {
        btn.disabled = false;
        btn.textContent = origText;
      }
    });
  }

  el("btnAlignBlurToSub").addEventListener("click", () => {
    if (!state.project) return;
    const regions = state.project.blur_regions || [];
    const b = regions[state.activeBlurIdx] || regions[0];
    if (!b) return;
    pushUndoSnapshot();
    alignSubtitleToBlur(b, true);
    renderVideoOverlays();
    scheduleSaveProject();
  });

  const bindAudio = () => {
    if (!state.project) return;
    pushUndoSnapshotForGesture("audio-master");
    state.project.audio_settings = state.project.audio_settings || {};
    const aud = state.project.audio_settings;
    aud.original_volume = parseInt(el("audioOrigVol").value, 10) / 100.0;
    el("lblOrigVol").textContent = el("audioOrigVol").value;
    aud.tts_volume = parseInt(el("audioTtsVol").value, 10) / 100.0;
    el("lblTtsVol").textContent = el("audioTtsVol").value;
    aud.bgm_volume = parseInt(el("audioBgmVol").value, 10) / 100.0;
    el("lblBgmVol").textContent = el("audioBgmVol").value;
    aud.auto_ducking = el("chkAutoDucking").checked;
    aud.ducking_ratio = parseInt(el("audioDuckRatio").value, 10) / 100.0;
    el("lblDuckRatio").textContent = el("audioDuckRatio").value;
    aud.vocal_reduction = el("chkVocalReduction").checked;

    // Apply volume updates immediately while playing
    const bgmEl = el("bgmPreviewAudio");
    if (bgmEl) bgmEl.volume = Math.max(0, Math.min(1.0, aud.bgm_volume));
    syncPlaybackLoop();
    scheduleSaveProject();
  };

  [
    "audioOrigVol",
    "audioTtsVol",
    "audioBgmVol",
    "chkAutoDucking",
    "audioDuckRatio",
    "chkVocalReduction",
  ].forEach((id) => {
    const node = el(id);
    if (!node) return;
    node.addEventListener("input", bindAudio);
    if (node.type === "checkbox") node.addEventListener("change", bindAudio);
  });

  // Per-Clip Volume & Speed bindings (Right Audio Tab + Timeline Toolbar)
  const applySelectedClipVolume = (volPct) => {
    if (!state.project) return;
    pushUndoSnapshotForGesture("clip-vol");
    const volRatio = Math.max(0, Math.min(2.0, volPct / 100.0));
    if (el("selectedCueVolRange")) el("selectedCueVolRange").value = volPct;
    if (el("lblSelectedCueVol")) el("lblSelectedCueVol").textContent = volPct;
    if (el("tlClipVolRange")) el("tlClipVolRange").value = volPct;
    if (el("lblTlClipVol")) el("lblTlClipVol").textContent = `${volPct}%`;

    const targetCueIndices = state.selectedTargets
      .filter((t) => t.track === "sub" || t.track === "tts")
      .map((t) => t.idx);

    if (targetCueIndices.length > 0) {
      targetCueIndices.forEach((idx) => {
        if (state.project.cues[idx]) state.project.cues[idx].volume = volRatio;
      });
    } else if (state.selectedCueId) {
      const cue = (state.project.cues || []).find((c) => c.id === state.selectedCueId);
      if (cue) cue.volume = volRatio;
    }
    syncPlaybackLoop();
    renderTimeline();
    scheduleSaveProject();
  };

  if (el("selectedCueVolRange")) {
    el("selectedCueVolRange").addEventListener("input", (e) => {
      applySelectedClipVolume(parseInt(e.target.value, 10));
    });
  }
  if (el("tlClipVolRange")) {
    el("tlClipVolRange").addEventListener("input", (e) => {
      applySelectedClipVolume(parseInt(e.target.value, 10));
    });
  }
  if (el("selectedCueSpeedRange")) {
    el("selectedCueSpeedRange").addEventListener("input", (e) => {
      if (!state.project) return;
      const spd = parseFloat(e.target.value) || 1.0;
      if (el("lblSelectedCueSpeed")) el("lblSelectedCueSpeed").textContent = spd.toFixed(2);
      const cue = (state.project.cues || []).find((c) => c.id === state.selectedCueId);
      if (cue) {
        pushUndoSnapshotForGesture(`clip-speed-${cue.id}`);
        if (!cue.tts_baked_speed) cue.tts_baked_speed = cue.tts_speed || 1.0;
        if (!cue.tts_baked_duration_ms && cue.tts_duration_ms) {
          cue.tts_baked_duration_ms = cue.tts_duration_ms;
        }
        const relRate = Math.max(0.5, Math.min(2.0, spd / (cue.tts_baked_speed || 1.0)));
        cue.tts_speed = Number(spd.toFixed(2));
        cue.tts_playback_rate = Number(relRate.toFixed(3));
        if (cue.tts_baked_duration_ms > 0) {
          cue.tts_duration_ms = Math.max(200, Math.round(cue.tts_baked_duration_ms / relRate));
        }
        syncPlaybackLoop();
        renderTimeline();
        renderCueList();
        scheduleSaveProject();
      }
    });
  }

  el("voiceLangFilter").addEventListener("change", renderVoiceList);
  el("voiceSearchInput").addEventListener("input", renderVoiceList);
}

// ---------------------------------------------------------------------------
// INTERACTIVE VIDEO PREVIEW OVERLAY (LIVE BLUR + DRAGGABLE SUBTITLES)
// ---------------------------------------------------------------------------
function getRenderedVideoRect(layerEl, videoEl) {
  const rect = layerEl ? layerEl.getBoundingClientRect() : { width: 1, height: 1 };
  const cw = rect.width || 1;
  const ch = rect.height || 1;
  const vw =
    (videoEl && videoEl.videoWidth) || (state.project && state.project.width) || 1920;
  const vh =
    (videoEl && videoEl.videoHeight) || (state.project && state.project.height) || 1080;
  const videoAspect = vw / vh;
  const boxAspect = cw / ch;
  if (boxAspect > videoAspect) {
    const rh = ch;
    const rw = ch * videoAspect;
    return { x: (cw - rw) / 2, y: 0, w: rw, h: rh };
  }
  const rw = cw;
  const rh = cw / videoAspect;
  return { x: 0, y: (ch - rh) / 2, w: rw, h: rh };
}

function renderVideoOverlays() {
  if (!state.project) return;
  const video = el("mainVideo");
  const layer = el("videoOverlayLayer");
  const curMs = (video.currentTime || 0) * 1000;
  const tracksState = state.project.tracks_state || {};

  // 1. Live Blur Region Box (aligned 100% to actual rendered video rect, matching FFmpeg vw x vh)
  const blurBox = el("liveBlurOverlay");
  const blurRegions = state.project.blur_regions || [];
  const isBlurActiveAtCur = (b) =>
    b &&
    b.enabled !== false &&
    curMs >= (b.start_ms || 0) &&
    curMs <= (b.end_ms || state.project.duration_ms || 999999999);

  let shownIdx = -1;
  if (
    state.activeBlurIdx >= 0 &&
    state.activeBlurIdx < blurRegions.length &&
    isBlurActiveAtCur(blurRegions[state.activeBlurIdx])
  ) {
    shownIdx = state.activeBlurIdx;
  } else {
    shownIdx = blurRegions.findIndex(isBlurActiveAtCur);
  }
  const activeBlur = shownIdx >= 0 ? blurRegions[shownIdx] : null;

  if (activeBlur && !tracksState.blur_muted) {
    const vRect = getRenderedVideoRect(layer, video);
    blurBox.dataset.activeBlurIdx = String(shownIdx);
    blurBox.style.display = "block";
    blurBox.style.left = `${vRect.x + ((activeBlur.x_pct || 0) / 100) * vRect.w}px`;
    blurBox.style.top = `${vRect.y + ((activeBlur.y_pct || 0) / 100) * vRect.h}px`;
    blurBox.style.width = `${((activeBlur.w_pct || 0) / 100) * vRect.w}px`;
    blurBox.style.height = `${((activeBlur.h_pct || 0) / 100) * vRect.h}px`;
    if (activeBlur.mode === "dark_bar") {
      blurBox.style.backdropFilter = "none";
      blurBox.style.backgroundColor = "rgba(8, 12, 20, 0.78)";
    } else {
      const pxBlur = Math.max(2, Math.round((activeBlur.sigma || 20) * 0.55));
      blurBox.style.backdropFilter = `blur(${pxBlur}px)`;
      blurBox.style.webkitBackdropFilter = `blur(${pxBlur}px)`;
      blurBox.style.backgroundColor = "rgba(15, 23, 42, 0.18)";
    }
  } else {
    blurBox.style.display = "none";
    delete blurBox.dataset.activeBlurIdx;
  }

  // 2. Live Styled Subtitle Overlay (Canvas WYSIWYG)
  if (window.subtitlePreview) {
    window.subtitlePreview.render();
  }
}

function setupVideoOverlayDragging() {
  const layer = el("videoOverlayLayer");
  const video = el("mainVideo");
  const blurBox = el("liveBlurOverlay");
  const resizeHandle = el("blurResizeHandle");

  let mode = null; // "blur-move", "blur-resize"
  let startX = 0;
  let startY = 0;
  let origX = 0;
  let origY = 0;
  let origW = 0;
  let origH = 0;

  const resolveDisplayedBlur = () => {
    const regions = (state.project && state.project.blur_regions) || [];
    const dsIdx = parseInt(blurBox.dataset.activeBlurIdx, 10);
    if (!Number.isNaN(dsIdx) && regions[dsIdx]) {
      state.activeBlurIdx = dsIdx;
      return regions[dsIdx];
    }
    return regions[state.activeBlurIdx] || regions[0] || null;
  };

  resizeHandle.addEventListener("mousedown", (e) => {
    if (!state.project || (state.project.tracks_state && state.project.tracks_state.blur_locked)) return;
    e.stopPropagation();
    const b = resolveDisplayedBlur();
    if (!b) return;
    pushUndoSnapshot();
    mode = "blur-resize";
    startX = e.clientX;
    startY = e.clientY;
    origW = b.w_pct;
    origH = b.h_pct;
  });

  blurBox.addEventListener("mousedown", (e) => {
    if (e.target === resizeHandle) return;
    if (!state.project || (state.project.tracks_state && state.project.tracks_state.blur_locked)) return;
    e.stopPropagation();
    const b = resolveDisplayedBlur();
    if (!b) return;
    pushUndoSnapshot();
    mode = "blur-move";
    startX = e.clientX;
    startY = e.clientY;
    origX = b.x_pct;
    origY = b.y_pct;
  });

  window.addEventListener("mousemove", (e) => {
    if (!mode || !state.project) return;
    const vRect = getRenderedVideoRect(layer, video);
    if (!vRect.w || !vRect.h) return;
    const dxPct = ((e.clientX - startX) / vRect.w) * 100;
    const dyPct = ((e.clientY - startY) / vRect.h) * 100;

    if (mode === "blur-move") {
      const b = state.project.blur_regions[state.activeBlurIdx] || state.project.blur_regions[0];
      if (!b) return;
      b.x_pct = Math.max(0, Math.min(100 - b.w_pct, +(origX + dxPct).toFixed(1)));
      b.y_pct = Math.max(0, Math.min(100 - b.h_pct, +(origY + dyPct).toFixed(1)));
      if (el("chkSubFollowBlur") && el("chkSubFollowBlur").checked && typeof window.alignSubtitleToBlur === "function") {
        window.alignSubtitleToBlur(b, false);
      }
      syncInspectorFromProject();
      renderVideoOverlays();
    } else if (mode === "blur-resize") {
      const b = state.project.blur_regions[state.activeBlurIdx] || state.project.blur_regions[0];
      if (!b) return;
      b.w_pct = Math.max(5, Math.min(100 - b.x_pct, +(origW + dxPct).toFixed(1)));
      b.h_pct = Math.max(2, Math.min(100 - b.y_pct, 50, +(origH + dyPct).toFixed(1)));
      if (el("chkSubFollowBlur") && el("chkSubFollowBlur").checked && typeof window.alignSubtitleToBlur === "function") {
        window.alignSubtitleToBlur(b, false);
      }
      syncInspectorFromProject();
      renderVideoOverlays();
    }
  });

  window.addEventListener("mouseup", () => {
    if (mode) {
      const b = state.project && state.project.blur_regions
        ? (state.project.blur_regions[state.activeBlurIdx] || state.project.blur_regions[0])
        : null;
      if (b && el("chkSubFollowBlur") && el("chkSubFollowBlur").checked && typeof window.alignSubtitleToBlur === "function") {
        window.alignSubtitleToBlur(b, true);
      }
      mode = null;
      scheduleSaveProject();
    }
  });
}

// ---------------------------------------------------------------------------
// VIDEO TRANSPORT & LIVE MULTI-TRACK AUDIO SYNCHRONIZATION
// ---------------------------------------------------------------------------
function escapeTimelineHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function _pacingSegments() {
  const pPlan = state.project && state.project.pacing_plan;
  if (!pPlan || !pPlan.enabled || !Array.isArray(pPlan.segments) || !pPlan.segments.length) {
    return null;
  }
  return pPlan.segments;
}

function _mapOrigToRenderMs(origMs) {
  const segs = _pacingSegments();
  if (!segs) return origMs;
  const t = Number(origMs) || 0;
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    const o0 = Number(s.orig_start_ms) || 0;
    const o1 = Number(s.orig_end_ms) || 0;
    const r0 = Number(s.render_start_ms) || 0;
    const spd = Math.max(0.5, Math.min(2.0, Number(s.video_speed) || 1.0));
    if (t <= o1 || i === segs.length - 1) {
      return Math.max(0, Math.round(r0 + (t - o0) / spd));
    }
  }
  return t;
}

function _mapRenderToOrigMs(renderMs) {
  const segs = _pacingSegments();
  if (!segs) return renderMs;
  const t = Number(renderMs) || 0;
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    const o0 = Number(s.orig_start_ms) || 0;
    const r0 = Number(s.render_start_ms) || 0;
    const r1 = Number(s.render_end_ms) || 0;
    const spd = Math.max(0.5, Math.min(2.0, Number(s.video_speed) || 1.0));
    if (t <= r1 || i === segs.length - 1) {
      return Math.max(0, Math.round(o0 + (t - r0) * spd));
    }
  }
  return t;
}

function updatePacingSummaryPill() {
  const pill = el("btnTlPacingJump");
  if (!pill) return;
  const segs = _pacingSegments();
  const cues = (state.project && state.project.cues) || [];
  const slowSegs = segs ? segs.filter((s) => (Number(s.video_speed) || 1.0) < 0.995) : [];
  const tightCues = cues.filter((c) => Boolean(c.over_speed));
  const pPlan = (state.project && state.project.pacing_plan) || {};
  const extraSec = segs
    ? Math.max(0, ((Number(pPlan.total_render_ms) || 0) - (Number(pPlan.total_orig_ms) || 0)) / 1000)
    : 0;
  if (!slowSegs.length && !tightCues.length) {
    pill.hidden = true;
    return;
  }
  const parts = [];
  if (slowSegs.length) parts.push(t("tl.slowSegs").replace("{n}", slowSegs.length));
  if (tightCues.length) parts.push(t("tl.tightCues").replace("{n}", tightCues.length));
  if (extraSec >= 0.1) parts.push(`+${extraSec.toFixed(1)}s`);
  pill.textContent = parts.join(" · ");
  pill.title = t("tl.pacingJumpTitle");
  pill.classList.toggle("has-tight", tightCues.length > 0);
  pill.hidden = false;
}

function _pacingSpeedAtOrigMs(origMs) {
  const segs = _pacingSegments();
  if (!segs) return 1.0;
  for (let i = 0; i < segs.length; i++) {
    const seg = segs[i];
    if (origMs >= (seg.orig_start_ms || 0) && origMs <= (seg.orig_end_ms || 0)) {
      return Math.max(0.5, Math.min(2.0, Number(seg.video_speed) || 1.0));
    }
  }
  return 1.0;
}

// Integrate real playback duration (ms) -> projected original video span (ms) across pacing speed boundaries
function _origEndFromPlaybackDurMs(startOrigMs, playbackDurMs) {
  const segs = _pacingSegments();
  if (!segs || playbackDurMs <= 0) return startOrigMs + Math.max(0, playbackDurMs);
  let curOrig = startOrigMs;
  let remPlay = playbackDurMs;
  for (let i = 0; i < segs.length && remPlay > 0.001; i++) {
    const seg = segs[i];
    const s0 = seg.orig_start_ms || 0;
    const s1 = seg.orig_end_ms || 0;
    if (s1 <= curOrig) continue;
    if (curOrig < s0) {
      const gap = s0 - curOrig;
      if (remPlay <= gap) return Math.round(curOrig + remPlay);
      remPlay -= gap;
      curOrig = s0;
    }
    const spd = Math.max(0.5, Math.min(2.0, Number(seg.video_speed) || 1.0));
    const segOrigAvail = s1 - curOrig;
    const segPlayAvail = segOrigAvail / spd;
    if (remPlay <= segPlayAvail) {
      return Math.round(curOrig + remPlay * spd);
    }
    remPlay -= segPlayAvail;
    curOrig = s1;
  }
  return Math.round(curOrig + remPlay);
}

// Integrate original video span [fromOrigMs, toOrigMs] -> elapsed real playback ms across pacing speed boundaries
function _playbackElapsedBetweenMs(fromOrigMs, toOrigMs) {
  if (toOrigMs <= fromOrigMs) return 0;
  const segs = _pacingSegments();
  if (!segs) return toOrigMs - fromOrigMs;
  let curOrig = fromOrigMs;
  let elapsed = 0;
  for (let i = 0; i < segs.length && curOrig < toOrigMs; i++) {
    const seg = segs[i];
    const s0 = seg.orig_start_ms || 0;
    const s1 = seg.orig_end_ms || 0;
    if (s1 <= curOrig) continue;
    if (curOrig < s0) {
      const endGap = Math.min(toOrigMs, s0);
      elapsed += endGap - curOrig;
      curOrig = endGap;
      if (curOrig >= toOrigMs) break;
    }
    const spd = Math.max(0.5, Math.min(2.0, Number(seg.video_speed) || 1.0));
    const segEnd = Math.min(toOrigMs, s1);
    elapsed += (segEnd - curOrig) / spd;
    curOrig = segEnd;
  }
  if (curOrig < toOrigMs) elapsed += toOrigMs - curOrig;
  return elapsed;
}

function _ttsScheduleFingerprint(cues) {
  const list = cues || [];
  let h = list.length * 31;
  for (let i = 0; i < list.length; i++) {
    const c = list[i];
    h = (h * 33 + (c.start_ms || 0) + (c.end_ms || 0) * 3 + (c.tts_duration_ms || 0) * 7 + (c.is_merged_duplicate ? 1 : 0)) | 0;
  }
  const segs = _pacingSegments();
  const pKey = segs ? `${segs.length}:${segs[0]?.video_speed || 1}:${segs[segs.length - 1]?.orig_end_ms || 0}` : "0";
  return `${list.length}:${h}:${pKey}`;
}

function computeTtsSchedule(cues) {
  const MAX_DRIFT_MS = 350;
  const RIPPLE_GAP_MS = 20;
  const list = cues || [];
  const n = list.length;
  const sched = new Array(n);
  let playheadMs = 0;

  for (let i = 0; i < n; i++) {
    const c = list[i];
    if (c.is_merged_duplicate) {
      sched[i] = { start: -1, end: -1, drift: 0, overflow: false };
      continue;
    }
    const origStart = c.start_ms || 0;
    const schedStart =
      origStart >= playheadMs
        ? origStart
        : Math.min(origStart + MAX_DRIFT_MS, playheadMs + RIPPLE_GAP_MS);
    const rawDur = c.tts_duration_ms || Math.max(0, (c.end_ms || 0) - origStart);
    const schedEnd = c.tts_duration_ms
      ? _origEndFromPlaybackDurMs(schedStart, rawDur)
      : schedStart + rawDur;
    playheadMs = schedEnd;
    sched[i] = {
      start: schedStart,
      end: schedEnd,
      drift: schedStart - origStart,
      overflow: false,
    };
  }

  // Flag real TTS overflows (bleeding past next active cue's start or hitting drift cap)
  let nextActiveStart = null;
  for (let i = n - 1; i >= 0; i--) {
    const c = list[i];
    if (c.is_merged_duplicate) continue;
    const s = sched[i];
    if (c.tts_audio_url && s.start >= 0) {
      const bleedsNext = nextActiveStart !== null && s.end > nextActiveStart + 20;
      const severeDrift = s.drift >= 250;
      s.overflow = bleedsNext || severeDrift;
    }
    nextActiveStart = c.start_ms || 0;
  }

  state._ttsSched = sched;
  state._ttsSchedCuesRef = list;
  state._ttsSchedLen = n;
  state._ttsSchedFp = _ttsScheduleFingerprint(list);
  return sched;
}

function getCachedTtsSchedule(cues) {
  const list = cues || [];
  const fp = _ttsScheduleFingerprint(list);
  if (
    state._ttsSched &&
    state._ttsSchedCuesRef === list &&
    state._ttsSchedLen === list.length &&
    state._ttsSchedFp === fp
  ) {
    return state._ttsSched;
  }
  return computeTtsSchedule(list);
}

function findActiveScheduledCue(cues, sched, curMs) {
  // Binary search by scheduled start time, then check small neighborhood for drifted/overlapping cues
  let lo = 0;
  let hi = cues.length - 1;
  let pivot = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const s = sched[mid];
    if (!s || s.start < 0) {
      lo = mid + 1;
      continue;
    }
    if (s.start <= curMs) {
      pivot = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  const from = Math.max(0, pivot - 4);
  const to = Math.min(cues.length - 1, pivot + 2);
  for (let i = from; i <= to; i++) {
    const s = sched[i];
    if (s && s.start >= 0 && curMs >= s.start && curMs < s.end) {
      return { cue: cues[i], schedStart: s.start, schedEnd: s.end };
    }
  }
  return null;
}

function syncPlaybackLoop() {
  const video = el("mainVideo");
  if (!state.project) return;
  const curMs = (video.currentTime || 0) * 1000;
  const durMs = state.project.duration_ms || (video.duration ? video.duration * 1000 : 14800);

  // Sync preview playbackRate with selective video slow-down segments (v3.3 pacing_plan)
  const pPlan = state.project.pacing_plan;
  if (pPlan && pPlan.enabled && Array.isArray(pPlan.segments) && pPlan.segments.length) {
    let targetRate = 1.0;
    for (let i = 0; i < pPlan.segments.length; i++) {
      const seg = pPlan.segments[i];
      if (curMs >= (seg.orig_start_ms || 0) && curMs <= (seg.orig_end_ms || 0)) {
        targetRate = Math.max(0.5, Math.min(2.0, Number(seg.video_speed) || 1.0));
        break;
      }
    }
    if (Math.abs((video.playbackRate || 1.0) - targetRate) > 0.01) {
      video.playbackRate = targetRate;
    }
  } else if (Math.abs((video.playbackRate || 1.0) - 1.0) > 0.01) {
    video.playbackRate = 1.0;
  }

  // If video is long (> 15 min) and playhead stepped outside current timeline window while playing, follow playhead
  const curSec = curMs / 1000.0;
  if (durMs > 900000 && !video.paused) {
    const winStart = state.tlWindowStartSec || 0;
    if (curSec < winStart || curSec > winStart + 880) {
      state.tlCustomWindowStartSec = Math.max(0, Math.floor(curSec / 600) * 600);
      renderTimeline();
    }
  }

  const winOffsetSec = state.tlWindowStartSec || 0;
  const renderCurMs = _mapOrigToRenderMs(curMs);
  const pPlanLive = state.project && state.project.pacing_plan;
  const renderDurMs = _pacingSegments()
    ? Math.max(durMs, Number(pPlanLive?.total_render_ms || durMs))
    : durMs;
  const extraSecLive = _pacingSegments() ? Math.max(0, (renderDurMs - durMs) / 1000) : 0;
  const extraLabel = extraSecLive >= 0.1 ? ` (+${extraSecLive.toFixed(1)}s)` : "";
  el("timecodeDisplay").textContent = `${formatTimeMs(renderCurMs)} / ${formatTimeMs(renderDurMs)}${extraLabel}`;
  el("playheadLine").style.left = `${Math.max(0, (renderCurMs / 1000.0 - winOffsetSec) * state.pxPerSec)}px`;

  renderVideoOverlays();

  // Synchronize live TTS audio & Smart Audio Ducking while playing with cached Anchor-Leash Schedule
  const audSettings = state.project.audio_settings || {};
  const tracksState = state.project.tracks_state || {};
  const cues = state.project.cues || [];
  const sched = getCachedTtsSchedule(cues);
  const hit = findActiveScheduledCue(cues, sched, curMs);
  const activeCue = hit ? hit.cue : null;

  const ttsAudio = el("ttsPreviewAudio");
  const hasActiveTts =
    !video.paused &&
    !tracksState.tts_muted &&
    activeCue &&
    activeCue.tts_audio_url;

  const baseOrigVol = tracksState.video_muted
    ? 0
    : Math.min(1.0, audSettings.original_volume ?? 0.25);

  if (hasActiveTts) {
    const liveTtsVol = Math.max(0, Math.min(1.0, (audSettings.tts_volume ?? 1.0) * (activeCue.volume ?? 1.0)));
    const liveRate = Math.max(0.5, Math.min(2.0, activeCue.tts_playback_rate || 1.0));
    ttsAudio.volume = liveTtsVol;
    if (Math.abs(ttsAudio.playbackRate - liveRate) > 0.01) {
      ttsAudio.playbackRate = liveRate;
    }
    const expectedOffsetSec = Math.max(
      0,
      (_playbackElapsedBetweenMs(hit.schedStart, curMs) / 1000.0) * liveRate
    );
    const sameCue = state.activeTtsCueId === activeCue.id;
    const drifted = sameCue && Math.abs((ttsAudio.currentTime || 0) - expectedOffsetSec) > 0.35;
    if (!sameCue || state.ttsNeedsResync || drifted) {
      state.ttsNeedsResync = false;
      if (!sameCue) {
        state.activeTtsCueId = activeCue.id;
        ttsAudio.src = activeCue.tts_audio_url;
      }
      ttsAudio.volume = liveTtsVol;
      ttsAudio.playbackRate = liveRate;
      try {
        ttsAudio.currentTime = expectedOffsetSec;
      } catch (_) {}
      if (ttsAudio.paused) {
        ttsAudio.play().catch(() => {});
      }
    }
    // Apply Smart Audio Ducking to original video (ducking_ratio = % reduction, synced with FFmpeg sidechaincompress)
    const duckReduction =
      audSettings.auto_ducking !== false
        ? Math.max(0, Math.min(0.95, audSettings.ducking_ratio ?? 0.2))
        : 0;
    video.volume = Math.max(0, Math.min(1.0, baseOrigVol * (1.0 - duckReduction)));
  } else {
    if (state.activeTtsCueId && (video.paused || tracksState.tts_muted)) {
      ttsAudio.pause();
      state.activeTtsCueId = null;
    } else if (state.activeTtsCueId && !activeCue && (ttsAudio.ended || ttsAudio.currentTime >= (ttsAudio.duration || 1) - 0.08)) {
      state.activeTtsCueId = null;
    }
    video.volume = Math.max(0, Math.min(1.0, baseOrigVol));
  }
}

// ---------------------------------------------------------------------------
// CAPCUT / PREMIERE MULTI-TRACK TIMELINE (WHEEL SCROLL, TARGET SELECT & DELETE)
// ---------------------------------------------------------------------------
function selectTimelineTarget(track, idx, ctrlKey = false) {
  if (!state.project) return;
  const existingPos = state.selectedTargets.findIndex((t) => t.track === track && t.idx === idx);
  if (ctrlKey) {
    if (existingPos >= 0) {
      state.selectedTargets.splice(existingPos, 1);
    } else {
      state.selectedTargets.push({ track, idx });
    }
  } else {
    state.selectedTargets = [{ track, idx }];
  }

  if (track === "sub" || track === "tts") {
    const cue = (state.project.cues || [])[idx];
    if (cue) {
      state.selectedCueId = cue.id;
      if (window.CineWeaveSubtitle && window.CineWeaveSubtitle.store) {
        window.CineWeaveSubtitle.store.setActiveCueId(cue.id);
      }
      if (!state.cueSearchQuery) {
        state.cuePage = Math.floor(idx / state.cuePageSize) + 1;
      }
      const trackLabel = track === "tts" ? "Giọng đọc" : "Phụ đề";
      const multiCount = state.selectedTargets.length > 1 ? ` (+${state.selectedTargets.length - 1} mục khác)` : "";
      el("selectedCueStatus").textContent =
        `Đang chọn: ${trackLabel} #${cue.index}${multiCount} (${formatTimeMs(cue.start_ms)} → ${formatTimeMs(cue.end_ms)}) · Vol: ${Math.round((cue.volume ?? 1) * 100)}%`;
      syncSelectedCueAudioUI();
    }
  } else if (track === "blur") {
    state.activeBlurIdx = idx;
    const b = (state.project.blur_regions || [])[idx];
    if (b) {
      el("selectedCueStatus").textContent =
        `Đang chọn: Vùng mờ #${idx + 1} (${formatTimeMs(b.start_ms || 0)} → ${formatTimeMs(b.end_ms || state.project.duration_ms)}) · Delete để xóa`;
      syncInspectorFromProject();
    }
  } else if (track === "video") {
    el("selectedCueStatus").textContent = `Đang chọn: Video (${state.project.name})`;
  }

  renderCueList();
  renderTimeline();
  renderVideoOverlays();
}

function selectCue(cueId, seekToCue = false) {
  state.selectedCueId = cueId;
  if (window.CineWeaveSubtitle && window.CineWeaveSubtitle.store) {
    window.CineWeaveSubtitle.store.setActiveCueId(cueId);
  }
  const cues = state.project.cues || [];
  const cueIdx = cues.findIndex((c) => c.id === cueId);
  const cue = cueIdx >= 0 ? cues[cueIdx] : null;
  if (cue) {
    state.selectedTargets = [{ track: "sub", idx: cueIdx }];
    if (!state.cueSearchQuery) {
      state.cuePage = Math.floor(cueIdx / state.cuePageSize) + 1;
    }
    el("selectedCueStatus").textContent = `Đang chọn Câu #${cue.index} (${formatTimeMs(cue.start_ms)} → ${formatTimeMs(cue.end_ms)}) · Nhân vật: ${cue.speaker || "Chưa gán"}`;
    if (seekToCue) {
      const targetSec = cue.start_ms / 1000.0;
      el("mainVideo").currentTime = targetSec;
      const durMs = state.project.duration_ms || 0;
      if (durMs > 900000) {
        const winStart = state.tlWindowStartSec || 0;
        if (targetSec < winStart || targetSec > winStart + 860) {
          state.tlCustomWindowStartSec = Math.max(0, Math.floor(targetSec / 600) * 600);
        }
      }
    }
    syncSelectedCueAudioUI();
  }
  renderCueList();
  renderTimeline();
  if (cue && seekToCue) {
    const scrollArea = el("timelineScrollArea");
    if (scrollArea) {
      const relPx = ((cue.start_ms / 1000.0) - (state.tlWindowStartSec || 0)) * state.pxPerSec;
      scrollArea.scrollLeft = Math.max(0, relPx - scrollArea.clientWidth * 0.35);
    }
    syncPlaybackLoop();
  }
  renderVideoOverlays();
}

function isTargetSelected(track, idx) {
  return state.selectedTargets.some((t) => t.track === track && t.idx === idx);
}

function renderTimeline() {
  if (!state.project) return;
  const cues = state.project.cues || [];
  let maxCueEndMs = 0;
  for (let i = 0; i < cues.length; i++) {
    if ((cues[i].end_ms || 0) > maxCueEndMs) maxCueEndMs = cues[i].end_ms;
  }
  const pacingSegs = _pacingSegments();
  const baseDurMs = Math.max(state.project.duration_ms || 14800, maxCueEndMs);
  const durMs = pacingSegs
    ? Math.max(baseDurMs, Number(state.project.pacing_plan?.total_render_ms || baseDurMs))
    : baseDurMs;
  const totalSec = Math.ceil(durMs / 1000.0) + 2;

  // Sliding 15-minute (900s) window for 60+ hour videos so DOM never exceeds 900s width
  const isLongVideo = totalSec > 900;
  const curOrigSec = el("mainVideo") ? el("mainVideo").currentTime || 0 : 0;
  const curSec = _mapOrigToRenderMs(curOrigSec * 1000) / 1000.0;
  let winStartSec = 0;
  if (isLongVideo) {
    if (state.tlCustomWindowStartSec !== null && state.tlCustomWindowStartSec !== undefined) {
      winStartSec = Math.max(0, Math.min(totalSec - 60, state.tlCustomWindowStartSec));
    } else {
      winStartSec = Math.max(0, Math.floor(curSec / 600) * 600);
    }
  }
  const winEndSec = isLongVideo ? Math.min(totalSec, winStartSec + 900) : totalSec;
  const winSpanSec = Math.max(10, winEndSec - winStartSec);
  state.tlWindowStartSec = winStartSec;

  const totalWidthPx = Math.max(800, Math.round(winSpanSec * state.pxPerSec));
  const canvas = el("timelineCanvas");
  canvas.style.width = `${totalWidthPx}px`;

  // 1. Time Ruler
  const ruler = el("timelineRuler");
  ruler.innerHTML = "";
  const tickStepSec = state.pxPerSec < 45 ? 5 : state.pxPerSec < 70 ? 2 : 1;
  for (let s = winStartSec; s <= winEndSec; s += tickStepSec) {
    const relSec = s - winStartSec;
    const tick = document.createElement("div");
    tick.className = "ruler-tick";
    tick.style.left = `${relSec * state.pxPerSec}px`;
    const hrs = Math.floor(s / 3600);
    const mins = Math.floor((s % 3600) / 60);
    const secs = s % 60;
    tick.textContent =
      hrs > 0
        ? `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
        : `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
    ruler.appendChild(tick);

    if (tickStepSec === 1 && state.pxPerSec >= 60) {
      const subTick = document.createElement("div");
      subTick.className = "ruler-subtick";
      subTick.style.left = `${(relSec + 0.5) * state.pxPerSec}px`;
      ruler.appendChild(subTick);
    }
  }

  // 2. Track Row 1: Video Track (with Visual Split for Pacing Slowdown Segments)
  const rowVideo = el("trackRowVideo");
  rowVideo.innerHTML = "";
  const origVolPct = Math.round(((state.project.audio_settings || {}).original_volume ?? 0.25) * 100);
  const winStartMs = winStartSec * 1000;
  const winEndMs = winEndSec * 1000;
  if (pacingSegs && pacingSegs.some((s) => (Number(s.video_speed) || 1.0) < 0.995)) {
    pacingSegs.forEach((seg, segIdx) => {
      const r0 = Math.max(winStartMs, Number(seg.render_start_ms) || 0);
      const r1 = Math.min(winEndMs, Number(seg.render_end_ms) || 0);
      if (r1 <= r0) return;
      const spd = Number(seg.video_speed) || 1.0;
      const isSlow = spd < 0.995;
      const deltaMs =
        seg.delta_ms !== undefined
          ? Number(seg.delta_ms) || 0
          : Math.max(0, (Number(seg.render_end_ms) - Number(seg.render_start_ms)) - (Number(seg.orig_end_ms) - Number(seg.orig_start_ms)));
      const clip = document.createElement("div");
      clip.className =
        "tl-clip tl-clip-video tl-clip-video-split" +
        (isSlow ? " tl-clip-video-slow" : "") +
        (!isSlow && isTargetSelected("video", 0) ? " selected target-selected" : "");
      clip.style.left = `${((r0 - winStartMs) / 1000.0) * state.pxPerSec}px`;
      clip.style.width = `${Math.max(8, ((r1 - r0) / 1000.0) * state.pxPerSec)}px`;
      if (isSlow) {
        const deltaStr = (deltaMs / 1000.0).toFixed(1);
        const cuesStr = Array.isArray(seg.cue_indices) && seg.cue_indices.length
          ? seg.cue_indices.map((n) => `#${n}`).join(", ")
          : "-";
        clip.textContent = `${spd.toFixed(2)}x · +${deltaStr}s`;
        clip.title = t("tl.slowDetail")
          .replace("{speed}", spd.toFixed(2))
          .replace("{delta}", deltaStr)
          .replace("{cues}", cuesStr);
        clip.dataset.tlAction = "video-slow-select";
        clip.dataset.idx = segIdx;
      } else {
        clip.textContent = segIdx === 0
          ? `[Video] ${state.project.name} · ${t("st.origVolShort")} ${origVolPct}%`
          : `1.0x`;
        clip.dataset.tlAction = "video-select";
        clip.dataset.idx = 0;
      }
      rowVideo.appendChild(clip);
    });
  } else {
    const vClip = document.createElement("div");
    const isVidSel = isTargetSelected("video", 0);
    vClip.className = "tl-clip tl-clip-video" + (isVidSel ? " selected target-selected" : "");
    vClip.style.left = "0px";
    vClip.style.width = `${winSpanSec * state.pxPerSec}px`;
    const winLabel = isLongVideo
      ? ` [${formatTimeMs(winStartSec * 1000)} → ${formatTimeMs(winEndSec * 1000)}]`
      : "";
    vClip.textContent = `[Video] ${state.project.name} (${state.project.width}x${state.project.height}) · ${t("st.origVolShort")} ${origVolPct}%${winLabel}`;
    vClip.dataset.tlAction = "video-select";
    vClip.dataset.idx = 0;
    rowVideo.appendChild(vClip);
  }

  // 3. Track Row 2: Blur Regions Track
  const rowBlur = el("trackRowBlur");
  rowBlur.innerHTML = "";
  (state.project.blur_regions || []).forEach((b, bIdx) => {
    if (b.enabled === false) return;
    const bStartSec = Math.max(winStartSec, _mapOrigToRenderMs(b.start_ms || 0) / 1000.0);
    const bEndSec = Math.min(winEndSec, _mapOrigToRenderMs(b.end_ms || baseDurMs) / 1000.0);
    if (bEndSec <= bStartSec) return;
    const isBlurSel = isTargetSelected("blur", bIdx);
    const clip = document.createElement("div");
    clip.className = "tl-clip tl-clip-blur" + (isBlurSel ? " selected target-selected" : "");
    clip.style.left = `${(bStartSec - winStartSec) * state.pxPerSec}px`;
    clip.style.width = `${Math.max(18, (bEndSec - bStartSec) * state.pxPerSec)}px`;
    clip.innerHTML = `
      <div class="tl-handle tl-handle-left" data-tl-action="blur-trim-l" data-idx="${bIdx}"></div>
      <span>[${t("st.blurTag")}] ${escapeTimelineHtml(b.name || `${t("st.blurRegion")} #${bIdx + 1}`)} (Sigma ${b.sigma || 24})</span>
      <div class="tl-handle tl-handle-right" data-tl-action="blur-trim-r" data-idx="${bIdx}"></div>
    `;
    clip.dataset.tlAction = "blur-move";
    clip.dataset.idx = bIdx;
    rowBlur.appendChild(clip);
  });

  // 4. Track Row 3 (Subtitles .SRT) & Track Row 4 (CapCut TTS Audio) — Viewport Virtualized
  const rowSub = el("trackRowSub");
  const rowTts = el("trackRowTts");
  rowSub.innerHTML = "";
  rowTts.innerHTML = "";

  // Compute visible viewport time window (+ 450px overscan) so 2000+ cue timelines stay 60fps
  const scrollArea = el("timelineScrollArea");
  let visStartMs = winStartMs;
  let visEndMs = winEndMs;
  if (scrollArea && scrollArea.clientWidth > 0 && state.pxPerSec > 0 && cues.length > 120) {
    const overscanPx = 450;
    const leftVisPx = Math.max(0, scrollArea.scrollLeft - overscanPx);
    const rightVisPx = scrollArea.scrollLeft + scrollArea.clientWidth + overscanPx;
    visStartMs = Math.max(winStartMs, winStartMs + (leftVisPx / state.pxPerSec) * 1000.0);
    visEndMs = Math.min(winEndMs, winStartMs + (rightVisPx / state.pxPerSec) * 1000.0);
    state._lastTlVirtualScroll = scrollArea.scrollLeft;
  }

  // Pre-calculate shared Anchor-Leash ripple schedule (100% synced with syncPlaybackLoop)
  const cueSchedList = computeTtsSchedule(cues);
  const subFrag = document.createDocumentFragment();
  const ttsFrag = document.createDocumentFragment();

  cues.forEach((c, cIdx) => {
    const rStartMs = _mapOrigToRenderMs(c.start_ms);
    const rEndMs = _mapOrigToRenderMs(c.end_ms);
    if (rEndMs < visStartMs || rStartMs > visEndMs) return;
    const leftPx = ((rStartMs - winStartMs) / 1000.0) * state.pxPerSec;
    const widthPx = Math.max(20, ((rEndMs - rStartMs) / 1000.0) * state.pxPerSec);
    const isSubSel = isTargetSelected("sub", cIdx) || (state.selectedTargets.length === 0 && c.id === state.selectedCueId);
    const isTtsSel = isTargetSelected("tts", cIdx);

    // Subtitle block
    const sClip = document.createElement("div");
    sClip.className = "tl-clip tl-clip-sub" + (isSubSel ? " selected target-selected" : "");
    sClip.style.left = `${leftPx}px`;
    sClip.style.width = `${widthPx}px`;
    const spPrefix = c.speaker ? `[${c.speaker}] ` : "";
    sClip.innerHTML = `
      <div class="tl-handle tl-handle-left" data-tl-action="cue-trim-l" data-idx="${cIdx}"></div>
      <span>${escapeTimelineHtml(spPrefix + (c.translated_text || c.source_text || "..."))}</span>
      <div class="tl-handle tl-handle-right" data-tl-action="cue-trim-r" data-idx="${cIdx}"></div>
    `;
    sClip.dataset.tlAction = "cue-move";
    sClip.dataset.idx = cIdx;
    sClip.addEventListener("contextmenu", (e) => showTimelineContextMenu(e, "sub", cIdx));
    subFrag.appendChild(sClip);

    // CapCut TTS block with Ripple Scheduling (Zero Overlap Guaranteed)
    const schedInfo = cueSchedList[cIdx];
    const schedStartMs = schedInfo ? schedInfo.start : -1;
    if (schedStartMs >= 0) {
      const tClip = document.createElement("div");
      const ttsDur = c.tts_duration_ms || Math.max(350, rEndMs - rStartMs);
      const isOverflowWarn = Boolean(c.over_speed || (schedInfo && schedInfo.overflow));
      tClip.className =
        "tl-clip tl-clip-tts" +
        (isTtsSel ? " selected target-selected" : "") +
        (isOverflowWarn ? " overflow-warn" : "");
      const ttsRenderStartMs = _mapOrigToRenderMs(schedStartMs);
      const ttsLeftPx = ((ttsRenderStartMs - winStartMs) / 1000.0) * state.pxPerSec;
      tClip.style.left = `${ttsLeftPx}px`;
      tClip.style.width = `${Math.max(20, (ttsDur / 1000.0) * state.pxPerSec)}px`;
      const statusIcon = c.tts_audio_url ? (isOverflowWarn ? `[${t("st.overflowTag")}] ` : "[TTS] ") : `[${t("st.pendingTtsTag")}] `;
      const speedBadge = c.tts_speed && c.tts_speed !== 1.0 ? ` · ${c.tts_speed}x` : "";
      const volBadge = c.volume !== undefined && c.volume !== 1.0 ? ` · ${Math.round(c.volume * 100)}%` : "";
      tClip.innerHTML = `<span>${statusIcon}${escapeTimelineHtml(c.voice_type)}${speedBadge}${volBadge}</span>`;
      tClip.dataset.tlAction = "tts-move";
      tClip.dataset.idx = cIdx;
      tClip.addEventListener("contextmenu", (e) => showTimelineContextMenu(e, "tts", cIdx));
      ttsFrag.appendChild(tClip);
    }
  });
  rowSub.appendChild(subFrag);
  rowTts.appendChild(ttsFrag);
  updatePacingSummaryPill();

  // Attach rAF-throttled viewport scroll virtualization listener once
  if (scrollArea && !scrollArea.dataset.virtualBound) {
    scrollArea.dataset.virtualBound = "1";
    let rafId = 0;
    scrollArea.addEventListener("scroll", () => {
      if (!state.project || (state.project.cues || []).length <= 120) return;
      if (Math.abs(scrollArea.scrollLeft - (state._lastTlVirtualScroll || 0)) < 220) return;
      if (rafId) return;
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        renderTimeline();
      });
    }, { passive: true });
  }

  // Update Track Header Mute/Lock Toggle Visuals & aria-pressed
  const ts = state.project.tracks_state || {};
  const syncToggle = (id, val) => {
    const node = el(id);
    if (!node) return;
    const active = Boolean(val);
    node.classList.toggle("active", active);
    node.setAttribute("aria-pressed", String(active));
  };
  syncToggle("btnMuteVideo", ts.video_muted);
  syncToggle("btnLockVideo", ts.video_locked);
  syncToggle("btnMuteBlur", ts.blur_muted);
  syncToggle("btnLockBlur", ts.blur_locked);
  syncToggle("btnMuteSub", ts.sub_muted);
  syncToggle("btnLockSub", ts.sub_locked);
  syncToggle("btnMuteTts", ts.tts_muted);
  syncToggle("btnLockTts", ts.tts_locked);
}

function setupTimelineInteractions() {
  const ruler = el("timelineRuler");
  const canvas = el("timelineCanvas");
  const scrollArea = el("timelineScrollArea");
  const video = el("mainVideo");

  let dragState = null;
  let dragRafPending = false;
  const scheduleDragRedraw = () => {
    if (dragRafPending) return;
    dragRafPending = true;
    requestAnimationFrame(() => {
      dragRafPending = false;
      renderTimeline();
      renderVideoOverlays();
    });
  };

  // MOUSE WHEEL SCROLL & CTRL+WHEEL ZOOM ON TIMELINE (CAPCUT / PREMIERE STYLE)
  if (scrollArea) {
    scrollArea.addEventListener(
      "wheel",
      (e) => {
        if (!state.project) return;
        e.preventDefault();

        // Ctrl + Wheel or Alt + Wheel -> Zoom Timeline In/Out
        if (e.ctrlKey || e.altKey) {
          const zoomDelta = e.deltaY < 0 ? 12 : -12;
          const nextZoom = Math.max(25, Math.min(260, state.pxPerSec + zoomDelta));
          if (nextZoom !== state.pxPerSec) {
            const centerSec =
              (state.tlWindowStartSec || 0) +
              (scrollArea.scrollLeft + scrollArea.clientWidth * 0.5) / state.pxPerSec;
            state.pxPerSec = nextZoom;
            if (el("tlZoomRange")) el("tlZoomRange").value = nextZoom;
            renderTimeline();
            syncPlaybackLoop();
            const newScrollLeft =
              (centerSec - (state.tlWindowStartSec || 0)) * state.pxPerSec -
              scrollArea.clientWidth * 0.5;
            scrollArea.scrollLeft = Math.max(0, newScrollLeft);
          }
          return;
        }

        // Normal Mouse Wheel -> Smooth Horizontal Scroll along Timeline
        const rawDelta = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
        const stepPx = rawDelta * 1.45;
        const maxScrollLeft = scrollArea.scrollWidth - scrollArea.clientWidth;

        // If video > 15m and user wheels past boundary of current window, shift the 15-minute window
        const durSec = Math.ceil((state.project.duration_ms || 14800) / 1000.0);
        if (durSec > 900) {
          const curWinStart = state.tlWindowStartSec || 0;
          if (scrollArea.scrollLeft + stepPx > maxScrollLeft - 10 && curWinStart + 900 < durSec) {
            state.tlCustomWindowStartSec = Math.min(durSec - 300, curWinStart + 300);
            renderTimeline();
            scrollArea.scrollLeft = Math.max(0, scrollArea.scrollLeft - 300 * state.pxPerSec + stepPx);
            return;
          } else if (scrollArea.scrollLeft + stepPx < 10 && curWinStart > 0) {
            state.tlCustomWindowStartSec = Math.max(0, curWinStart - 300);
            renderTimeline();
            scrollArea.scrollLeft = Math.max(0, scrollArea.scrollLeft + 300 * state.pxPerSec + stepPx);
            return;
          }
        }

        scrollArea.scrollLeft += stepPx;
      },
      { passive: false }
    );
  }

  const syncBgmTime = (sec) => {
    const bgm = el("bgmPreviewAudio");
    if (!bgm || !bgm.src) return;
    try {
      const target = bgm.duration && isFinite(bgm.duration) && bgm.duration > 0 ? sec % bgm.duration : Math.max(0, sec);
      bgm.currentTime = target;
    } catch (_) {}
  };

  const seekFromMouse = (clientX) => {
    const rect = canvas.getBoundingClientRect();
    const x = Math.max(0, clientX - rect.left);
    const renderSec = (state.tlWindowStartSec || 0) + x / state.pxPerSec;
    const origSec = _mapRenderToOrigMs(renderSec * 1000) / 1000.0;
    if (video.readyState < 1) {
      showToast("Video đang nạp thông tin, thử lại sau giây lát.");
      return;
    }
    const clampedSec = Math.min(video.duration || 360000, Math.max(0, origSec));
    state.ttsNeedsResync = true;
    try {
      video.currentTime = clampedSec;
    } catch (_) {}
    syncBgmTime(clampedSec);
    syncPlaybackLoop();
  };

  if (el("btnTlPacingJump")) {
    let jumpCursor = 0;
    el("btnTlPacingJump").addEventListener("click", () => {
      if (!state.project) return;
      const cues = state.project.cues || [];
      const tight = cues
        .map((c, i) => ({ c, i }))
        .filter(({ c }) => Boolean(c.over_speed));
      if (tight.length) {
        const pick = tight[jumpCursor % tight.length];
        jumpCursor += 1;
        selectTimelineTarget("tts", pick.i, false);
        seekToMs(pick.c.start_ms);
        return;
      }
      const segs = (_pacingSegments() || []).filter((s) => (Number(s.video_speed) || 1.0) < 0.995);
      if (segs.length) {
        const seg = segs[jumpCursor % segs.length];
        jumpCursor += 1;
        seekToMs(Number(seg.orig_start_ms) || 0);
        if (el("selectedCueStatus")) {
          const deltaStr = ((Number(seg.delta_ms) || 0) / 1000.0).toFixed(1);
          const cuesStr = Array.isArray(seg.cue_indices) && seg.cue_indices.length
            ? seg.cue_indices.map((n) => `#${n}`).join(", ")
            : "-";
          el("selectedCueStatus").textContent = t("tl.slowDetail")
            .replace("{speed}", (Number(seg.video_speed) || 1.0).toFixed(2))
            .replace("{delta}", deltaStr)
            .replace("{cues}", cuesStr);
        }
      }
    });
  }

  ruler.addEventListener("mousedown", (e) => {
    seekFromMouse(e.clientX);
    dragState = { type: "scrub" };
  });

  canvas.addEventListener("mousedown", (e) => {
    if (!state.project) return;
    const target = e.target.closest("[data-tl-action]");
    if (!target) {
      // Clicked empty space on timeline -> seek playhead there
      seekFromMouse(e.clientX);
      return;
    }

    const action = target.dataset.tlAction;
    const idx = parseInt(target.dataset.idx, 10);
    const ts = state.project.tracks_state || {};

    if (action === "video-slow-select") {
      const segs = _pacingSegments();
      const seg = segs && segs[idx];
      if (seg) {
        seekToMs(Number(seg.orig_start_ms) || 0);
        if (el("selectedCueStatus")) {
          const deltaStr = ((Number(seg.delta_ms) || 0) / 1000.0).toFixed(1);
          const cuesStr = Array.isArray(seg.cue_indices) && seg.cue_indices.length
            ? seg.cue_indices.map((n) => `#${n}`).join(", ")
            : "-";
          el("selectedCueStatus").textContent = t("tl.slowDetail")
            .replace("{speed}", (Number(seg.video_speed) || 1.0).toFixed(2))
            .replace("{delta}", deltaStr)
            .replace("{cues}", cuesStr);
        }
      }
      return;
    }

    if (action === "video-select") {
      selectTimelineTarget("video", 0, e.ctrlKey || e.metaKey);
      return;
    }

    if (action.startsWith("cue-")) {
      const cue = state.project.cues[idx];
      if (!cue) return;
      selectTimelineTarget("sub", idx, e.ctrlKey || e.metaKey);
      if (ts.sub_locked) return;
      dragState = {
        type: action,
        idx,
        cueId: cue.id,
        track: "sub",
        startX: e.clientX,
        origStart: cue.start_ms,
        origEnd: cue.end_ms,
        hasMoved: false,
      };
    } else if (action === "tts-move") {
      const cue = state.project.cues[idx];
      if (!cue) return;
      selectTimelineTarget("tts", idx, e.ctrlKey || e.metaKey);
      if (ts.tts_locked || ts.sub_locked) return;
      dragState = {
        type: "cue-move",
        idx,
        cueId: cue.id,
        track: "tts",
        startX: e.clientX,
        origStart: cue.start_ms,
        origEnd: cue.end_ms,
        hasMoved: false,
      };
    } else if (action.startsWith("blur-")) {
      const b = state.project.blur_regions[idx];
      if (!b) return;
      selectTimelineTarget("blur", idx, e.ctrlKey || e.metaKey);
      if (ts.blur_locked) return;
      dragState = {
        type: action,
        idx,
        track: "blur",
        startX: e.clientX,
        origStart: b.start_ms || 0,
        origEnd: b.end_ms || state.project.duration_ms || 14800,
        hasMoved: false,
      };
    }
  });

  window.addEventListener("mousemove", (e) => {
    if (!dragState || !state.project) return;
    if (dragState.type === "scrub") {
      seekFromMouse(e.clientX);
      return;
    }

    if (!dragState.hasMoved) {
      if (Math.abs(e.clientX - dragState.startX) < 3) return;
      dragState.hasMoved = true;
      pushUndoSnapshot();
    }

    const deltaMs = Math.round(((e.clientX - dragState.startX) / state.pxPerSec) * 1000);
    const snapMs = (val) => {
      if (!state.snapEnabled) return val;
      const playheadMs = Math.round((video.currentTime || 0) * 1000);
      if (Math.abs(val - playheadMs) < 110) return playheadMs;
      return Math.round(val / 50) * 50;
    };

    if (dragState.type.startsWith("cue-")) {
      const cue = state.project.cues[dragState.idx];
      if (!cue) return;
      const dur = dragState.origEnd - dragState.origStart;
      if (dragState.type === "cue-move") {
        const ns = Math.max(0, snapMs(dragState.origStart + deltaMs));
        cue.start_ms = ns;
        cue.end_ms = ns + dur;
      } else if (dragState.type === "cue-trim-l") {
        cue.start_ms = Math.max(0, Math.min(cue.end_ms - 300, snapMs(dragState.origStart + deltaMs)));
      } else if (dragState.type === "cue-trim-r") {
        cue.end_ms = Math.max(cue.start_ms + 300, snapMs(dragState.origEnd + deltaMs));
      }
      scheduleDragRedraw();
    } else if (dragState.type.startsWith("blur-")) {
      const b = state.project.blur_regions[dragState.idx];
      if (!b) return;
      const dur = dragState.origEnd - dragState.origStart;
      if (dragState.type === "blur-move") {
        const ns = Math.max(0, snapMs(dragState.origStart + deltaMs));
        b.start_ms = ns;
        b.end_ms = ns + dur;
      } else if (dragState.type === "blur-trim-l") {
        const endBound = Number.isFinite(b.end_ms) && b.end_ms > 0 ? b.end_ms : dragState.origEnd;
        b.start_ms = Math.max(0, Math.min(endBound - 300, snapMs(dragState.origStart + deltaMs)));
      } else if (dragState.type === "blur-trim-r") {
        b.end_ms = Math.max(b.start_ms + 300, snapMs(dragState.origEnd + deltaMs));
      }
      scheduleDragRedraw();
    }
  });

  window.addEventListener("mouseup", () => {
    if (dragState) {
      if (dragState.type !== "scrub" && dragState.hasMoved) {
        if (dragState.type.startsWith("cue-") && state.project && state.project.cues) {
          state.project.cues.sort((a, b) => (a.start_ms || 0) - (b.start_ms || 0));
          state.project.cues.forEach((c, i) => (c.index = i + 1));
          if (dragState.cueId) {
            const newIdx = state.project.cues.findIndex((c) => c.id === dragState.cueId);
            if (newIdx >= 0) {
              state.selectedTargets = [{ track: dragState.track || "sub", idx: newIdx }];
            }
          }
        }
        renderTimeline();
        renderCueList();
        scheduleSaveProject();
      }
      dragState = null;
    }
  });

  // Timeline Toolbar Buttons
  el("tlZoomRange").addEventListener("input", () => {
    state.pxPerSec = parseInt(el("tlZoomRange").value, 10);
    renderTimeline();
    syncPlaybackLoop();
  });

  el("chkTlSnap").addEventListener("change", () => {
    state.snapEnabled = el("chkTlSnap").checked;
  });

  el("btnTlAddCue").addEventListener("click", () => {
    if (!state.project) return;
    pushUndoSnapshot();
    const curMs = Math.round((video.currentTime || 0) * 1000);
    const newIndex = (state.project.cues || []).length + 1;
    const newCue = {
      id: "cue-" + Date.now(),
      index: newIndex,
      start_ms: curMs,
      end_ms: curMs + 2500,
      source_text: "",
      translated_text: "Câu phụ đề mới",
      speaker: "",
      voice_type: state.project.default_voice || "BV074_streaming",
      tts_file: null,
      tts_audio_url: null,
      tts_duration_ms: 0,
      tts_speed: 1.0,
      volume: 1.0,
    };
    state.project.cues.push(newCue);
    state.project.cues.sort((a, b) => a.start_ms - b.start_ms);
    state.project.cues.forEach((c, i) => (c.index = i + 1));
    selectCue(newCue.id, false);
    scheduleSaveProject();
  });

  if (el("btnTlAddBlur")) {
    el("btnTlAddBlur").addEventListener("click", () => {
      if (!state.project) return;
      pushUndoSnapshot();
      const curMs = Math.round((video.currentTime || 0) * 1000);
      const durMs = state.project.duration_ms || 14800;
      state.project.blur_regions = state.project.blur_regions || [];
      const newBlur = {
        id: "blur-" + Date.now(),
        name: `Vùng mờ #${state.project.blur_regions.length + 1}`,
        enabled: true,
        start_ms: curMs,
        end_ms: Math.min(durMs, curMs + 6000),
        x_pct: 7,
        y_pct: 80.5,
        w_pct: 86,
        h_pct: 7.5,
        sigma: 24,
        mode: "gaussian",
      };
      state.project.blur_regions.push(newBlur);
      selectTimelineTarget("blur", state.project.blur_regions.length - 1, false);
      scheduleSaveProject();
      showToast("Đã thêm vùng làm mờ (Blur) mới trên Timeline!");
    });
  }

  el("btnTlSplitCue").addEventListener("click", splitSelectedCueAtPlayhead);
  el("btnTlMergeCue").addEventListener("click", mergeSelectedCueWithNext);
  el("btnTlDeleteCue").addEventListener("click", deleteSelectedTarget);

  if (el("btnClearTrackBlur")) {
    el("btnClearTrackBlur").addEventListener("click", () => clearEntireTrack("blur"));
  }
  if (el("btnClearTrackSub")) {
    el("btnClearTrackSub").addEventListener("click", () => clearEntireTrack("sub"));
  }
  if (el("btnClearTrackTts")) {
    el("btnClearTrackTts").addEventListener("click", () => clearEntireTrack("tts"));
  }

  const handleFixOverlaps = async () => {
    if (!state.project) return;
    const btn = el("btnFixOverlaps");
    if (btn) btn.disabled = true;
    try {
      startProgressPolling(state.project.id, "Đang khử chồng lấn giọng đọc...");
      const res = await fetch(`/api/projects/${state.project.id}/fix-overlaps`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Lỗi khử đè giọng");
      stopProgressPolling(false);
      state.project = data.project;
      renderAllViews();
      if (data.fixed_count > 0) {
        showToast(`Đã khử chồng lấn ${data.fixed_count} câu.`);
      } else {
        showToast("Không có câu nào bị chồng lấn.");
      }
    } catch (err) {
      stopProgressPolling(true);
      showToast(err.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  };
  if (el("btnFixOverlaps")) el("btnFixOverlaps").addEventListener("click", handleFixOverlaps);

  const handleMergeSpeakerCues = async () => {
    if (!state.project) return;
    const btn = el("btnMergeSpeakerCues");
    if (btn) { btn.disabled = true; btn.textContent = "Đang gộp..."; }
    try {
      startProgressPolling(state.project.id, "Đang gộp câu cùng nhân vật...");
      const res = await fetch(`/api/projects/${state.project.id}/merge-speaker-cues`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Lỗi gộp câu cùng nhân vật");
      stopProgressPolling(false);
      state.project = data.project;
      renderAllViews();
      if (data.merged_count > 0) {
        showToast(`Đã gộp ${data.merged_count} cặp câu. Chạy lại Lồng tiếng để cập nhật âm thanh.`);
      } else {
        showToast("Không có cặp câu nào cần gộp.");
      }
    } catch (err) {
      stopProgressPolling(true);
      showToast(err.message, true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Gộp cùng nhân vật"; }
    }
  };
  if (el("btnMergeSpeakerCues")) el("btnMergeSpeakerCues").addEventListener("click", handleMergeSpeakerCues);

  // Track Lock / Mute Buttons
  const toggleTrackProp = (key) => {
    if (!state.project) return;
    pushUndoSnapshot();
    state.project.tracks_state = state.project.tracks_state || {};
    state.project.tracks_state[key] = !state.project.tracks_state[key];
    renderTimeline();
    renderVideoOverlays();
    syncPlaybackLoop();
    scheduleSaveProject();
  };
  if (el("btnMuteVideo")) el("btnMuteVideo").addEventListener("click", () => toggleTrackProp("video_muted"));
  el("btnLockVideo").addEventListener("click", () => toggleTrackProp("video_locked"));
  el("btnMuteBlur").addEventListener("click", () => toggleTrackProp("blur_muted"));
  el("btnLockBlur").addEventListener("click", () => toggleTrackProp("blur_locked"));
  el("btnMuteSub").addEventListener("click", () => toggleTrackProp("sub_muted"));
  el("btnLockSub").addEventListener("click", () => toggleTrackProp("sub_locked"));
  el("btnMuteTts").addEventListener("click", () => toggleTrackProp("tts_muted"));
  el("btnLockTts").addEventListener("click", () => toggleTrackProp("tts_locked"));
}

function clearEntireTrack(trackName) {
  if (!state.project) return;
  pushUndoSnapshot();
  if (trackName === "tts") {
    let cleared = 0;
    (state.project.cues || []).forEach((c) => {
      if (c.tts_audio_url || c.tts_file) cleared++;
      c.tts_file = null;
      c.tts_audio_url = null;
      c.tts_duration_ms = 0;
    });
    state.selectedTargets = [];
    renderAllViews();
    scheduleSaveProject();
    showToast(`Đã xóa giọng đọc (${cleared} file). Ctrl+Z để hoàn tác.`);
  } else if (trackName === "sub") {
    const count = (state.project.cues || []).length;
    state.project.cues = [];
    state.selectedCueId = null;
    state.selectedTargets = [];
    renderAllViews();
    scheduleSaveProject();
    showToast(`Đã xóa ${count} phụ đề. Ctrl+Z để hoàn tác.`);
  } else if (trackName === "blur") {
    const count = (state.project.blur_regions || []).length;
    state.project.blur_regions = [];
    state.activeBlurIdx = 0;
    state.selectedTargets = [];
    renderAllViews();
    scheduleSaveProject();
    showToast(`Đã xóa ${count} vùng mờ. Ctrl+Z để hoàn tác.`);
  }
}

function findCueIndexAtPlayheadOrSelected(cues, curMs, marginMs = 0) {
  // Always prioritize the cue directly under Playhead; fall back to selectedCueId only if Playhead is in empty space
  const underPlayhead = cues.findIndex(
    (c) => curMs > c.start_ms + marginMs && curMs < c.end_ms - marginMs
  );
  if (underPlayhead !== -1) return underPlayhead;
  if (state.selectedCueId) {
    return cues.findIndex((c) => c.id === state.selectedCueId);
  }
  return -1;
}

function splitSelectedCueAtPlayhead() {
  if (!state.project) return;
  const curMs = Math.round((el("mainVideo").currentTime || 0) * 1000);

  // If a blur region is selected, split the blur region at playhead!
  const blurTarget = state.selectedTargets.find((t) => t.track === "blur");
  if (blurTarget && state.project.blur_regions && state.project.blur_regions[blurTarget.idx]) {
    const b = state.project.blur_regions[blurTarget.idx];
    const bEnd = b.end_ms || state.project.duration_ms || 14800;
    const splitPt = curMs > (b.start_ms || 0) + 300 && curMs < bEnd - 300 ? curMs : Math.round(((b.start_ms || 0) + bEnd) / 2);
    pushUndoSnapshot();
    const secondBlur = {
      ...JSON.parse(JSON.stringify(b)),
      id: "blur-" + Date.now(),
      name: `${b.name || "Vùng mờ"} (2)`,
      start_ms: splitPt + 20,
      end_ms: bEnd,
    };
    b.end_ms = splitPt - 20;
    state.project.blur_regions.splice(blurTarget.idx + 1, 0, secondBlur);
    renderAllViews();
    scheduleSaveProject();
    showToast(`Đã tách vùng mờ tại ${formatTimeMs(splitPt)}`);
    return;
  }

  const cues = state.project.cues || [];
  const idx = findCueIndexAtPlayheadOrSelected(cues, curMs, 250);
  if (idx === -1) {
    showToast("Hãy đặt vạch phát đỏ nằm bên trong câu phụ đề cần tách!", true);
    return;
  }
  const c = cues[idx];
  const splitPoint = curMs > c.start_ms + 250 && curMs < c.end_ms - 250 ? curMs : Math.round((c.start_ms + c.end_ms) / 2);
  pushUndoSnapshot();

  const secondHalf = {
    ...JSON.parse(JSON.stringify(c)),
    id: "cue-" + Date.now(),
    start_ms: splitPoint + 20,
    end_ms: c.end_ms,
    tts_file: null,
    tts_audio_url: null,
    tts_duration_ms: 0,
    tts_speed: 1.0,
  };
  c.end_ms = splitPoint - 20;
  cues.splice(idx + 1, 0, secondHalf);
  cues.forEach((item, i) => (item.index = i + 1));
  renderAllViews();
  scheduleSaveProject();
  showToast(`Đã tách đôi câu phụ đề tại ${formatTimeMs(splitPoint)}`);
}

function mergeSelectedCueWithNext() {
  if (!state.project || !state.selectedCueId) return;
  const cues = state.project.cues || [];
  const idx = cues.findIndex((c) => c.id === state.selectedCueId);
  if (idx === -1 || idx + 1 >= cues.length) {
    showToast("Không có câu kế tiếp để gộp!", true);
    return;
  }
  pushUndoSnapshot();
  const cur = cues[idx];
  const nxt = cues[idx + 1];
  cur.end_ms = nxt.end_ms;
  cur.source_text = `${cur.source_text || ""} ${nxt.source_text || ""}`.trim();
  cur.translated_text = `${cur.translated_text || ""} ${nxt.translated_text || ""}`.trim();
  cur.tts_file = null;
  cur.tts_audio_url = null;
  cur.tts_duration_ms = 0;
  cur.tts_speed = 1.0;
  cues.splice(idx + 1, 1);
  cues.forEach((item, i) => (item.index = i + 1));
  renderAllViews();
  scheduleSaveProject();
  showToast("Đã gộp với câu phụ đề kế tiếp!");
}

// ---------------------------------------------------------------------------
// NLE DELETION & TIMELINE EDITING SUITE (LIFT, RIPPLE, TRIM, GAP, CONTEXT MENU)
// ---------------------------------------------------------------------------

function liftDeleteSelectedTarget() {
  deleteSelectedTarget();
}

function deleteSelectedTarget() {
  if (!state.project) return;
  const targets = state.selectedTargets || [];

  if (targets.length > 0) {
    pushUndoSnapshot();
    let deletedSub = 0;
    let deletedTts = 0;
    let deletedBlur = 0;

    const subIndicesToDelete = new Set(targets.filter((t) => t.track === "sub").map((t) => t.idx));
    targets
      .filter((t) => t.track === "tts" && !subIndicesToDelete.has(t.idx))
      .forEach((t) => {
        const cue = state.project.cues[t.idx];
        if (cue) {
          cue.tts_file = null;
          cue.tts_audio_url = null;
          cue.tts_duration_ms = 0;
          deletedTts++;
        }
      });

    const blurIndices = targets
      .filter((t) => t.track === "blur")
      .map((t) => t.idx)
      .sort((a, b) => b - a);
    blurIndices.forEach((bIdx) => {
      if (state.project.blur_regions && state.project.blur_regions[bIdx]) {
        state.project.blur_regions.splice(bIdx, 1);
        deletedBlur++;
      }
    });

    const subIndicesDesc = Array.from(subIndicesToDelete).sort((a, b) => b - a);
    subIndicesDesc.forEach((cIdx) => {
      if (state.project.cues && state.project.cues[cIdx]) {
        state.project.cues.splice(cIdx, 1);
        deletedSub++;
      }
    });

    if (deletedSub > 0) {
      state.project.cues.forEach((item, i) => (item.index = i + 1));
      const nextCue = state.project.cues[Math.min(subIndicesDesc[subIndicesDesc.length - 1], state.project.cues.length - 1)];
      state.selectedCueId = nextCue ? nextCue.id : null;
      window.CineWeaveSubtitle?.store?.setActiveCueId(state.selectedCueId);
    }

    state.selectedTargets = [];
    renderAllViews();
    scheduleSaveProject();

    const parts = [];
    if (deletedSub) parts.push(`${deletedSub} câu phụ đề`);
    if (deletedTts) parts.push(`${deletedTts} giọng đọc TTS`);
    if (deletedBlur) parts.push(`${deletedBlur} vùng che Blur`);
    if (parts.length) {
      showToast(`Đã xóa giữ chỗ: ${parts.join(", ")}.`);
    }
    return;
  }

  if (!state.selectedCueId) return;
  const cues = state.project.cues || [];
  const idx = cues.findIndex((c) => c.id === state.selectedCueId);
  if (idx === -1) return;
  pushUndoSnapshot();
  cues.splice(idx, 1);
  cues.forEach((item, i) => (item.index = i + 1));
  state.selectedCueId = cues[idx] ? cues[idx].id : cues[idx - 1] ? cues[idx - 1].id : null;
  window.CineWeaveSubtitle?.store?.setActiveCueId(state.selectedCueId);
  renderAllViews();
  scheduleSaveProject();
  showToast("Đã xóa phụ đề (giữ chỗ).");
}

function rippleDeleteSelectedTarget() {
  if (!state.project) return;
  const cues = state.project.cues || [];
  const idx = cues.findIndex((c) => c.id === state.selectedCueId);
  if (idx === -1) {
    showToast("Chọn một câu phụ đề để xóa dồn.", true);
    return;
  }
  const cue = cues[idx];
  const deltaT = Math.max(100, (cue.end_ms || 0) - (cue.start_ms || 0));
  const deleteEnd = cue.end_ms;

  pushUndoSnapshot();
  cues.splice(idx, 1);

  // Magnetic ripple: shift all subsequent cues forward
  cues.forEach((c) => {
    if (c.start_ms >= deleteEnd) {
      c.start_ms = Math.max(0, c.start_ms - deltaT);
      c.end_ms = Math.max(c.start_ms + 100, c.end_ms - deltaT);
    }
  });
  cues.sort((a, b) => (a.start_ms || 0) - (b.start_ms || 0));
  cues.forEach((item, i) => (item.index = i + 1));

  if (state.project.blur_regions) {
    state.project.blur_regions.forEach((b) => {
      if ((b.start_ms || 0) >= deleteEnd) {
        b.start_ms = Math.max(0, b.start_ms - deltaT);
        b.end_ms = Math.max(b.start_ms + 100, b.end_ms - deltaT);
      }
    });
  }

  state.selectedCueId = cues[idx] ? cues[idx].id : cues[idx - 1] ? cues[idx - 1].id : null;
  window.CineWeaveSubtitle?.store?.setActiveCueId(state.selectedCueId);
  state.selectedTargets = [];
  renderAllViews();
  scheduleSaveProject();
  showToast(`Đã xóa và dồn timeline (-${deltaT}ms).`);
}

function rippleTrimHeadAtPlayhead() {
  if (!state.project) return;
  const curMs = Math.round((el("mainVideo").currentTime || 0) * 1000);
  const cues = state.project.cues || [];
  const idx = findCueIndexAtPlayheadOrSelected(cues, curMs, 0);
  if (idx === -1) {
    showToast("Chọn câu phụ đề hoặc đặt vạch phát vào câu cần cắt đầu (Q).", true);
    return;
  }
  const c = cues[idx];
  if (curMs <= c.start_ms + 80 || curMs >= c.end_ms - 80) return;
  pushUndoSnapshot();
  const trimmedMs = curMs - c.start_ms;
  c.start_ms = curMs;

  // Ripple shift this cue and all subsequent cues
  cues.slice(idx).forEach((item) => {
    item.start_ms = Math.max(0, item.start_ms - trimmedMs);
    item.end_ms = Math.max(item.start_ms + 100, item.end_ms - trimmedMs);
  });
  renderAllViews();
  scheduleSaveProject();
  showToast(`Đã cắt đầu và dồn (-${trimmedMs}ms).`);
}

function rippleTrimTailAtPlayhead() {
  if (!state.project) return;
  const curMs = Math.round((el("mainVideo").currentTime || 0) * 1000);
  const cues = state.project.cues || [];
  const idx = findCueIndexAtPlayheadOrSelected(cues, curMs, 0);
  if (idx === -1) {
    showToast("Chọn câu phụ đề hoặc đặt vạch phát vào câu cần cắt đuôi (W).", true);
    return;
  }
  const c = cues[idx];
  if (curMs <= c.start_ms + 80 || curMs >= c.end_ms - 80) return;
  pushUndoSnapshot();
  const trimmedMs = c.end_ms - curMs;
  c.end_ms = curMs;

  // Ripple shift all subsequent cues
  cues.slice(idx + 1).forEach((item) => {
    item.start_ms = Math.max(0, item.start_ms - trimmedMs);
    item.end_ms = Math.max(item.start_ms + 100, item.end_ms - trimmedMs);
  });
  renderAllViews();
  scheduleSaveProject();
  showToast(`Đã cắt đuôi và dồn (-${trimmedMs}ms).`);
}

function deleteGapAtPlayhead() {
  if (!state.project) return;
  const curMs = Math.round((el("mainVideo").currentTime || 0) * 1000);
  const cues = state.project.cues || [];
  for (let i = 0; i < cues.length - 1; i++) {
    const cur = cues[i];
    const nxt = cues[i + 1];
    if (nxt.start_ms > cur.end_ms && curMs >= cur.end_ms && curMs <= nxt.start_ms) {
      const gapMs = nxt.start_ms - cur.end_ms;
      pushUndoSnapshot();
      cues.slice(i + 1).forEach((item) => {
        item.start_ms = Math.max(cur.end_ms, item.start_ms - gapMs);
        item.end_ms = Math.max(item.start_ms + 100, item.end_ms - gapMs);
      });
      renderAllViews();
      scheduleSaveProject();
      showToast(`Đã xóa khoảng trống (-${gapMs}ms).`);
      return;
    }
  }
  showToast("Không có khoảng trống tại vị trí vạch phát.", true);
}

function showTimelineContextMenu(e, targetType, targetIdx) {
  if (e) e.preventDefault();
  if (targetIdx !== null && targetIdx !== undefined && state.project && state.project.cues[targetIdx]) {
    state.selectedCueId = state.project.cues[targetIdx].id;
    if (typeof selectTimelineTarget === "function") {
      selectTimelineTarget(targetType || "sub", targetIdx);
    }
  }
  let menu = el("tlContextMenu");
  if (!menu) {
    menu = document.createElement("div");
    menu.id = "tlContextMenu";
    menu.className = "tl-context-menu";
    document.body.appendChild(menu);
  }
  menu.innerHTML = `
    <div class="tl-menu-item" onclick="splitSelectedCueAtPlayhead()"><span>Cắt tại vạch phát</span><span style="opacity:0.6">S</span></div>
    <div class="tl-menu-item" onclick="liftDeleteSelectedTarget()"><span>Xóa giữ chỗ</span><span style="opacity:0.6">Del</span></div>
    <div class="tl-menu-item" onclick="rippleDeleteSelectedTarget()"><span>Xóa dồn</span><span style="opacity:0.6">Shift+Del</span></div>
    <div class="tl-menu-separator"></div>
    <div class="tl-menu-item" onclick="rippleTrimHeadAtPlayhead()"><span>Cắt đầu &amp; dồn</span><span style="opacity:0.6">Q</span></div>
    <div class="tl-menu-item" onclick="rippleTrimTailAtPlayhead()"><span>Cắt đuôi &amp; dồn</span><span style="opacity:0.6">W</span></div>
    <div class="tl-menu-item" onclick="deleteGapAtPlayhead()"><span>Xóa khoảng trống</span><span style="opacity:0.6">Auto</span></div>
  `;
  menu.style.display = "block";
  const clickX = e ? e.clientX : window.innerWidth / 2;
  const clickY = e ? e.clientY : window.innerHeight / 2;
  menu.style.left = `${Math.min(window.innerWidth - 240, Math.max(10, clickX))}px`;
  menu.style.top = `${Math.min(window.innerHeight - 260, Math.max(10, clickY))}px`;
}
window.addEventListener("click", () => {
  const menu = el("tlContextMenu");
  if (menu) menu.style.display = "none";
});


// ---------------------------------------------------------------------------
// TOPBAR, WORKSPACES, PROGRESS CANCEL & AI PIPELINE ACTIONS
// ---------------------------------------------------------------------------

function setupTopbarActions() {
  const video = el("mainVideo");
  const syncBgmToVideo = () => {
    const bgm = el("bgmPreviewAudio");
    if (!bgm || !bgm.src) return;
    try {
      const sec = video.currentTime || 0;
      bgm.currentTime = bgm.duration && isFinite(bgm.duration) && bgm.duration > 0 ? sec % bgm.duration : Math.max(0, sec);
    } catch (_) {}
  };
  video.addEventListener("timeupdate", syncPlaybackLoop);
  video.addEventListener("seeked", () => {
    state.ttsNeedsResync = true;
    syncBgmToVideo();
    syncPlaybackLoop();
  });
  video.addEventListener("waiting", () => {
    el("ttsPreviewAudio").pause();
    el("bgmPreviewAudio").pause();
  });
  video.addEventListener("loadedmetadata", () => {
    syncPlaybackLoop();
    renderVideoOverlays();
  });
  video.addEventListener("play", () => {
    el("btnPlayPause").textContent = window.t ? window.t("st.pause") : "Pause";
    if (el("bgmPreviewAudio").src) {
      syncBgmToVideo();
      el("bgmPreviewAudio").volume = Math.min(1, state.project?.audio_settings?.bgm_volume ?? 0.2);
      el("bgmPreviewAudio").play().catch(() => {});
    }
  });
  video.addEventListener("pause", () => {
    el("btnPlayPause").textContent = window.t ? window.t("st.play") : "Play";
    el("ttsPreviewAudio").pause();
    el("bgmPreviewAudio").pause();
    state.activeTtsCueId = null;
  });

  el("btnPlayPause").addEventListener("click", () => {
    if (video.paused) {
      const p = video.play();
      if (p && typeof p.catch === "function") {
        p.catch((err) => {
          console.warn("Video play failed:", err);
          if (video.seeking || video.readyState < 2) {
            showToast("Video đang nạp khung hình, bấm Phát lại sau giây lát.");
          } else {
            showToast(`Không thể phát video: ${err.message || err}`, true);
          }
        });
      }
    } else {
      video.pause();
    }
  });

  el("btnStopReset").addEventListener("click", () => {
    video.pause();
    try { video.currentTime = 0; } catch (_) {}
    const bgm = el("bgmPreviewAudio");
    if (bgm) {
      bgm.pause();
      try { bgm.currentTime = 0; } catch (_) {}
    }
    const tts = el("ttsPreviewAudio");
    if (tts) {
      tts.pause();
      try { tts.currentTime = 0; } catch (_) {}
    }
    state.activeTtsCueId = null;
    state.ttsNeedsResync = true;
    state.tlCustomWindowStartSec = 0;
    state.tlWindowStartSec = 0;
    renderTimeline();
    syncPlaybackLoop();
  });

  el("projectSelect").addEventListener("change", (e) => loadProject(e.target.value));

  // Adobe Premiere-style Workspace Switcher & Panel Toggles
  document.querySelectorAll("[data-ws]").forEach((btn) => {
    btn.addEventListener("click", () => setWorkspace(btn.dataset.ws));
  });
  if (el("btnToggleLeftPane")) {
    el("btnToggleLeftPane").addEventListener("click", () => {
      document.body.classList.toggle("ws-hide-left");
      syncWorkspaceToggleButtons();
      setTimeout(() => {
        renderVideoOverlays();
        renderTimeline();
      }, 60);
    });
  }
  if (el("btnToggleRightPane")) {
    el("btnToggleRightPane").addEventListener("click", () => {
      document.body.classList.toggle("ws-hide-right");
      syncWorkspaceToggleButtons();
      setTimeout(() => {
        renderVideoOverlays();
        renderTimeline();
      }, 60);
    });
  }
  // Start in clean "translate" workspace by default (minimalist, hides right inspector until needed)
  setWorkspace("translate");

  // Cancel Active Background Job Button
  if (el("btnCancelActiveJob")) {
    el("btnCancelActiveJob").addEventListener("click", async () => {
      const targetJobId = state.activeJobProjectId || (state.project && state.project.id);
      if (!targetJobId) return;
      try {
        const result = await fetch(`/api/projects/${targetJobId}/cancel-job`, { method: 'POST' });
        if (!result.ok) throw Error('Không gửi được yêu cầu hủy.');
        showToast('Đang dừng tác vụ...');
      } catch (error) { showToast(error.message, true); }
    });
  }

  // Upload new Chinese Movie Video
  el("uploadVideoInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    showToast(`Đang tải "${file.name}" lên...`);
    const fd = new FormData();
    fd.append("file", file);
    fd.append("name", file.name.replace(/\.[^.]+$/, ""));
    fd.append("genre", "auto");
    const wrap = el("taskProgressWrap");
    if (wrap) {
      wrap.classList.add("active");
      if (el("taskProgressTitleText")) el("taskProgressTitleText").textContent = `Đang nạp "${file.name}"...`;
      if (el("taskProgressPctText")) el("taskProgressPctText").textContent = "1%";
      if (el("taskProgressFill")) el("taskProgressFill").style.width = "1%";
      if (el("taskProgressStepText")) el("taskProgressStepText").textContent = "Đang tải tệp lên workspace...";
      if (el("taskProgressEtaText")) el("taskProgressEtaText").textContent = "";
    }
    try {
      const proj = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", "/api/projects/upload-video");
        xhr.upload.onprogress = (ev) => {
          if (!ev.lengthComputable || !wrap) return;
          const pct = Math.min(85, Math.max(1, Math.round((ev.loaded / ev.total) * 85)));
          const loadedMb = (ev.loaded / (1024 * 1024)).toFixed(1);
          const totalMb = (ev.total / (1024 * 1024)).toFixed(1);
          if (el("taskProgressPctText")) el("taskProgressPctText").textContent = `${pct}%`;
          if (el("taskProgressFill")) el("taskProgressFill").style.width = `${pct}%`;
          if (el("taskProgressStepText")) el("taskProgressStepText").textContent = `Đã tải ${loadedMb}/${totalMb} MB...`;
        };
        xhr.upload.onload = () => {
          if (!wrap) return;
          if (el("taskProgressPctText")) el("taskProgressPctText").textContent = "90%";
          if (el("taskProgressFill")) el("taskProgressFill").style.width = "90%";
          if (el("taskProgressStepText")) el("taskProgressStepText").textContent = "Đang tìm vùng phụ đề gốc...";
        };
        xhr.onload = () => {
          try {
            const data = JSON.parse(xhr.responseText || "{}");
            if (xhr.status >= 200 && xhr.status < 300) resolve(data);
            else reject(new Error(data.detail || "Lỗi tải video"));
          } catch {
            reject(new Error("Lỗi đọc phản hồi khi tải video"));
          }
        };
        xhr.onerror = () => reject(new Error("Mất kết nối khi tải video"));
        xhr.send(fd);
      });
      stopProgressPolling(false);
      const listRes = await fetch("/api/projects").then((r) => r.json());
      state.projects = listRes.projects || [];
      renderProjectSelector();
      await loadProject(proj.id);
      showToast("Đã tạo dự án phim mới! Bấm '1. Tách .SRT' để lấy phụ đề.");
    } catch (err) {
      stopProgressPolling(true);
      showToast(err.message, true);
    }
  });

  // Import existing .SRT file
  el("importSrtInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file || !state.project) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("target_field", "source_text");
    try {
      const res = await fetch(`/api/projects/${state.project.id}/import-srt`, {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Lỗi nhập SRT");
      state.project = data.project;
      renderAllViews();
      showToast(`Đã nhập ${data.imported_count} câu từ file .SRT!`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Instant .SRT Output Download (Topbar + Tab 4)
  const triggerSrtDownload = () => {
    if (!state.project) return;
    const mode = el("exportSrtMode") ? el("exportSrtMode").value : "vi";
    cineOpen(`/api/projects/${state.project.id}/export-srt?mode=${mode}`, "_blank");
  };

  if (el("btnDownloadSrt")) el("btnDownloadSrt").addEventListener("click", triggerSrtDownload);
  if (el("btnQuickDlSrt")) el("btnQuickDlSrt").addEventListener("click", triggerSrtDownload);

  // 1. 2-Mode SRT Extraction (v4.3.0: Audio ASR / Offline Hardsub OCR + Auto-Layout + 429 Resume)
  const STT_OPTS_KEY = "cw_stt_opts_v43";
  let sttRateLimitTimer = null;

  const loadSttOpts = () => {
    try {
      const raw = JSON.parse(localStorage.getItem(STT_OPTS_KEY) || "{}");
      return {
        mode: raw.mode === "hardsub" ? "hardsub" : "audio",
        auto_layout: raw.auto_layout !== false,
        layout_mode: raw.layout_mode === "unified" ? "unified" : "dynamic",
        resume: raw.resume !== false,
      };
    } catch {
      return { mode: "audio", auto_layout: true, layout_mode: "dynamic", resume: true };
    }
  };

  const syncSttOptionsUI = () => {
    const modeSel = el("sttModeSelect");
    const chkAuto = el("chkSttAutoLayout");
    const layoutSel = el("sttLayoutModeSelect");
    const layoutRow = el("sttLayoutModeRow");
    const pill = el("sttModePill");
    const mode = modeSel ? modeSel.value : "audio";
    if (pill) {
      pill.textContent = mode === "hardsub" ? "OCR" : "ASR";
      pill.classList.toggle("is-ocr", mode === "hardsub");
    }
    if (layoutRow && chkAuto) {
      layoutRow.style.opacity = chkAuto.checked ? "1" : "0.45";
      if (layoutSel) layoutSel.disabled = !chkAuto.checked;
    }
    try {
      localStorage.setItem(
        STT_OPTS_KEY,
        JSON.stringify({
          mode,
          auto_layout: chkAuto ? chkAuto.checked : true,
          layout_mode: layoutSel ? layoutSel.value : "dynamic",
          resume: el("chkSttResume") ? el("chkSttResume").checked : true,
        })
      );
    } catch {}
  };

  (() => {
    const saved = loadSttOpts();
    if (el("sttModeSelect")) el("sttModeSelect").value = saved.mode;
    if (el("chkSttAutoLayout")) el("chkSttAutoLayout").checked = saved.auto_layout;
    if (el("sttLayoutModeSelect")) el("sttLayoutModeSelect").value = saved.layout_mode;
    if (el("chkSttResume")) el("chkSttResume").checked = saved.resume;
    syncSttOptionsUI();
  })();

  ["sttModeSelect", "chkSttAutoLayout", "sttLayoutModeSelect", "chkSttResume"].forEach((id) => {
    if (el(id)) el(id).addEventListener("change", syncSttOptionsUI);
  });

  const closeSttPopover = () => {
    const pop = el("sttOptionsPopover");
    if (pop) pop.hidden = true;
    if (el("btnSttOptions")) el("btnSttOptions").setAttribute("aria-expanded", "false");
  };

  if (el("btnSttOptions") && el("sttOptionsPopover")) {
    el("btnSttOptions").addEventListener("click", (e) => {
      e.stopPropagation();
      const pop = el("sttOptionsPopover");
      const open = pop.hidden;
      pop.hidden = !open;
      el("btnSttOptions").setAttribute("aria-expanded", open ? "true" : "false");
      if (open) {
        const rect = el("btnSttOptions").getBoundingClientRect();
        pop.style.top = `${Math.round(rect.bottom + 6)}px`;
        pop.style.left = `${Math.max(165, Math.min(window.innerWidth - 165, Math.round(rect.left)))}px`;
      }
    });
    if (el("btnCloseSttOptions")) el("btnCloseSttOptions").addEventListener("click", closeSttPopover);
    document.addEventListener("click", (e) => {
      const pop = el("sttOptionsPopover");
      if (pop && !pop.hidden && !pop.contains(e.target) && e.target !== el("btnSttOptions") && !el("btnSttOptions").contains(e.target)) {
        closeSttPopover();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeSttPopover();
    });
  }

  const hideSttRateLimitCard = () => {
    if (sttRateLimitTimer) {
      clearInterval(sttRateLimitTimer);
      sttRateLimitTimer = null;
    }
    if (el("sttRateLimitCard")) el("sttRateLimitCard").classList.remove("active");
  };

  const showSttRateLimitCard = (data) => {
    const card = el("sttRateLimitCard");
    if (!card) {
      showToast(data.message || "CapCut tạm giới hạn tách SRT.", true);
      return;
    }
    hideSttRateLimitCard();
    const saved = Number(data.saved_chunks || 0);
    const total = Number(data.total_chunks || 0);
    const failed = Number(data.failed_chunk || 0);
    let remainSec = Math.max(10, parseInt(data.retry_after_sec || 600, 10));
    let timeHint = "";
    if (data.resume_at_iso) {
      try {
        const dt = new Date(data.resume_at_iso);
        if (!Number.isNaN(dt.getTime())) {
          timeHint = dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
        }
      } catch {}
    }
    const isEn = (window.CineWeaveI18n?.getLang?.() || "vi") === "en";
    if (el("sttRateLimitMsg")) {
      el("sttRateLimitMsg").textContent = isEn
        ? `Paused at segment ${failed}/${total}. Safely saved ${saved}/${total} segments${timeHint ? ` · Recommended retry around ${timeHint}` : ""}. Resume with 1 worker without starting over.`
        : `Dừng tạm ở đoạn ${failed}/${total}. Đã lưu an toàn ${saved}/${total} đoạn${timeHint ? ` · Khuyến nghị thử lại khoảng ${timeHint}` : ""}. Bấm tiếp tục với 1 luồng, không cần làm lại từ đầu.`;
    }
    const renderTick = () => {
      const mins = Math.floor(remainSec / 60);
      const secs = remainSec % 60;
      if (el("sttRateLimitTimer")) {
        el("sttRateLimitTimer").textContent = `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
      }
    };
    renderTick();
    card.classList.add("active");
    sttRateLimitTimer = setInterval(() => {
      remainSec = Math.max(0, remainSec - 1);
      renderTick();
      if (remainSec <= 0) {
        clearInterval(sttRateLimitTimer);
        sttRateLimitTimer = null;
      }
    }, 1000);
  };

  if (el("btnCloseSttRateCard")) el("btnCloseSttRateCard").addEventListener("click", hideSttRateLimitCard);

  const runSttExtraction = async (overrides = {}) => {
    if (!state.project) return;
    closeSttPopover();
    hideSttRateLimitCard();

    const mode = overrides.mode || (el("sttModeSelect") ? el("sttModeSelect").value : "audio");
    const auto_layout = overrides.auto_layout !== undefined
      ? Boolean(overrides.auto_layout)
      : (el("chkSttAutoLayout") ? el("chkSttAutoLayout").checked : true);
    const layout_mode = overrides.layout_mode || (el("sttLayoutModeSelect") ? el("sttLayoutModeSelect").value : "dynamic");
    const resume = overrides.resume !== undefined
      ? Boolean(overrides.resume)
      : (el("chkSttResume") ? el("chkSttResume").checked : true);

    const btn = el("btnFastCapCutSTT");
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    const isEn = (window.CineWeaveI18n?.getLang?.() || "vi") === "en";
    btn.textContent = isEn ? "Extracting..." : "Đang tách...";
    const pollMsg = mode === "hardsub"
      ? (isEn ? "Scanning Hardsub OCR (offline)..." : "🎞️ Đang quét Hardsub OCR (offline)...")
      : (isEn ? "Extracting SRT via CapCut ASR..." : "⚡ Đang tách phụ đề .SRT (CapCut ASR)...");
    startProgressPolling(state.project.id, pollMsg);
    let sttFailed = false;
    cancelPendingAutosave();
    try {
      const payload = {
        language: state.project.studio?.language || "zh-CN",
        smart_merge: true,
        mode,
        auto_layout,
        layout_mode,
        resume,
      };
      if (overrides.workers) payload.workers = overrides.workers;
      if (overrides.fallback_local_whisper) payload.fallback_local_whisper = true;

      const res = await fetch(`/api/projects/${state.project.id}/capcut-stt`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (res.status === 429 && data && data.code === "STT_RATE_LIMIT_PAUSED") {
        sttFailed = true;
        showSttRateLimitCard(data);
        return;
      }
      if (!res.ok) throw new Error(data.detail || data.message || "Lỗi tách phụ đề SRT");
      state.project = data.project;
      if (data.layout && data.layout.linked && el("chkSubFollowBlur")) {
        el("chkSubFollowBlur").checked = true;
      }
      renderAllViews();
      showToast(data.message || "Đã tách phụ đề .SRT thành công!");
    } catch (err) {
      sttFailed = true;
      showToast(err.message, true);
    } finally {
      stopProgressPolling(sttFailed);
      btn.disabled = false;
      btn.innerHTML = origHtml;
      syncSttOptionsUI();
    }
  };

  el("btnFastCapCutSTT").addEventListener("click", () => runSttExtraction());
  if (el("btnRunSttFromPopover")) el("btnRunSttFromPopover").addEventListener("click", () => runSttExtraction());
  if (el("btnSttResumeOneWorker")) {
    el("btnSttResumeOneWorker").addEventListener("click", () =>
      runSttExtraction({ mode: "audio", workers: 1, resume: true })
    );
  }
  if (el("btnSttSwitchHardsub")) {
    el("btnSttSwitchHardsub").addEventListener("click", () => {
      if (el("sttModeSelect")) {
        el("sttModeSelect").value = "hardsub";
        syncSttOptionsUI();
      }
      runSttExtraction({ mode: "hardsub", resume: true });
    });
  }

  // 2. Gemini AI Translation (Chỉ 1 chế độ duy nhất chuẩn Hán-Việt) + Stop on Free Quota Limit
  const runTranslation = async (forceSkipTranslated = null) => {
    if (!state.project) return;
    hideQuotaCountdown();
    const btn = el("btnTranslateGemini");
    const origText = btn.textContent;
    const skipTranslated =
      forceSkipTranslated !== null
        ? forceSkipTranslated
        : el("chkSkipTranslated")
        ? el("chkSkipTranslated").checked
        : true;
    const stopOnQuota = el("chkStopOnQuota") ? el("chkStopOnQuota").checked : true;

    btn.disabled = true;
    btn.textContent = "Đang dịch...";
    const selectedMode = el("translateModeSelect") ? el("translateModeSelect").value : "gemini";
    const startMsg =
      selectedMode === "deepseek"
        ? "Đang dịch bằng DeepSeek + Kho TM..."
        : "Đang dịch bằng Gemini + Kho TM...";
    const project = state.project;
    try {
      await window.cinePrepareClose?.();
      if (state.project !== project) return;
      startProgressPolling(project.id, startMsg);
      const keys = el("geminiApiKeysInput")
        .value.split("\n")
        .map((k) => k.trim())
        .filter(Boolean);
      const dsKeys = (el("deepseekApiKeysInput")?.value || "")
        .split(/\r?\n/)
        .map((k) => k.trim())
        .filter(Boolean);
      const res = await fetch(`/api/projects/${project.id}/translate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          api_keys: keys,
          model: el("geminiModelSelect").value,
          deepseek_api_keys: dsKeys,
          deepseek_base_url: (el("deepseekBaseUrlInput")?.value || "https://api.deepseek.com/v1").trim(),
          deepseek_model: el("deepseekModelSelect")?.value || "deepseek-flash",
          genre: TM_GENRES.includes(project.genre) ? project.genre : "auto",
          style_profile: project.style_profile || "",
          condense_for_dubbing: el("chkCondenseDub").checked,
          mode: selectedMode,
          skip_translated: skipTranslated,
          stop_on_quota_exhausted: stopOnQuota,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Lỗi dịch thuật");
      if (state.project !== project) { stopProgressPolling(true); return; }
      state.project = data.project;
      if (typeof window.updateAutoContextBadge === "function") window.updateAutoContextBadge(state.project);
      renderAllViews();
      if (typeof refreshKnowledgeStats === "function") refreshKnowledgeStats();

      if (data.quota_paused || data.status === "paused_quota" || data.quota_exhausted) {
        stopProgressPolling(true);
        showQuotaCountdown(data, () => runTranslation(true));
        showToast(data.message || "Tạm dừng do hết hạn mức API. Đang đếm ngược để tiếp tục.");
      } else {
        stopProgressPolling(false);
        const totalCues = (state.project.cues || []).length;
        const doneCues =
          typeof data.translated_cues === "number"
            ? data.translated_cues
            : (state.project.cues || []).filter((c) => (c.translated_text || "").trim()).length;
        const warnNote =
          data.failed_batches > 0 ? ` · ${data.failed_batches} lô lỗi (bấm Dịch tiếp để bù)` : "";
        if (data.cancelled) {
          showToast(`Đã tạm dừng dịch (${doneCues}/${totalCues} câu đã lưu).`);
        } else {
          showToast(
            `Đã dịch ${doneCues}/${totalCues} câu (${data.engine || "AI"})${warnNote}.`,
            Boolean(data.failed_batches > 0)
          );
        }
      }
    } catch (err) {
      stopProgressPolling(true);
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.innerHTML = `<span class="step-num">2</span> Dịch Phim`;
    }
  };

  el("btnTranslateGemini").addEventListener("click", () => runTranslation(null));

  // Quota Countdown Card Buttons
  if (el("btnCloseQuotaCard")) {
    el("btnCloseQuotaCard").addEventListener("click", hideQuotaCountdown);
  }
  if (el("btnQuotaResumeNow")) {
    el("btnQuotaResumeNow").addEventListener("click", () => runTranslation(true));
  }

  // Pagination & Search controls for 50,000+ cues (60+ hour videos)
  if (el("cueSearchInput")) {
    el("cueSearchInput").addEventListener("input", (e) => {
      state.cueSearchQuery = e.target.value || "";
      state.cuePage = 1;
      renderCueList();
    });
  }
  if (el("btnCuePrevPage")) {
    el("btnCuePrevPage").addEventListener("click", () => {
      if (state.cuePage > 1) {
        state.cuePage--;
        renderCueList();
      }
    });
  }
  if (el("btnCueNextPage")) {
    el("btnCueNextPage").addEventListener("click", () => {
      state.cuePage++;
      renderCueList();
    });
  }
  if (el("btnCueJumpPlayhead")) {
    el("btnCueJumpPlayhead").addEventListener("click", () => {
      if (!state.project) return;
      const curMs = (el("mainVideo").currentTime || 0) * 1000;
      const cues = state.project.cues || [];
      let foundIdx = cues.findIndex((c) => curMs >= c.start_ms && curMs <= c.end_ms);
      if (foundIdx === -1) {
        foundIdx = cues.findIndex((c) => c.start_ms >= curMs);
      }
      if (foundIdx >= 0) {
        state.cueSearchQuery = "";
        if (el("cueSearchInput")) el("cueSearchInput").value = "";
        state.cuePage = Math.floor(foundIdx / state.cuePageSize) + 1;
        state.selectedCueId = cues[foundIdx].id;
        renderCueList();
        renderTimeline();
        showToast(`Đã nhảy tới Trang ${state.cuePage} (Câu #${foundIdx + 1})`);
      }
    });
  }

  // 4. Batch TTS Dubbing using K07VN/capcut-tts-api with Live Progress Bar
  const doBatchTts = async (onlyNeeded = false) => {
    if (!state.project || el("btnBatchTTS").disabled) return;
    const btn = el("btnBatchTTS");
    const projectId = state.project.id;
    btn.disabled = true;
    btn.textContent = "Đang tạo giọng...";
    let polling = false;
    try {
      await window.cinePrepareClose?.();
      if (state.project?.id !== projectId) return;
      startProgressPolling(projectId, "Đang tạo giọng đọc...");
      polling = true;
      const res = await fetch(`/api/projects/${projectId}/tts-batch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          narration_mode: "single_narrator",
          default_voice: state.project.default_voice || "BV074_streaming",
          auto_speed_fit: el("chkAutoSpeedFit") ? el("chkAutoSpeedFit").checked : true,
          enable_video_slowdown: el("chkVideoSlowdown") ? el("chkVideoSlowdown").checked : true,
          only_needed: onlyNeeded,
          skip_existing: el("chkSkipExistingTts") ? el("chkSkipExistingTts").checked : true,
        }),
      });
      const data = await res.json();
      if (!res.ok && window.showNameReviewBlock?.(data.detail, projectId)) {
        state.jobFailed = true;
        return;
      }
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Lỗi tạo TTS hàng loạt");
      if (state.project?.id !== projectId) return;
      window.clearNameReviewNotice?.(projectId);
      if (data.cancelled) { state.jobCancelled=true;state.project=data.project;renderAllViews();showToast('Đã hủy lồng tiếng; giữ các câu đã tạo.');return; }
      state.project = data.project;
      renderAllViews();
      const notes = [];
      if (data.skipped_existing_count > 0) notes.push(`bỏ qua ${data.skipped_existing_count} câu đã có`);
      if (data.fallback_count > 0) notes.push(`${data.fallback_count} câu dùng giọng dự phòng`);
      if (data.untranslated_skipped > 0) notes.push(`${data.untranslated_skipped} câu chưa dịch`);
      if (data.failed_count > 0) {
        notes.push(`${data.failed_count} câu lỗi (chạy “Chỉ cập nhật giọng cần thiết” để thử lại)`);
        displayInspection(el("ttsInspection"), {cue_issues: (data.failed_cues || []).map(
          row => ({...row, status: "failed"}))}, projectId);
      } else if (el("ttsInspection")) {
        el("ttsInspection").replaceChildren();
      }
      const suffix = notes.length ? ` (${notes.join(" · ")})` : "";
      showToast(
        `Đã tạo giọng ${data.generated_count} câu${suffix}.`,
        Boolean(data.failed_count > 0)
      );
    } catch (err) {
      state.jobFailed = true;
      showToast(err.message, true);
    } finally {
      if (polling) stopProgressPolling(Boolean(state.jobFailed));
      state.jobFailed = false;
      btn.disabled = false;
      btn.innerHTML = '<span class="step-num" aria-hidden="true">3</span> ';
      const label = document.createElement("span");
      label.dataset.i18n = "st.step3";
      label.textContent = window.t ? window.t("st.step3") : "Lồng tiếng";
      btn.append(label);
    }
  };
  el("btnBatchTTS").addEventListener("click", () => doBatchTts());
  el("btnUpdateNeededTts")?.addEventListener("click", () => doBatchTts(true));
  el("btnInspectTts")?.addEventListener("click", async () => {
    const id = state.project?.id;
    if (!id) return;
    try {
      await window.cinePrepareClose?.();
      if (state.project?.id !== id) return;
      const res = await fetch(`/api/projects/${id}/tts-status?auto_fit=${el("chkAutoSpeedFit")?.checked ?? true}`);
      if (!res.ok) throw new Error("Không tải được trạng thái giọng.");
      displayInspection(el("ttsInspection"), await res.json(), id);
    } catch (err) { showToast(err.message, true); }
  });
  let listenSample = null;
  el("btnListenTtsSample")?.addEventListener("click", () => {
    if (listenSample) {
      listenSample.pause();
      listenSample.onended = null;
      listenSample = null;
      el("btnListenTtsSample").textContent = "Nghe thử 3 câu đã có giọng";
      return;
    }
    const project = state.project;
    const cues = project?.cues || [];
    const selected = Math.max(0, cues.findIndex(c => c.id === state.selectedCueId));
    const queue = cues.slice(selected).filter(c => c.tts_audio_url && !c.is_merged_duplicate).slice(0, 3);
    if (!queue.length) { showToast("Chưa có giọng từ vị trí đang chọn."); return; }
    const audio = new Audio();
    listenSample = audio;
    const stop = () => {
      if (listenSample !== audio) return;
      listenSample = null;
      el("btnListenTtsSample").textContent = "Nghe thử 3 câu đã có giọng";
    };
    const next = () => {
      if (listenSample !== audio || state.project?.id !== project.id || !queue.length) { stop(); return; }
      audio.src = queue.shift().tts_audio_url;
      audio.play().catch(() => { stop(); showToast("Không phát được đoạn giọng thử.", true); });
    };
    audio.onended = next;
    audio.onerror = () => { stop(); showToast("Không đọc được đoạn giọng thử.", true); };
    el("btnListenTtsSample").textContent = "Dừng nghe thử";
    next();
  });
  el("btnRecoveryPoints")?.addEventListener("click", async () => {
    const id = state.project?.id;
    if (!id) return;
    const panel = el("projectRecoveryPoints");
    try {
      const res = await fetch(`/api/projects/${id}/recovery`);
      if (!res.ok) throw new Error("Không đọc được điểm khôi phục.");
      const {points} = await res.json();
      if (state.project?.id !== id) return;
      panel.replaceChildren();
      if (!points.length) panel.textContent = "Chưa có điểm khôi phục trước khi dịch lại.";
      for (const point of points) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "btn btn-sm";
        row.textContent = `Khôi phục thành bản sao · ${point.slice(0, 15)}`;
        row.addEventListener("click", async () => {
          if (state.project?.id !== id) return;
          row.disabled = true;
          try {
            const result = await fetch(`/api/projects/${id}/recovery/${point}`, {method: "POST"});
            const data = await result.json();
            if (!result.ok) throw new Error(data.detail || "Không tạo được bản sao.");
            showToast(`Đã tạo “${data.name}”. Mở trong danh sách dự án; bản hiện tại không đổi.`);
            const list = await fetch("/api/projects");
            if (list.ok) {
              state.projects = (await list.json()).projects || [];
              renderProjectSelector();
              if (state.project) el("projectSelect").value = state.project.id;
            }
          } catch (err) { showToast(err.message, true); }
          finally { row.disabled = false; }
        });
        panel.append(row);
      }
    } catch (err) { showToast(err.message, true); }
  });

  // Save Gemini & DeepSeek API Keys
  el("btnSaveApiKeys").addEventListener("click", async () => {
    const keys = el("geminiApiKeysInput")
      .value.split(/\r?\n/)
      .map((k) => k.trim())
      .filter(Boolean);
    const dsKeys = (el("deepseekApiKeysInput")?.value || "")
      .split(/\r?\n/)
      .map((k) => k.trim())
      .filter(Boolean);
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        gemini_api_keys: keys,
        default_model: el("geminiModelSelect").value,
        deepseek_api_keys: dsKeys,
        deepseek_base_url: (el("deepseekBaseUrlInput")?.value || "https://api.deepseek.com/v1").trim(),
        deepseek_model: el("deepseekModelSelect")?.value || "deepseek-flash",
      }),
    });
    if (res.ok) showToast(`Đã lưu ${keys.length} Gemini Key & ${dsKeys.length} DeepSeek Key!`);
  });

  if (el("btnCheckDeepSeekBalance")) {
    el("btnCheckDeepSeekBalance").addEventListener("click", async () => {
      const btn = el("btnCheckDeepSeekBalance");
      const out = el("deepseekBalanceText");
      const firstKey = ((el("deepseekApiKeysInput")?.value || "").split(/\r?\n/).map((k) => k.trim()).filter(Boolean)[0]) || "";
      btn.disabled = true;
      if (out) out.textContent = "Đang kiểm tra số dư...";
      try {
        const q = firstKey ? `?api_key=${encodeURIComponent(firstKey)}` : "";
        const res = await fetch(`/api/settings/deepseek/balance${q}`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Không kiểm tra được số dư");
        const infos = (data.balance_infos || [])
          .map((b) => `${b.total_balance} ${b.currency}`)
          .join(" · ");
        const msg = data.is_available
          ? `DeepSeek hoạt động · Số dư: ${infos || "Khả dụng"}`
          : `DeepSeek hết số dư (${infos || "0"})`;
        if (out) out.textContent = msg;
        showToast(msg);
      } catch (err) {
        if (out) out.textContent = `Lỗi: ${err.message}`;
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  }

  // User-approved translation memory is optional for cloud translation.
  window.refreshKnowledgeStats = async () => {
    const infoEl = el("knowledgeStatsText");
    try {
      const kRes = await fetch("/api/knowledge/stats");
      const k = kRes.ok ? await kRes.json() : {};
      const entries = Number(k.total_entries || 0);
      if (infoEl) {
        infoEl.textContent = `${entries} cặp câu · ${k.size_mb || 0} MB`;
      }
    } catch {
      if (infoEl) infoEl.textContent = "Không đọc được trạng thái Kho Tri Thức";
    }
  };
  refreshKnowledgeStats();

  if (el("btnPullKnowledge")) {
    el("btnPullKnowledge").addEventListener("click", async () => {
      const btn = el("btnPullKnowledge");
      btn.disabled = true;
      startProgressPolling("global_knowledge", "Đang tải Kho Tri Thức...");
      try {
        const res = await fetch("/api/knowledge/pull", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Lỗi tải Kho Tri Thức");
        stopProgressPolling(false);
        showToast(data.message || `Đã gộp Kho Tri Thức (+${data.inserted || 0} mới)${data.backup_name ? " và lưu bản sao trước khi gộp." : "."}`);
        refreshKnowledgeStats();
      } catch (err) {
        stopProgressPolling(true);
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  }

  if (el("btnPushKnowledge")) {
    el("btnPushKnowledge").addEventListener("click", async () => {
      const btn = el("btnPushKnowledge");
      btn.disabled = true;
      startProgressPolling("global_knowledge", "Đang đồng bộ Kho Tri Thức...");
      try {
        const res = await fetch("/api/knowledge/sync-push", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Lỗi đồng bộ Kho Tri Thức");
        stopProgressPolling(false);
        showToast(`Đã xác minh gói Kho Tri Thức mới (${data.asset_size_mb || 0} MB); không xóa bản cũ.`);
        refreshKnowledgeStats();
      } catch (err) {
        stopProgressPolling(true);
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  }

  // Unified Security, API Keys, Cookies, Vault & Temp Cleanup Modal
  const refreshTempCacheStats = async () => {
    const lbl = el("tempCacheStatsText");
    if (!lbl) return;
    try {
      const res = await fetch("/api/system/temp-stats");
      if (!res.ok) return;
      const st = await res.json();
      lbl.textContent = st.item_count > 0
        ? `${st.item_count} mục tạm / cache · ${st.total_mb} MB`
        : "Bộ nhớ tạm đang sạch (0 MB).";
    } catch (_) {}
  };

  if (el("btnClearTempCache")) {
    el("btnClearTempCache").addEventListener("click", async () => {
      const btn = el("btnClearTempCache");
      btn.disabled = true;
      try {
        const res = await fetch("/api/system/clear-temp", { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Lỗi dọn bộ nhớ tạm");
        await refreshTempCacheStats();
        showToast(`Đã dọn ${data.removed_items} mục tạm (giải phóng ${data.freed_mb} MB).`);
      } catch (err) {
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  const openSecurityModal = () => {
    refreshHgAuthStatus();
    refreshTempCacheStats();
    const modal = el("securityModal");
    if (modal) modal.classList.add("active");
  };
  const closeSecurityModal = () => {
    const modal = el("securityModal");
    if (modal) modal.classList.remove("active");
  };
  if (el("btnOpenSecurityModal")) el("btnOpenSecurityModal").addEventListener("click", openSecurityModal);
  if (el("btnOpenSecurityFromTab")) el("btnOpenSecurityFromTab").addEventListener("click", openSecurityModal);
  if (el("btnOpenSecurityFromBili")) {
    el("btnOpenSecurityFromBili").addEventListener("click", () => {
      closeBiliModal();
      openSecurityModal();
    });
  }
  if (el("btnCloseSecurityModal")) el("btnCloseSecurityModal").addEventListener("click", closeSecurityModal);
  if (el("btnDoneSecurityModal")) el("btnDoneSecurityModal").addEventListener("click", closeSecurityModal);
  if (el("securityModal")) {
    el("securityModal").addEventListener("click", (e) => {
      if (e.target === el("securityModal")) closeSecurityModal();
    });
  }
  if (el("btnSaveBiliCookie")) {
    el("btnSaveBiliCookie").addEventListener("click", async () => {
      const btn = el("btnSaveBiliCookie");
      const content = (el("biliCookieInput")?.value || "").trim();
      if (!content) {
        showToast("Vui lòng dán Cookie Bilibili trước khi lưu.", true);
        return;
      }
      btn.disabled = true;
      try {
        const res = await fetch("/api/workspace/cookies", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ platform: "bilibili", content }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Lỗi lưu Cookie Bilibili");
        if (el("biliCookieStatusBadge")) el("biliCookieStatusBadge").textContent = "Đã lưu";
        showToast("Đã lưu Cookie Bilibili.");
      } catch (err) {
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  if (el("btnLockVault")) {
    el("btnLockVault").addEventListener("click", async () => {
      const pwd = (el("vaultPassphraseInput")?.value || "").trim();
      const keys = (el("geminiApiKeysInput")?.value || "").split(/\r?\n/).map((k) => k.trim()).filter(Boolean);
      const dsKeys = (el("deepseekApiKeysInput")?.value || "").split(/\r?\n/).map((k) => k.trim()).filter(Boolean);
      try {
        const res = await fetch("/api/settings/vault/lock", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            passphrase: pwd,
            gemini_api_keys: keys,
            default_model: el("geminiModelSelect")?.value || "gemini-3.5-flash",
            deepseek_api_keys: dsKeys,
            deepseek_base_url: (el("deepseekBaseUrlInput")?.value || "https://api.deepseek.com/v1").trim(),
            deepseek_model: el("deepseekModelSelect")?.value || "deepseek-flash",
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Lỗi khóa Vault");
        if (el("vaultPassphraseInput")) el("vaultPassphraseInput").value = "";
        const gCnt = data.vault?.key_count ?? keys.length;
        const dCnt = data.vault?.deepseek_key_count ?? dsKeys.length;
        if (el("vaultStatusText")) {
          el("vaultStatusText").textContent = `Đã khóa ${gCnt} Gemini + ${dCnt} DeepSeek key.`;
        }
        showToast(`Đã khóa ${gCnt} Gemini + ${dCnt} DeepSeek key.`);
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  if (el("btnUnlockVault")) {
    el("btnUnlockVault").addEventListener("click", async () => {
      const pwd = (el("vaultPassphraseInput")?.value || "").trim();
      try {
        const res = await fetch("/api/settings/vault/unlock", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ passphrase: pwd }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Lỗi mở khóa Vault");
        const restored = data.settings?.gemini_api_keys || [];
        const restoredDs = data.settings?.deepseek_api_keys || [];
        if (el("geminiApiKeysInput")) el("geminiApiKeysInput").value = restored.join("\n");
        if (el("geminiModelSelect") && data.settings?.default_model) {
          el("geminiModelSelect").value = data.settings.default_model;
        }
        if (el("deepseekApiKeysInput")) el("deepseekApiKeysInput").value = restoredDs.join("\n");
        if (el("deepseekBaseUrlInput") && data.settings?.deepseek_base_url) {
          el("deepseekBaseUrlInput").value = data.settings.deepseek_base_url;
        }
        if (el("deepseekModelSelect") && data.settings?.deepseek_model) {
          el("deepseekModelSelect").value = data.settings.deepseek_model;
        }
        if (el("vaultPassphraseInput")) el("vaultPassphraseInput").value = "";
        showToast(`Đã mở ${restored.length} Gemini + ${restoredDs.length} DeepSeek key.`);
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  // Upload BGM
  el("uploadBgmInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file || !state.project) return;
    const fd = new FormData();
    fd.append("file", file);
    const bgmCardKey = `local:upload-bgm:${Date.now()}`;
    upsertProgressCard(bgmCardKey, {
      title: `Đang tải nhạc nền "${file.name}"...`,
      percent: 1,
      detail: "Đang tải tệp âm thanh lên dự án...",
    });
    try {
      const proj = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", `/api/projects/${state.project.id}/upload-bgm`);
        xhr.upload.onprogress = (ev) => {
          if (!ev.lengthComputable) return;
          const pct = Math.min(95, Math.max(1, Math.round((ev.loaded / ev.total) * 95)));
          const loadedMb = (ev.loaded / (1024 * 1024)).toFixed(1);
          const totalMb = (ev.total / (1024 * 1024)).toFixed(1);
          upsertProgressCard(bgmCardKey, {
            title: `Đang tải nhạc nền "${file.name}"...`,
            percent: pct,
            detail: `Đã tải ${loadedMb}/${totalMb} MB...`,
          });
        };
        xhr.upload.onload = () => {
          upsertProgressCard(bgmCardKey, {
            title: `Đang tải nhạc nền "${file.name}"...`,
            percent: 98,
            detail: "Đang lưu nhạc nền vào dự án...",
          });
        };
        xhr.onload = () => {
          try {
            const data = JSON.parse(xhr.responseText || "{}");
            if (xhr.status >= 200 && xhr.status < 300) resolve(data);
            else reject(new Error(data.detail || "Lỗi tải nhạc nền BGM"));
          } catch {
            reject(new Error("Lỗi đọc phản hồi khi tải nhạc nền BGM"));
          }
        };
        xhr.onerror = () => reject(new Error("Mất kết nối khi tải nhạc nền BGM"));
        xhr.send(fd);
      });
      finishProgressCard(bgmCardKey, false);
      state.project = proj;
      window.cineProject?.(proj.id, proj.name);
      el("bgmPreviewAudio").src = proj.bgm_url;
      el("bgmStatusText").textContent = `Đang dùng nhạc nền: ${proj.bgm_name}`;
      if (el("btnRemoveBgm")) el("btnRemoveBgm").style.display = "inline-flex";
      const mainVid = el("mainVideo");
      if (mainVid && !mainVid.paused) {
        el("bgmPreviewAudio").volume = Math.max(0, Math.min(1, state.project?.audio_settings?.bgm_volume ?? 0.2));
        el("bgmPreviewAudio").play().catch(() => {});
      }
      showToast("Đã tải nhạc nền BGM vào dự án!");
    } catch (err) {
      finishProgressCard(bgmCardKey, true);
      showToast(err.message, true);
    } finally {
      e.target.value = "";
    }
  });

  if (el("btnRemoveBgm")) {
    el("btnRemoveBgm").addEventListener("click", () => {
      if (!state.project) return;
      pushUndoSnapshot();
      state.project.bgm_file = null;
      state.project.bgm_name = null;
      state.project.bgm_url = null;
      const bgmEl = el("bgmPreviewAudio");
      if (bgmEl) {
        bgmEl.pause();
        bgmEl.removeAttribute("src");
      }
      el("bgmStatusText").textContent = "Chưa dùng nhạc nền ngoài (đang dùng âm thanh gốc của phim).";
      el("btnRemoveBgm").style.display = "none";
      if (el("uploadBgmInput")) el("uploadBgmInput").value = "";
      scheduleSaveProject();
      showToast("Đã gỡ nhạc nền BGM khỏi dự án.");
    });
  }

  // 5. Export Video Modal & Fast Original Quality Render with Live Progress Bar
  const openExportModal = () => {
    if (!state.project) return;
    const modal = el("exportVideoModal");
    if (!modal) return;
    if (el("exportResultBanner")) el("exportResultBanner").style.display = "none";
    modal.classList.add("active");
  };

  const closeExportModal = () => {
    const modal = el("exportVideoModal");
    if (modal) modal.classList.remove("active");
  };

  const refreshExportGpuBadge = async () => {
    const badge = el("exportGpuStatusBadge");
    if (!badge) return;
    try {
      const res = await fetch("/api/system/gpu-status");
      if (!res.ok) return;
      const g = await res.json();
      if (g.is_gpu) {
        const hw = g.active_hwaccel ? ` · Decode: ${String(g.active_hwaccel).toUpperCase()}` : "";
        badge.textContent = `GPU: ${g.display_name} (${g.active_tier})${hw}`;
        badge.style.color = "#34d399";
      } else {
        badge.textContent = `CPU: ${g.display_name}`;
        badge.style.color = "#94a3b8";
      }
    } catch (_) {}
  };

  if (el("btnOpenExportModal")) {
    el("btnOpenExportModal").addEventListener("click", () => {
      openExportModal();
      refreshExportGpuBadge();
    });
  }
  if (el("btnOpenExportFromTab")) {
    el("btnOpenExportFromTab").addEventListener("click", () => {
      openExportModal();
      refreshExportGpuBadge();
    });
  }
  if (el("btnCloseExportModal")) el("btnCloseExportModal").addEventListener("click", closeExportModal);
  if (el("btnCancelExportModal")) el("btnCancelExportModal").addEventListener("click", closeExportModal);

  // Unified Multi-Platform & Playlist Fast Downloader Modal bindings
  let probedEntries = [];

  const refreshHgAuthStatus = async () => {
    try {
      const res = await fetch("/api/downloader/hongguo-auth");
      if (!res.ok) return;
      const st = await res.json();
      const badge = el("hgAuthStatusBadge");
      if (badge) {
        if (st.has_cookie || st.has_device_id) {
          badge.textContent = st.has_cookie ? "Đã có Cookie" : "Đã có Device ID";
          badge.style.color = "#34d399";
        } else {
          badge.textContent = "Chưa cấu hình";
          badge.style.color = "#64748b";
        }
      }
      if (el("hgDeviceIdInput") && st.device_id) el("hgDeviceIdInput").value = st.device_id;
      if (el("hgIidInput") && st.iid) el("hgIidInput").value = st.iid;
      if (el("hgProxyInput") && st.proxy) el("hgProxyInput").value = st.proxy;
    } catch (_) {}
  };

  if (el("btnSaveHgAuth")) {
    el("btnSaveHgAuth").addEventListener("click", async () => {
      const btn = el("btnSaveHgAuth");
      btn.disabled = true;
      try {
        const res = await fetch("/api/downloader/hongguo-auth", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            cookie: el("hgCookieInput") ? el("hgCookieInput").value.trim() : "",
            device_id: el("hgDeviceIdInput") ? el("hgDeviceIdInput").value.trim() : "",
            iid: el("hgIidInput") ? el("hgIidInput").value.trim() : "",
            proxy: el("hgProxyInput") ? el("hgProxyInput").value.trim() : "",
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Lỗi lưu cấu hình Hồng Quả");
        await refreshHgAuthStatus();
        showToast("Đã lưu Cookie Hồng Quả.");
      } catch (err) {
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  const openBiliModal = () => {
    refreshHgAuthStatus();
    const modal = el("bilibiliModal");
    if (modal) {
      modal.classList.add("active");
      if (el("biliInputUrl")) el("biliInputUrl").focus();
    }
  };
  const closeBiliModal = () => {
    const modal = el("bilibiliModal");
    if (modal) modal.classList.remove("active");
  };
  if (el("btnOpenBiliModal")) el("btnOpenBiliModal").addEventListener("click", () => cineOpen("/workspace.html?view=download", "_blank", "width=1480,height=940"));
  if (el("btnCloseBiliModal")) el("btnCloseBiliModal").addEventListener("click", closeBiliModal);
  if (el("btnCancelBiliModal")) el("btnCancelBiliModal").addEventListener("click", closeBiliModal);

  const renderProbedList = () => {
    const box = el("dlProbeResultsBox");
    const list = el("dlProbeList");
    const summary = el("dlProbeSummaryText");
    if (!box || !list) return;
    if (!probedEntries.length) {
      box.style.display = "none";
      return;
    }
    box.style.display = "block";
    const selCount = probedEntries.filter((x) => x.selected).length;
    if (summary) summary.textContent = `Tìm thấy ${probedEntries.length} video (Đã chọn ${selCount})`;
    list.innerHTML = "";
    probedEntries.forEach((item, i) => {
      const row = document.createElement("label");
      row.style.cssText = "display:flex; align-items:center; gap:7px; font-size:11.5px; color:#e2e8f0; cursor:pointer; padding:2px 4px; border-radius:4px; background:rgba(15,23,42,0.55);";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = Boolean(item.selected);
      chk.addEventListener("change", () => {
        item.selected = chk.checked;
        const cnt = probedEntries.filter((x) => x.selected).length;
        if (summary) summary.textContent = `Tìm thấy ${probedEntries.length} video (Đã chọn ${cnt})`;
      });
      const durTxt = item.duration_sec ? `${Math.floor(item.duration_sec / 60)}p${String(item.duration_sec % 60).padStart(2, "0")}s` : "";
      const span = document.createElement("span");
      span.style.cssText = "flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;";
      span.textContent = `${i + 1}. [${item.extractor || "Web"}] ${item.title}${durTxt ? " · " + durTxt : ""}`;
      span.title = item.title;
      row.append(chk);
      if (item.thumbnail?.startsWith("https://")) {
        const thumbnail = new Image(64,36);
        thumbnail.referrerPolicy = "no-referrer";
        thumbnail.loading = "lazy";
        thumbnail.alt = "";
        thumbnail.style.objectFit = "cover";
        thumbnail.src = item.thumbnail;
        row.append(thumbnail);
      }
      row.append(span);
      list.appendChild(row);
    });
  };

  if (el("btnProbeSelectAll")) {
    el("btnProbeSelectAll").addEventListener("click", () => {
      probedEntries.forEach((x) => (x.selected = true));
      renderProbedList();
    });
  }
  if (el("btnProbeSelectNone")) {
    el("btnProbeSelectNone").addEventListener("click", () => {
      probedEntries.forEach((x) => (x.selected = false));
      renderProbedList();
    });
  }

  if (el("btnProbeMediaUrls")) {
    el("btnProbeMediaUrls").addEventListener("click", async () => {
      const rawUrl = el("biliInputUrl") ? el("biliInputUrl").value.trim() : "";
      if (!rawUrl) {
        showToast("Vui lòng nhập ít nhất 1 đường link Video hoặc Playlist!", true);
        return;
      }
      const btn = el("btnProbeMediaUrls");
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Đang quét...";
      const dlWrap = el("dlModalProgressWrap");
      if (dlWrap) {
        dlWrap.style.display = "block";
        if (el("dlModalProgressTitle")) el("dlModalProgressTitle").textContent = "Đang quét danh sách link...";
        if (el("dlModalProgressPct")) el("dlModalProgressPct").textContent = "35%";
        if (el("dlModalProgressFill")) el("dlModalProgressFill").style.width = "35%";
        if (el("dlModalProgressStep")) el("dlModalProgressStep").textContent = "Đang phân tích video / playlist...";
        if (el("dlModalProgressEta")) el("dlModalProgressEta").textContent = "";
      }
      try {
        const res = await fetch("/api/downloader/probe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            raw_input: rawUrl,
            max_items: 200,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Không thể quét link");
        probedEntries = data.items || [];
        renderProbedList();
        if (dlWrap) {
          if (el("dlModalProgressPct")) el("dlModalProgressPct").textContent = "100%";
          if (el("dlModalProgressFill")) el("dlModalProgressFill").style.width = "100%";
          if (el("dlModalProgressStep")) el("dlModalProgressStep").textContent = `Tìm thấy ${probedEntries.length} video.`;
          setTimeout(() => { dlWrap.style.display = "none"; }, 900);
        }
        showToast(`Tìm thấy ${probedEntries.length} video.`);
      } catch (err) {
        if (dlWrap) dlWrap.style.display = "none";
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  }

  if (el("biliInputUrl")) {
    el("biliInputUrl").addEventListener("input", () => {
      if (probedEntries.length) {
        probedEntries = [];
        renderProbedList();
      }
    });
  }

  if (el("btnConfirmImportBili")) {
    el("btnConfirmImportBili").addEventListener("click", async () => {
      const rawUrl = el("biliInputUrl") ? el("biliInputUrl").value.trim() : "";
      const selectedUrls = probedEntries.filter((x) => x.selected).map((x) => x.url);
      if (!rawUrl && !selectedUrls.length) {
        showToast("Vui lòng nhập link Video/Playlist (YouTube, Douyin, TikTok, Bilibili) hoặc mã BV!", true);
        return;
      }
      const btn = el("btnConfirmImportBili");
      const origText = btn.textContent;
      btn.disabled = true;
      btn.textContent = "⚡ Đang tải tốc độ cao...";
      try {
        if(probedEntries.length && !selectedUrls.length) throw Error("Chọn ít nhất một tập.");
        const res = await fetch("/api/workspace/download", {
          method: "POST",
          headers: {"Content-Type": "application/json", "X-Cineweave": "workspace"},
          body: JSON.stringify({
            urls: selectedUrls,
            raw_input: rawUrl,
            quality: el("biliQnSelect")?.value || "1080",
            fetch_subs: el("chkDlFetchSubs")?.checked || false,
            merge_episodes: el("chkDlMergeEpisodes")?.checked || false,
            allow_duplicate: true,
            auto_handoff: true,
          }),
        });
        const job = await res.json();
        if (!res.ok) throw Error(job.detail || "Lỗi tạo hàng đợi tải");
        cineStorage.setItem('cw-download-'+job.id,'waiting');
        closeBiliModal();
        cineOpen('/workspace.html?view=download');
      } catch (err) {
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
        btn.textContent = origText;
      }
    });
  }

  if (el("btnBrowseExportPath")) {
    el("btnBrowseExportPath").addEventListener("click", async () => {
      if (!state.project) return;
      const safeName = (state.project.name || "cineweave_video").replace(/[^a-zA-Z0-9_\-\u00C0-\u1EF9 ]/g, "_");
      const btn = el("btnBrowseExportPath");
      btn.disabled = true;
      btn.textContent = "Đang mở...";
      try {
        const curInput = el("customExportPathInput") ? el("customExportPathInput").value.trim() : "";
        const res = await fetch("/api/dialog/save-video", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            default_filename: `${safeName}_vietsub_dub.mp4`,
            initial_path: curInput || null,
          }),
        });
        const data = await res.json();
        const chosen = data.chosen_path || data.path;
        if (chosen && el("customExportPathInput")) {
          el("customExportPathInput").value = chosen;
        }
      } catch (err) {
        showToast("Không thể mở hộp thoại chọn file: " + err.message, true);
      } finally {
        btn.disabled = false;
        btn.textContent = "Chọn...";
      }
    });
  }

  if (el("btnOpenExportFolder")) {
    el("btnOpenExportFolder").addEventListener("click", async () => {
      if (!state.lastSavedExportPath) return;
      await fetch("/api/dialog/open-folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: state.lastSavedExportPath }),
      });
    });
  }

  const triggerRender = async (opts = {}) => {
    if (!state.project) return;
    const {
      startSec = null,
      endSec = null,
      fastSoftsub = false,
      qualityMode = "original_crf16",
      customOutputPath = null,
      btnEl = null,
      sample = false,
      inspectOnly = false,
      useGpu = true,
    } = opts;
    const projectId = state.project.id;
    if ([el("btnConfirmStartExport"), el("btnSampleExport"), el("btnInspectExport")].some(b => b?.disabled)) return;
    const btn = btnEl || el("btnConfirmStartExport");
    const origText = btn ? btn.textContent : "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = inspectOnly ? "Đang kiểm..." : "Đang xuất...";
    }

    let polling = false;
    try {
      await window.cinePrepareClose?.();
      if (state.project?.id !== projectId) return;
      const options = {
        start_sec: startSec,
        end_sec: endSec,
        fast_softsub: fastSoftsub || qualityMode === "original_stream_copy",
        quality_mode: qualityMode,
        custom_output_path: customOutputPath,
        use_gpu: useGpu,
        sample,
      };
      const send = endpoint => fetch(`/api/projects/${projectId}/${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(options),
      });
      const preflight = await send("render-preflight");
      const checks = await preflight.json();
      if (!preflight.ok) throw new Error(checks.detail || "Không kiểm được cấu hình xuất.");
      if (state.project?.id !== projectId) return;
      displayInspection(el("exportInspection"), checks, projectId, true);
      if (inspectOnly || checks.errors?.length) return;
      startProgressPolling(projectId, sample ? "Đang xuất thử..." : "Đang xuất video MP4...");
      polling = true;
      const res = await send("render");
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Lỗi xuất video");
      if (state.project?.id !== projectId) return;
      if (data.cancelled) { state.jobCancelled=true;showToast('Đã hủy xuất video.');return; }
      state.project = data.project;
      renderExportsList();

      const savedPath = data.export.saved_path || "";
      state.lastSavedExportPath = savedPath;
      if (el("exportResultBanner")) {
        el("exportResultBanner").style.display = "block";
        const method = data.export.video_method;
        const encoder = data.export.encoder;
        const encoding = encoder ? ` · ${encoder}${data.export.encoder_fallback ? " (dự phòng)" : ""}`
          : (method === "copy" ? " · Giữ luồng hình" : method === "cache" ? " · Dùng hình đã xuất" : "");
        const decoded = data.export.sample_decoded ? " · Đã giải mã kiểm tra" : "";
        el("exportResultPathText").textContent = `${savedPath} (${data.export.size_mb} MB · ${data.export.duration_sec}s${encoding}${decoded})`;
        if (el("btnDownloadExportLink")) {
          if (data.export.url) {
            el("btnDownloadExportLink").style.display = "";
            el("btnDownloadExportLink").href = `${data.export.url}?download=1`;
            el("btnDownloadExportLink").download = data.export.filename;
          } else {
            el("btnDownloadExportLink").style.display = "none";
          }
        }
      }
      showToast(`Đã xuất xong: ${savedPath || data.export.filename} (${data.export.size_mb} MB).`);
      if (data.pacing_warning) {
        setTimeout(() => showToast(`${data.pacing_warning}`, true), 1200);
      }
    } catch (err) {
      state.jobFailed = true;
      showToast(err.message, true);
    } finally {
      if (polling) stopProgressPolling(Boolean(state.jobFailed));
      state.jobFailed = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = origText;
      }
    }
  };

  const exportOptions = (btn, sample = false, inspectOnly = false) => {
      const qMode = el("exportQualityModeSelect") ? el("exportQualityModeSelect").value : "original_crf16";
      const customPath = el("customExportPathInput") ? el("customExportPathInput").value.trim() : "";
      const sMin = el("renderStartMin") ? parseFloat(el("renderStartMin").value) : NaN;
      const eMin = el("renderEndMin") ? parseFloat(el("renderEndMin").value) : NaN;
      const startSec = !isNaN(sMin) && sMin > 0 ? sMin * 60 : null;
      const endSec = !isNaN(eMin) && eMin > 0 ? eMin * 60 : null;
      triggerRender({
        startSec: sample ? (el("mainVideo")?.currentTime || 0) : startSec,
        endSec: sample ? null : endSec,
        qualityMode: qMode === "custom" ? "custom_"+Math.round(Math.max(500,Math.min(30000,Number(el("cwBitrate").value))))+"_"+ Math.round(Math.max(14,Math.min(29,Number(el("cwCrf").value)))) : qMode,
        fastSoftsub: qMode === "original_stream_copy",
        customOutputPath: customPath || null,
        btnEl: btn, sample, inspectOnly, useGpu: !el("exportCpuOnly")?.checked,
      });
  };
  el("btnConfirmStartExport")?.addEventListener("click", e => exportOptions(e.currentTarget));
  el("btnInspectExport")?.addEventListener("click", e => exportOptions(e.currentTarget, false, true));
  el("btnSampleExport")?.addEventListener("click", e => exportOptions(e.currentTarget, true));

  // Undo / Redo
  el("btnUndo").addEventListener("click", performUndo);
  el("btnRedo").addEventListener("click", performRedo);
}

function _applyRestoredSnapshot(snapObj, label) {
  Object.assign(state.project, snapObj);
  // Sanitize selections against restored arrays
  const cues = state.project.cues || [];
  const blurs = state.project.blur_regions || [];
  state.selectedTargets = (state.selectedTargets || []).filter((t) => {
    if (t.track === "sub" || t.track === "tts") return t.idx >= 0 && t.idx < cues.length;
    if (t.track === "blur") return t.idx >= 0 && t.idx < blurs.length;
    return true;
  });
  if (state.selectedCueId && !cues.some((c) => c.id === state.selectedCueId)) {
    state.selectedCueId = cues.length ? cues[0].id : null;
  }
  if (state.activeBlurIdx >= blurs.length) {
    state.activeBlurIdx = Math.max(0, blurs.length - 1);
  }
  // Sync BGM player UI
  const bgmEl = el("bgmPreviewAudio");
  if (state.project.bgm_url) {
    if (bgmEl && bgmEl.getAttribute("src") !== state.project.bgm_url) {
      bgmEl.src = state.project.bgm_url;
    }
    if (el("bgmStatusText")) {
      el("bgmStatusText").textContent = `Đang dùng nhạc nền: ${state.project.bgm_name || state.project.bgm_file}`;
    }
    if (el("btnRemoveBgm")) el("btnRemoveBgm").style.display = "inline-flex";
  } else {
    if (bgmEl) {
      bgmEl.pause();
      bgmEl.removeAttribute("src");
    }
    if (el("bgmStatusText")) {
      el("bgmStatusText").textContent = "Chưa dùng nhạc nền ngoài (đang dùng âm thanh gốc của phim).";
    }
    if (el("btnRemoveBgm")) el("btnRemoveBgm").style.display = "none";
  }
  syncInspectorFromProject();
  renderAllViews();
  syncPlaybackLoop();
  updateUndoRedoButtons();
  scheduleSaveProject();
  if (label) showToast(label);
}

function performUndo() {
  if (!state.project || !state.undoStack.length) return;
  const currentSnap = _captureUndoSnapshot();
  const maxDepth = _getUndoMaxDepth();
  state.redoStack.push(currentSnap);
  while (state.redoStack.length > maxDepth) state.redoStack.shift();
  const prev = JSON.parse(state.undoStack.pop());
  _applyRestoredSnapshot(prev, `Đã hoàn tác (còn ${state.undoStack.length} bước)`);
}

function performRedo() {
  if (!state.project || !state.redoStack.length) return;
  const currentSnap = _captureUndoSnapshot();
  const maxDepth = _getUndoMaxDepth();
  state.undoStack.push(currentSnap);
  while (state.undoStack.length > maxDepth) state.undoStack.shift();
  const next = JSON.parse(state.redoStack.pop());
  _applyRestoredSnapshot(next, `Đã làm lại (còn ${state.redoStack.length} bước)`);
}

function setupPaneResizers() {
  const resizerLeft = el("resizerLeft");
  const resizerRight = el("resizerRight");
  const resizerTimeline = el("resizerTimeline");

  if (resizerLeft) {
    resizerLeft.addEventListener("mousedown", (e) => {
      e.preventDefault();
      resizerLeft.classList.add("dragging");
      document.body.classList.add("is-resizing");
      const onMove = (ev) => {
        const newW = Math.max(290, Math.min(680, ev.clientX));
        document.documentElement.style.setProperty("--left-pane-w", `${newW}px`);
        renderVideoOverlays();
      };
      const onUp = () => {
        resizerLeft.classList.remove("dragging");
        document.body.classList.remove("is-resizing");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        renderTimeline();
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  }

  if (resizerRight) {
    resizerRight.addEventListener("mousedown", (e) => {
      e.preventDefault();
      resizerRight.classList.add("dragging");
      document.body.classList.add("is-resizing");
      const onMove = (ev) => {
        const newW = Math.max(260, Math.min(540, window.innerWidth - ev.clientX));
        document.documentElement.style.setProperty("--right-pane-w", `${newW}px`);
        renderVideoOverlays();
      };
      const onUp = () => {
        resizerRight.classList.remove("dragging");
        document.body.classList.remove("is-resizing");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        renderTimeline();
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  }

  if (resizerTimeline) {
    resizerTimeline.addEventListener("mousedown", (e) => {
      e.preventDefault();
      resizerTimeline.classList.add("dragging");
      document.body.classList.add("is-resizing");
      const onMove = (ev) => {
        const newH = Math.max(150, Math.min(440, window.innerHeight - ev.clientY));
        document.documentElement.style.setProperty("--timeline-dock-h", `${newH}px`);
        renderVideoOverlays();
      };
      const onUp = () => {
        resizerTimeline.classList.remove("dragging");
        document.body.classList.remove("is-resizing");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        renderTimeline();
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  }
}

function setupKeyboardShortcuts() {
  // Close "Thêm" overflow menu on outside click or Escape
  document.addEventListener("click", (e) => {
    const menu = el("topbarMoreMenu");
    if (menu && menu.open && !menu.contains(e.target)) {
      menu.open = false;
    }
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const menu = el("topbarMoreMenu");
      if (menu && menu.open) {
        menu.open = false;
        menu.querySelector("summary")?.focus();
        return;
      }
    }
    if (["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
    if (e.code === "Space") {
      e.preventDefault();
      el("btnPlayPause").click();
    } else if (e.key === "s" || e.key === "S") {
      e.preventDefault();
      splitSelectedCueAtPlayhead();
    } else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      if (e.shiftKey) {
        rippleDeleteSelectedTarget();
      } else {
        deleteSelectedTarget();
      }
    } else if (e.key === "q" || e.key === "Q") {
      e.preventDefault();
      rippleTrimHeadAtPlayhead();
    } else if (e.key === "w" || e.key === "W") {
      e.preventDefault();
      rippleTrimTailAtPlayhead();
    } else if (e.key === "[") {
      e.preventDefault();
      if (el("btnToggleLeftPane")) el("btnToggleLeftPane").click();
    } else if (e.key === "]") {
      e.preventDefault();
      if (el("btnToggleRightPane")) el("btnToggleRightPane").click();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      if (e.shiftKey) performRedo();
      else performUndo();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
      e.preventDefault();
      performRedo();
    }
  });
}

window.addEventListener("DOMContentLoaded", () => {
  window.CineI18n?.onChange(() => {
    renderProjectSelect();
    if (state.project) {
      updateAutoContextBadge(state.project);
      renderCueList();
      renderVoiceList();
      renderExportsList();
      renderTimeline();
      const vid = el("mainVideo");
      if (el("btnPlayPause") && vid) {
        el("btnPlayPause").textContent = vid.paused ? window.t("st.play") : window.t("st.pause");
      }
      if (!state.project.bgm_url && el("bgmStatusText")) {
        el("bgmStatusText").textContent = window.t("st.noBgm");
      }
    }
  });
  initApp();
});
