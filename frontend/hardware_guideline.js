/* CineWeave Studio v3.4.3 — 5-Tier Hardware Profile Selector & A-Z Guideline Panel */
(function () {
  "use strict";

  const TIER_RANK = { low: 0, mid: 1, mid_high: 2, high: 3, ultra: 4 };
  let currentHwData = null;
  let pendingOverrideMode = null;

  function $(id) {
    return document.getElementById(id);
  }

  function activeProjectId() {
    const sel = $("projectSelect");
    return sel && sel.value ? sel.value : "";
  }

  function setTopbarBadge(data) {
    const btn = $("btnOpenHwProfile");
    const label = $("hwProfileBadgeText");
    if (!btn || !label || !data) return;
    const cfg = data.config || {};
    const suffix = data.is_auto ? " (Auto)" : data.is_override_higher ? " ⚠️" : "";
    label.textContent = `${cfg.badge || "⚙️ Auto"}${suffix}`;
    btn.title = `${cfg.label_vi || ""} — ${data.specs ? `${data.specs.gpu_name} (${data.specs.vram_gb}GB) · ${data.specs.cpu_threads}T · ${data.specs.ram_gb}GB RAM` : ""}`;
    btn.style.borderColor = data.is_override_higher ? "#ef4444" : "";
  }

  async function fetchHwProfile() {
    const res = await fetch("/api/hardware/profile");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    currentHwData = await res.json();
    setTopbarBadge(currentHwData);
    return currentHwData;
  }

  async function saveHwProfile(mode) {
    const res = await fetch("/api/hardware/profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    currentHwData = await res.json();
    pendingOverrideMode = null;
    setTopbarBadge(currentHwData);
    renderHwDialog(currentHwData);
  }

  function renderHwDialog(data) {
    if (!data) return;
    const specsEl = $("hwDetectedSpecs");
    const listEl = $("hwTierList");
    const detailEl = $("hwActiveParams");
    const warnBox = $("hwOverrideWarnBox");
    const warnText = $("hwOverrideWarnText");
    if (!specsEl || !listEl || !detailEl) return;

    const s = data.specs || {};
    const recTier = (data.tiers || []).find((t) => t.id === data.recommended_tier);
    specsEl.innerHTML =
      `<div><b>Phần cứng nhận diện:</b> ${s.gpu_name || "CPU"} (${s.vram_gb || 0} GB VRAM) · ${s.cpu_threads || "?"} luồng CPU · ${s.ram_gb || "?"} GB RAM</div>` +
      `<div style="margin-top:4px;opacity:.85;"><b>Mức khuyến nghị an toàn (Mặc định):</b> ${recTier ? recTier.badge + " — " + recTier.label_vi : data.recommended_tier}</div>`;

    const modes = [
      {
        id: "auto",
        badge: "🤖 Mặc định – An toàn",
        label_vi: `Tự theo cấu hình máy (${recTier ? recTier.label_vi : data.recommended_tier})`,
        target_vi: "Tự động chọn nấc tiệm cận nhanh nhất mà máy gánh an toàn (khuyên dùng cho Người & AI Agent).",
      },
      ...(data.tiers || []),
    ];

    listEl.innerHTML = "";
    modes.forEach((m) => {
      const isSelected = data.selected_mode === m.id;
      const isHigher =
        m.id !== "auto" &&
        TIER_RANK[m.id] > TIER_RANK[data.recommended_tier];
      const card = document.createElement("button");
      card.type = "button";
      card.className = "btn";
      card.style.cssText =
        "display:flex;flex-direction:column;align-items:flex-start;text-align:left;padding:9px 12px;width:100%;gap:3px;border:1px solid " +
        (isSelected ? "#38bdf8" : "rgba(148,163,184,0.28)") +
        ";background:" +
        (isSelected ? "rgba(56,189,248,0.14)" : "rgba(15,23,42,0.45)") +
        ";border-radius:8px;cursor:pointer;";
      card.innerHTML =
        `<div style="display:flex;justify-content:space-between;width:100%;font-weight:600;font-size:13px;">` +
        `<span>${m.badge} · ${m.label_vi}</span>` +
        `<span>${isSelected ? "✓ Đang dùng" : isHigher ? "⚠️ Vượt mức máy" : ""}</span>` +
        `</div>` +
        `<div style="font-size:11.5px;opacity:.8;">${m.target_vi || ""}</div>`;

      card.addEventListener("click", () => {
        if (isHigher) {
          pendingOverrideMode = m.id;
          if (warnBox && warnText) {
            warnText.textContent =
              `Cảnh báo: Máy của bạn ở mức khuyến nghị [${recTier ? recTier.label_vi : data.recommended_tier}]. ` +
              `Ép lên [${m.label_vi}] có thể gây nóng máy, giật lag hoặc đứng/treo máy khi OCR / xuất video — bạn tự chịu trách nhiệm nếu tiếp tục.`;
            warnBox.hidden = false;
          }
        } else {
          if (warnBox) warnBox.hidden = true;
          saveHwProfile(m.id).catch((e) => alert("Lỗi lưu cấu hình phần cứng: " + e.message));
        }
      });
      listEl.appendChild(card);
    });

    const c = data.config || {};
    detailEl.innerHTML =
      `<b>Thông số đang áp dụng (${c.label_vi || data.effective_tier}):</b> ` +
      `Render <b>${c.render_workers}</b> luồng (${c.ffmpeg_threads === 0 ? "full CPU" : c.ffmpeg_threads + " threads/worker"}) · ` +
      `OCR GPU: <b>${c.ocr_allow_gpu ? "Bật" : "CPU"}</b> (batch <b>${c.ocr_batch_size}</b>, ${c.ocr_fps}fps, ${c.ocr_chunk_workers} chunk) · ` +
      `PCM: <b>${c.pcm_workers}</b> luồng · Chế độ xuất mặc định: <b>${c.default_quality_mode}</b> · Ưu tiên OS: <b>${c.process_priority}</b>`;

    if (warnBox && !pendingOverrideMode) {
      if (data.is_override_higher && data.warning_vi) {
        warnText.textContent = data.warning_vi;
        warnBox.hidden = false;
        const confirmBtn = $("btnConfirmHwOverride");
        if (confirmBtn) confirmBtn.hidden = true;
      } else {
        warnBox.hidden = true;
      }
    } else if (warnBox && pendingOverrideMode) {
      const confirmBtn = $("btnConfirmHwOverride");
      if (confirmBtn) confirmBtn.hidden = false;
    }
  }

  const STEP_BUTTON_MAP = {
    import_video: "btnOpenBiliModal",
    extract_srt: "btnFastCapCutSTT",
    glossary_names: "btnOpenNameReview",
    translate_ai: "btnTranslateGemini",
    tts_dubbing: "btnBatchTTS",
    preview_export: "btnOpenExportModal",
  };

  async function openGuidelineDialog() {
    const dlg = $("guidelineDialog");
    if (!dlg) return;
    const pid = activeProjectId();
    const url = pid ? `/api/guideline?project_id=${encodeURIComponent(pid)}` : "/api/guideline";
    const res = await fetch(url);
    const data = await res.json();

    const ruleEl = $("guidelineAiRule");
    const hwEl = $("guidelineHwSummary");
    const listEl = $("guidelineStepList");
    const runBtn = $("btnRunNextGuidelineStep");

    if (ruleEl) ruleEl.textContent = data.rule_for_ai || "";
    if (hwEl && data.hardware_profile) {
      const hp = data.hardware_profile;
      hwEl.textContent = `Cấu hình phần cứng hiện tại: ${hp.badge} (${hp.label_vi}) · Chế độ: ${hp.selected_mode}`;
    }

    if (listEl) {
      listEl.innerHTML = "";
      (data.steps || []).forEach((s) => {
        const isNext = data.next_step && data.next_step.id === s.id;
        const row = document.createElement("div");
        row.style.cssText =
          "display:flex;align-items:flex-start;justify-content:space-between;gap:10px;padding:8px 10px;border-radius:8px;border:1px solid " +
          (isNext ? "#38bdf8" : "rgba(148,163,184,0.22)") +
          ";background:" +
          (isNext ? "rgba(56,189,248,0.12)" : "rgba(15,23,42,0.35)") +
          ";";
        row.innerHTML =
          `<div style="min-width:0;">` +
          `<div style="font-weight:600;font-size:13px;">${s.done ? "✅" : isNext ? "👉" : "⬜"} Bước ${s.step}: ${s.title_vi}</div>` +
          `<div style="font-size:12px;opacity:.85;margin-top:2px;">${s.ui_action}</div>` +
          `<div style="font-size:11px;font-family:monospace;opacity:.65;margin-top:2px;">API: ${(s.api || []).join(" · ")}</div>` +
          `</div>`;
        listEl.appendChild(row);
      });
    }

    if (runBtn) {
      const next = data.next_step;
      const targetBtnId = next ? STEP_BUTTON_MAP[next.id] : null;
      if (next && targetBtnId) {
        runBtn.disabled = false;
        runBtn.textContent = `▶ Chạy Bước ${next.step}: ${next.title_vi}`;
        runBtn.onclick = () => {
          dlg.close();
          const target = $(targetBtnId);
          if (target) target.click();
        };
      } else {
        runBtn.disabled = true;
        runBtn.textContent = "✓ Dự án đã hoàn tất toàn bộ 6 bước";
        runBtn.onclick = null;
      }
    }

    if (typeof dlg.showModal === "function") dlg.showModal();
  }

  function init() {
    fetchHwProfile().catch(() => {});

    const btnHw = $("btnOpenHwProfile");
    if (btnHw) {
      btnHw.addEventListener("click", async () => {
        const dlg = $("hwProfileDialog");
        if (!dlg) return;
        pendingOverrideMode = null;
        try {
          const data = await fetchHwProfile();
          renderHwDialog(data);
        } catch (e) {
          alert("Không đọc được cấu hình phần cứng: " + e.message);
          return;
        }
        if (typeof dlg.showModal === "function") dlg.showModal();
      });
    }

    const btnConfirmOverride = $("btnConfirmHwOverride");
    if (btnConfirmOverride) {
      btnConfirmOverride.addEventListener("click", () => {
        if (pendingOverrideMode) {
          saveHwProfile(pendingOverrideMode).catch((e) => alert("Lỗi lưu cấu hình: " + e.message));
        }
      });
    }

    const btnCancelOverride = $("btnCancelHwOverride");
    if (btnCancelOverride) {
      btnCancelOverride.addEventListener("click", () => {
        pendingOverrideMode = null;
        const warnBox = $("hwOverrideWarnBox");
        if (warnBox) warnBox.hidden = true;
      });
    }

    const btnGuide = $("btnOpenGuideline");
    if (btnGuide) {
      btnGuide.addEventListener("click", () => {
        openGuidelineDialog().catch((e) => alert("Không tải được Guideline A-Z: " + e.message));
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
