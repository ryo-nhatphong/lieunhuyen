// @ts-check
(() => {
  const {
    DEFAULT_SUBTITLE_STYLE,
    FONT_OPTIONS,
  } = window.CineWeaveSubtitle;

  /**
   * @typedef {import("./subtitle_style_store.js").SubtitleStyle} SubtitleStyle
   */

  class SubtitleStylePanel {
    /**
     * @param {HTMLElement} mountEl
     * @param {any} store
     */
    constructor(mountEl, store) {
      this.mountEl = mountEl;
      this.store = store;
      /** @type {Record<string, boolean>} */
      this.collapsedGroups = {
        text: false,
        strokeShadow: false,
        background: true,
        transform: true,
      };
      /** @type {Map<string, { type: string, inputs: HTMLElement[] }>} */
      this._bindings = new Map();
      this._buildDOM();
      this._unsub = this.store.subscribe(() => this.syncFromStore());
      this._unsubLang = window.CineI18n?.onChange(() => {
        this._buildDOM();
        this.syncFromStore();
      });
      this.syncFromStore();
    }

    destroy() {
      if (this._unsub) this._unsub();
      if (this._unsubLang) this._unsubLang();
    }

    _buildDOM() {
      this.mountEl.innerHTML = "";
      this._bindings.clear();

      const root = document.createElement("div");
      root.className = "sub-customizer-root";

      // 1. Scope Bar (Global vs Active Cue + Apply to All)
      const scopeBar = document.createElement("div");
      scopeBar.className = "sub-scope-bar";

      const scopeTabs = document.createElement("div");
      scopeTabs.className = "sub-scope-tabs";

      const T = (k) => (window.t ? window.t(k) : k);
      this._btnScopeGlobal = document.createElement("button");
      this._btnScopeGlobal.type = "button";
      this._btnScopeGlobal.className = "sub-scope-btn";
      this._btnScopeGlobal.textContent = T("sp.all");
      this._btnScopeGlobal.addEventListener("click", () => this.store.setEditScope("global"));

      this._btnScopeCue = document.createElement("button");
      this._btnScopeCue.type = "button";
      this._btnScopeCue.className = "sub-scope-btn";
      this._btnScopeCue.textContent = T("sp.current");
      this._btnScopeCue.addEventListener("click", () => this.store.setEditScope("cue"));

      scopeTabs.append(this._btnScopeGlobal, this._btnScopeCue);

      const rightScopeActions = document.createElement("div");
      rightScopeActions.style.display = "inline-flex";
      rightScopeActions.style.gap = "4px";
      rightScopeActions.style.alignItems = "center";

      this._btnClearOverride = document.createElement("button");
      this._btnClearOverride.type = "button";
      this._btnClearOverride.className = "sub-reset-btn";
      this._btnClearOverride.title = window.t ? window.t("ssp.clearCueTitle") : "Clear this cue's custom style";
      this._btnClearOverride.textContent = window.t ? window.t("ssp.clearCue") : "↺ Cue";
      this._btnClearOverride.style.display = "none";
      this._btnClearOverride.addEventListener("click", () => this.store.clearActiveCueOverride());

      this._btnApplyAll = document.createElement("button");
      this._btnApplyAll.type = "button";
      this._btnApplyAll.className = "sub-apply-all-btn";
      this._btnApplyAll.textContent = T("sp.applyAll");
      this._btnApplyAll.addEventListener("click", () => this.store.applyToAll());

      rightScopeActions.append(this._btnClearOverride, this._btnApplyAll);
      scopeBar.append(scopeTabs, rightScopeActions);
      root.appendChild(scopeBar);

      // 2. Display Mode
      const displayGroup = document.createElement("div");
      displayGroup.className = "sub-acc-group";
      const displayHeader = document.createElement("div");
      displayHeader.className = "sub-acc-header";
      displayHeader.style.cursor = "default";
      displayHeader.innerHTML = `<span>${T("sp.display")}</span>`;
      const displayBody = document.createElement("div");
      displayBody.className = "sub-acc-body";

      displayBody.appendChild(
        this._makeSelectRow("displayMode", T("sp.mode"), [
          { value: "vi", label: T("st.langVi") },
          { value: "bilingual", label: T("st.langBi") },
          { value: "zh", label: T("st.langZh") },
          { value: "hidden", label: T("sp.hidden") },
        ])
      );
      displayGroup.append(displayHeader, displayBody);
      root.appendChild(displayGroup);

      // 3. Collapsible Group: Text
      root.appendChild(
        this._makeAccordion("text", T("sp.text"), [
          this._makeSelectRow("fontFamily", T("sp.font"), FONT_OPTIONS),
          this._makeSliderRow("fontSize", T("sp.size"), 1.5, 12.0, 0.1),
          this._makeFormatButtonsRow(),
          this._makeAlignRow(),
          this._makeColorRow("color", T("sp.color")),
          this._makeColorRow("secondaryColor", T("sp.secondaryColor")),
          this._makeSliderRow("opacity", T("sp.opacity"), 0, 100, 1),
          this._makeSliderRow("letterSpacing", T("sp.letterSpacing"), -2, 12, 0.5),
          this._makeSliderRow("lineHeight", T("sp.lineHeight"), 0.9, 2.0, 0.05),
        ])
      );

      // 4. Collapsible Group: Stroke & Shadow
      root.appendChild(
        this._makeAccordion("strokeShadow", T("sp.strokeShadow"), [
          this._makeToggleRow("strokeEnabled", T("sp.stroke")),
          this._makeColorRow("strokeColor", T("sp.strokeColor")),
          this._makeSliderRow("strokeWidth", T("sp.strokeWidth"), 0, 16, 0.5),
          this._makeToggleRow("shadowEnabled", T("sp.shadow")),
          this._makeColorRow("shadowColor", T("sp.shadowColor")),
          this._makeSliderRow("shadowOpacity", T("sp.opacity"), 0, 100, 1),
          this._makeSliderRow("shadowBlur", T("sp.shadowBlur"), 0, 24, 1),
          this._makeSliderRow("shadowOffsetX", T("sp.offsetX"), -16, 16, 1),
          this._makeSliderRow("shadowOffsetY", T("sp.offsetY"), -16, 16, 1),
        ])
      );

      // 5. Collapsible Group: Background
      root.appendChild(
        this._makeAccordion("background", T("sp.background"), [
          this._makeToggleRow("bgEnabled", T("sp.bgEnable")),
          this._makeColorRow("bgColor", T("sp.color")),
          this._makeSliderRow("bgOpacity", T("sp.opacity"), 0, 100, 1),
          this._makeSliderRow("bgPaddingX", T("sp.padX"), 0, 48, 1),
          this._makeSliderRow("bgPaddingY", T("sp.padY"), 0, 32, 1),
          this._makeSliderRow("bgBorderRadius", T("sp.radius"), 0, 32, 1),
        ])
      );

      // 6. Collapsible Group: Transform
      root.appendChild(
        this._makeAccordion("transform", T("sp.position"), [
          this._makeSliderRow("posX", "X (%)", 0, 100, 0.5),
          this._makeSliderRow("posY", "Y (%)", 0, 100, 0.5),
          this._makeSliderRow("scale", T("sp.scale"), 0.5, 2.0, 0.05),
        ])
      );

      this.mountEl.appendChild(root);
    }

    /**
     * @param {string} id
     * @param {string} title
     * @param {HTMLElement[]} children
     */
    _makeAccordion(id, title, children) {
      const group = document.createElement("div");
      group.className = "sub-acc-group" + (this.collapsedGroups[id] ? " collapsed" : "");

      const header = document.createElement("button");
      header.type = "button";
      header.className = "sub-acc-header";
      const arrow = document.createElement("span");
      arrow.textContent = this.collapsedGroups[id] ? "▸" : "▾";
      const titleSpan = document.createElement("span");
      titleSpan.textContent = title;
      header.append(titleSpan, arrow);
      header.addEventListener("click", () => {
        this.collapsedGroups[id] = !this.collapsedGroups[id];
        group.classList.toggle("collapsed", this.collapsedGroups[id]);
        arrow.textContent = this.collapsedGroups[id] ? "▸" : "▾";
      });

      const body = document.createElement("div");
      body.className = "sub-acc-body";
      children.forEach((c) => body.appendChild(c));

      group.append(header, body);
      return group;
    }

    /**
     * @param {keyof SubtitleStyle} key
     * @param {string} label
     * @param {Array<{value: string, label: string}>} options
     */
    _makeSelectRow(key, label, options) {
      const row = document.createElement("div");
      row.className = "sub-ctrl-row";
      const lbl = document.createElement("span");
      lbl.className = "sub-ctrl-label";
      lbl.textContent = label;

      const select = document.createElement("select");
      select.style.flex = "1";
      for (const opt of options) {
        const o = document.createElement("option");
        o.value = opt.value;
        o.textContent = opt.label;
        select.appendChild(o);
      }
      select.addEventListener("change", () => {
        this.store.updateStyle({ [key]: select.value });
      });

      const resetBtn = this._makeResetBtn(key);
      row.append(lbl, select, resetBtn);
      this._bindings.set(key, { type: "select", inputs: [select] });
      return row;
    }

    /**
     * @param {keyof SubtitleStyle} key
     * @param {string} label
     * @param {number} min
     * @param {number} max
     * @param {number} step
     */
    _makeSliderRow(key, label, min, max, step) {
      const row = document.createElement("div");
      row.className = "sub-ctrl-row";
      const lbl = document.createElement("span");
      lbl.className = "sub-ctrl-label";
      lbl.textContent = label;

      const wrap = document.createElement("div");
      wrap.className = "sub-slider-wrap";

      const range = document.createElement("input");
      range.type = "range";
      range.min = String(min);
      range.max = String(max);
      range.step = String(step);

      const num = document.createElement("input");
      num.type = "number";
      num.className = "sub-num-input";
      num.min = String(min);
      num.max = String(max);
      num.step = String(step);

      range.addEventListener("input", () => {
        const val = parseFloat(range.value);
        num.value = String(val);
        this.store.updateStyle({ [key]: val }, { persist: false });
      });
      range.addEventListener("change", () => {
        this.store.updateStyle({ [key]: parseFloat(range.value) }, { persist: true });
      });

      num.addEventListener("change", () => {
        let val = parseFloat(num.value);
        if (!Number.isFinite(val)) val = Number(DEFAULT_SUBTITLE_STYLE[key]);
        val = Math.min(max, Math.max(min, val));
        this.store.updateStyle({ [key]: val }, { persist: true });
      });

      wrap.append(range, num);
      const resetBtn = this._makeResetBtn(key);
      row.append(lbl, wrap, resetBtn);
      this._bindings.set(key, { type: "number", inputs: [range, num] });
      return row;
    }

    /**
     * @param {keyof SubtitleStyle} key
     * @param {string} label
     */
    _makeColorRow(key, label) {
      const row = document.createElement("div");
      row.className = "sub-ctrl-row";
      const lbl = document.createElement("span");
      lbl.className = "sub-ctrl-label";
      lbl.textContent = label;

      const wrap = document.createElement("div");
      wrap.className = "sub-color-wrap";

      const picker = document.createElement("input");
      picker.type = "color";

      const hex = document.createElement("input");
      hex.type = "text";
      hex.className = "sub-hex-input";
      hex.maxLength = 7;

      picker.addEventListener("input", () => {
        const v = picker.value.toUpperCase();
        hex.value = v;
        this.store.updateStyle({ [key]: v }, { persist: false });
      });
      picker.addEventListener("change", () => {
        this.store.updateStyle({ [key]: picker.value.toUpperCase() }, { persist: true });
      });

      hex.addEventListener("change", () => {
        const raw = hex.value.trim();
        if (/^#?[0-9A-Fa-f]{6}$/.test(raw)) {
          const normalized = (raw.startsWith("#") ? raw : "#" + raw).toUpperCase();
          this.store.updateStyle({ [key]: normalized }, { persist: true });
        } else {
          this.syncFromStore();
        }
      });

      wrap.append(picker, hex);
      const resetBtn = this._makeResetBtn(key);
      row.append(lbl, wrap, resetBtn);
      this._bindings.set(key, { type: "color", inputs: [picker, hex] });
      return row;
    }

    /**
     * @param {keyof SubtitleStyle} key
     * @param {string} label
     */
    _makeToggleRow(key, label) {
      const row = document.createElement("div");
      row.className = "sub-ctrl-row";
      const lbl = document.createElement("label");
      lbl.className = "sub-ctrl-label";
      lbl.style.flex = "1";
      lbl.style.cursor = "pointer";
      lbl.textContent = label;

      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.id = `sub_toggle_${String(key)}`;
      lbl.htmlFor = chk.id;
      chk.addEventListener("change", () => {
        this.store.updateStyle({ [key]: chk.checked }, { persist: true });
      });

      const resetBtn = this._makeResetBtn(key);
      row.append(lbl, chk, resetBtn);
      this._bindings.set(key, { type: "checkbox", inputs: [chk] });
      return row;
    }

    _makeFormatButtonsRow() {
      const row = document.createElement("div");
      row.className = "sub-ctrl-row";
      const lbl = document.createElement("span");
      lbl.className = "sub-ctrl-label";
      lbl.textContent = window.t ? window.t("ssp.format") : "Format";

      const grp = document.createElement("div");
      grp.className = "sub-toggle-btn-group";

      const btnBold = document.createElement("button");
      btnBold.type = "button";
      btnBold.className = "sub-icon-btn";
      btnBold.textContent = "B";
      btnBold.title = window.t ? window.t("ssp.bold") : "Bold";
      btnBold.addEventListener("click", () => {
        const cur = this.store.getEditingStyle().fontWeight;
        this.store.updateStyle({ fontWeight: cur === "bold" ? "normal" : "bold" });
      });

      const btnItalic = document.createElement("button");
      btnItalic.type = "button";
      btnItalic.className = "sub-icon-btn";
      btnItalic.style.fontStyle = "italic";
      btnItalic.textContent = "I";
      btnItalic.title = window.t ? window.t("ssp.italic") : "Italic";
      btnItalic.addEventListener("click", () => {
        const cur = this.store.getEditingStyle().italic;
        this.store.updateStyle({ italic: !cur });
      });

      const btnUnderline = document.createElement("button");
      btnUnderline.type = "button";
      btnUnderline.className = "sub-icon-btn";
      btnUnderline.style.textDecoration = "underline";
      btnUnderline.textContent = "U";
      btnUnderline.title = window.t ? window.t("ssp.underline") : "Underline";
      btnUnderline.addEventListener("click", () => {
        const cur = this.store.getEditingStyle().underline;
        this.store.updateStyle({ underline: !cur });
      });

      const btnUpper = document.createElement("button");
      btnUpper.type = "button";
      btnUpper.className = "sub-icon-btn";
      btnUpper.textContent = "AA";
      btnUpper.title = window.t ? window.t("ssp.uppercase") : "Uppercase";
      btnUpper.addEventListener("click", () => {
        const cur = this.store.getEditingStyle().textTransform;
        this.store.updateStyle({ textTransform: cur === "uppercase" ? "none" : "uppercase" });
      });

      grp.append(btnBold, btnItalic, btnUnderline, btnUpper);
      row.append(lbl, grp);
      this._bindings.set("_format", {
        type: "format",
        inputs: [btnBold, btnItalic, btnUnderline, btnUpper],
      });
      return row;
    }

    _makeAlignRow() {
      const row = document.createElement("div");
      row.className = "sub-ctrl-row";
      const lbl = document.createElement("span");
      lbl.className = "sub-ctrl-label";
      lbl.textContent = window.t ? window.t("ssp.align") : "Align";

      const grp = document.createElement("div");
      grp.className = "sub-toggle-btn-group";
      const modes = [
        { val: "left", text: window.t ? window.t("ssp.left") : "Left" },
        { val: "center", text: window.t ? window.t("ssp.center") : "Center" },
        { val: "right", text: window.t ? window.t("ssp.right") : "Right" },
      ];
      /** @type {HTMLButtonElement[]} */
      const btns = [];
      for (const m of modes) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "sub-icon-btn";
        b.textContent = m.text;
        b.dataset.align = m.val;
        b.addEventListener("click", () => this.store.updateStyle({ textAlign: m.val }));
        grp.appendChild(b);
        btns.push(b);
      }

      const resetBtn = this._makeResetBtn("textAlign");
      row.append(lbl, grp, resetBtn);
      this._bindings.set("textAlign", { type: "align", inputs: btns });
      return row;
    }

    /** @param {keyof SubtitleStyle} key */
    _makeResetBtn(key) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sub-reset-btn";
      btn.textContent = "↺";
      const resetLbl = window.t ? window.t("ssp.resetDefault") : "Reset to default";
      btn.title = resetLbl;
      btn.setAttribute("aria-label", resetLbl + " " + String(key));
      btn.addEventListener("click", () => this.store.resetProperty(key));
      return btn;
    }

    syncFromStore() {
      const style = this.store.getEditingStyle();
      const activeCue = this.store.getActiveCue();
      const scope = this.store.editScope;

      this._btnScopeGlobal.classList.toggle("active", scope === "global");
      this._btnScopeCue.classList.toggle("active", scope === "cue");
      this._btnScopeCue.disabled = !activeCue;
      this._btnScopeCue.textContent = activeCue
        ? (window.t ? window.t("ssp.cueNum").replace("{n}", String(activeCue.index || "")) : `Cue #${activeCue.index || ""}`)
        : (window.t ? window.t("ssp.selectedCue") : "Selected cue");
      this._btnClearOverride.style.display =
        activeCue && activeCue.style_override ? "inline-flex" : "none";

      for (const [key, binding] of this._bindings.entries()) {
        if (binding.type === "select") {
          const sel = /** @type {HTMLSelectElement} */ (binding.inputs[0]);
          sel.value = String(style[key]);
        } else if (binding.type === "number") {
          const range = /** @type {HTMLInputElement} */ (binding.inputs[0]);
          const num = /** @type {HTMLInputElement} */ (binding.inputs[1]);
          const val = String(style[key]);
          if (document.activeElement !== range) range.value = val;
          if (document.activeElement !== num) num.value = val;
        } else if (binding.type === "color") {
          const picker = /** @type {HTMLInputElement} */ (binding.inputs[0]);
          const hex = /** @type {HTMLInputElement} */ (binding.inputs[1]);
          const val = String(style[key]).toUpperCase();
          if (document.activeElement !== picker) picker.value = val;
          if (document.activeElement !== hex) hex.value = val;
        } else if (binding.type === "checkbox") {
          const chk = /** @type {HTMLInputElement} */ (binding.inputs[0]);
          chk.checked = Boolean(style[key]);
        } else if (binding.type === "format") {
          const [b, i, u, up] = binding.inputs;
          b.classList.toggle("active", style.fontWeight === "bold");
          i.classList.toggle("active", Boolean(style.italic));
          u.classList.toggle("active", Boolean(style.underline));
          up.classList.toggle("active", style.textTransform === "uppercase");
        } else if (binding.type === "align") {
          for (const btn of binding.inputs) {
            btn.classList.toggle("active", btn.dataset.align === style.textAlign);
          }
        }
      }
    }
  }

  window.CineWeaveSubtitle.SubtitleStylePanel = SubtitleStylePanel;
})();
