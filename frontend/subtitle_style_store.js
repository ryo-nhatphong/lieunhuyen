// @ts-check
/**
 * @typedef {"left"|"center"|"right"} TextAlignMode
 * @typedef {"none"|"uppercase"} TextTransformMode
 * @typedef {"normal"|"bold"} FontWeightMode
 * @typedef {"vi"|"bilingual"|"zh"|"hidden"} DisplayMode
 * @typedef {"global"|"cue"} EditScopeMode
 *
 * @typedef {Object} SubtitleStyle
 * @property {DisplayMode} displayMode
 * @property {string} fontFamily
 * @property {number} fontSize          // % of video height (1.5 - 12.0)
 * @property {FontWeightMode} fontWeight
 * @property {boolean} italic
 * @property {boolean} underline
 * @property {TextTransformMode} textTransform
 * @property {number} letterSpacing     // px (-2 to 12)
 * @property {number} lineHeight        // multiplier (0.9 to 2.0)
 * @property {TextAlignMode} textAlign
 * @property {string} color             // Hex #RRGGBB
 * @property {string} secondaryColor    // Hex #RRGGBB for bilingual secondary line
 * @property {number} opacity           // 0 - 100
 * @property {boolean} strokeEnabled
 * @property {string} strokeColor       // Hex #RRGGBB
 * @property {number} strokeWidth       // px (0 - 16)
 * @property {boolean} bgEnabled
 * @property {string} bgColor           // Hex #RRGGBB
 * @property {number} bgOpacity         // 0 - 100
 * @property {number} bgPaddingX        // px (0 - 48)
 * @property {number} bgPaddingY        // px (0 - 32)
 * @property {number} bgBorderRadius    // px (0 - 32)
 * @property {boolean} shadowEnabled
 * @property {string} shadowColor       // Hex #RRGGBB
 * @property {number} shadowOpacity     // 0 - 100
 * @property {number} shadowBlur        // px (0 - 24)
 * @property {number} shadowOffsetX     // px (-16 to 16)
 * @property {number} shadowOffsetY     // px (-16 to 16)
 * @property {number} posX              // % (0 - 100)
 * @property {number} posY              // % (0 - 100)
 * @property {number} scale             // 0.5 - 2.0
 */

(() => {
  /** @type {SubtitleStyle} */
  const DEFAULT_SUBTITLE_STYLE = Object.freeze({
    displayMode: "vi",
    fontFamily: "Segoe UI",
    fontSize: 4.1,
    fontWeight: "bold",
    italic: false,
    underline: false,
    textTransform: "none",
    letterSpacing: 4,
    lineHeight: 1.3,
    textAlign: "center",
    color: "#FFFFFF",
    secondaryColor: "#FFD54F",
    opacity: 100,
    strokeEnabled: true,
    strokeColor: "#000000",
    strokeWidth: 3,
    bgEnabled: false,
    bgColor: "#090D16",
    bgOpacity: 0,
    bgPaddingX: 42,
    bgPaddingY: 3,
    bgBorderRadius: 4,
    shadowEnabled: true,
    shadowColor: "#000000",
    shadowOpacity: 66,
    shadowBlur: 11,
    shadowOffsetX: 2,
    shadowOffsetY: 2,
    posX: 50,
    posY: 87,
    scale: 1.0,
  });

  /** @type {Array<{id: string, name: string, previewBg: string, patch: Partial<SubtitleStyle>}>} */
  const SUBTITLE_STYLE_PRESETS = [
    {
      id: "default_clean",
      name: "Default Clean",
      previewBg: "#111827",
      patch: {
        fontFamily: "Segoe UI",
        fontSize: 4.5,
        fontWeight: "bold",
        italic: false,
        color: "#FFFFFF",
        opacity: 100,
        strokeEnabled: true,
        strokeColor: "#000000",
        strokeWidth: 4,
        bgEnabled: false,
        bgOpacity: 0,
        shadowEnabled: true,
        shadowColor: "#000000",
        shadowOpacity: 75,
        shadowBlur: 5,
        shadowOffsetX: 2,
        shadowOffsetY: 2,
      },
    },
    {
      id: "capcut_yellow_bold",
      name: "CapCut Yellow Bold",
      previewBg: "#1f2937",
      patch: {
        fontFamily: "Arial",
        fontSize: 5.0,
        fontWeight: "bold",
        italic: false,
        textTransform: "uppercase",
        color: "#FFE135",
        opacity: 100,
        strokeEnabled: true,
        strokeColor: "#000000",
        strokeWidth: 6,
        bgEnabled: false,
        bgOpacity: 0,
        shadowEnabled: true,
        shadowColor: "#000000",
        shadowOpacity: 85,
        shadowBlur: 4,
        shadowOffsetX: 2,
        shadowOffsetY: 3,
      },
    },
    {
      id: "black_rounded_box",
      name: "Black Rounded Box",
      previewBg: "#0f172a",
      patch: {
        fontFamily: "Segoe UI",
        fontSize: 4.4,
        fontWeight: "bold",
        italic: false,
        textTransform: "none",
        color: "#FFFFFF",
        opacity: 100,
        strokeEnabled: false,
        strokeWidth: 0,
        bgEnabled: true,
        bgColor: "#05070D",
        bgOpacity: 82,
        bgPaddingX: 18,
        bgPaddingY: 9,
        bgBorderRadius: 12,
        shadowEnabled: false,
      },
    },
    {
      id: "neon_glow",
      name: "Neon Glow",
      previewBg: "#0b1120",
      patch: {
        fontFamily: "Verdana",
        fontSize: 4.8,
        fontWeight: "bold",
        italic: true,
        color: "#E0F2FE",
        opacity: 100,
        strokeEnabled: true,
        strokeColor: "#0284C7",
        strokeWidth: 3,
        bgEnabled: false,
        bgOpacity: 0,
        shadowEnabled: true,
        shadowColor: "#38BDF8",
        shadowOpacity: 95,
        shadowBlur: 14,
        shadowOffsetX: 0,
        shadowOffsetY: 0,
      },
    },
    {
      id: "cinematic_minimal",
      name: "Cinematic Minimal",
      previewBg: "#18181b",
      patch: {
        fontFamily: "Times New Roman",
        fontSize: 4.1,
        fontWeight: "normal",
        italic: false,
        letterSpacing: 1.2,
        color: "#F8FAFC",
        opacity: 96,
        strokeEnabled: true,
        strokeColor: "#0F172A",
        strokeWidth: 2,
        bgEnabled: false,
        bgOpacity: 0,
        shadowEnabled: true,
        shadowColor: "#000000",
        shadowOpacity: 70,
        shadowBlur: 6,
        shadowOffsetX: 1,
        shadowOffsetY: 2,
      },
    },
  ];

  const FONT_OPTIONS = [
    { value: "Segoe UI", label: "Segoe UI (Chuẩn Việt)" },
    { value: "Arial", label: "Arial" },
    { value: "Tahoma", label: "Tahoma" },
    { value: "Verdana", label: "Verdana" },
    { value: "Trebuchet MS", label: "Trebuchet MS" },
    { value: "Times New Roman", label: "Times New Roman" },
    { value: "Impact", label: "Impact" },
    { value: "Roboto", label: "Roboto" },
  ];

  /**
   * Normalize legacy or partial style objects into a full SubtitleStyle.
   * @param {Record<string, any> | null | undefined} raw
   * @returns {SubtitleStyle}
   */
  function normalizeStyle(raw) {
    const src = raw || {};
    let fontSizePct = DEFAULT_SUBTITLE_STYLE.fontSize;
    if (typeof src.fontSize === "number") {
      fontSizePct = src.fontSize;
    } else if (typeof src.font_size === "number") {
      fontSizePct = src.font_size > 15 ? Number(((src.font_size / 1080) * 100).toFixed(1)) : src.font_size;
    }

    const bgOpacityVal =
      typeof src.bgOpacity === "number"
        ? src.bgOpacity
        : typeof src.bg_opacity === "number"
        ? Math.round(src.bg_opacity * 100)
        : DEFAULT_SUBTITLE_STYLE.bgOpacity;

    const shadowOpacityVal =
      typeof src.shadowOpacity === "number"
        ? src.shadowOpacity
        : typeof src.shadow_opacity === "number"
        ? Math.round(src.shadow_opacity * 100)
        : DEFAULT_SUBTITLE_STYLE.shadowOpacity;

    const strokeW =
      typeof src.strokeWidth === "number"
        ? src.strokeWidth
        : typeof src.stroke_width === "number"
        ? src.stroke_width
        : DEFAULT_SUBTITLE_STYLE.strokeWidth;

    return {
      displayMode: src.displayMode || src.display_mode || DEFAULT_SUBTITLE_STYLE.displayMode,
      fontFamily: src.fontFamily || src.font_family || DEFAULT_SUBTITLE_STYLE.fontFamily,
      fontSize: Math.max(1.5, Math.min(12, Number(fontSizePct) || DEFAULT_SUBTITLE_STYLE.fontSize)),
      fontWeight: src.fontWeight || DEFAULT_SUBTITLE_STYLE.fontWeight,
      italic: Boolean(src.italic),
      underline: Boolean(src.underline),
      textTransform: src.textTransform || DEFAULT_SUBTITLE_STYLE.textTransform,
      letterSpacing: typeof src.letterSpacing === "number" ? src.letterSpacing : DEFAULT_SUBTITLE_STYLE.letterSpacing,
      lineHeight: typeof src.lineHeight === "number" ? src.lineHeight : DEFAULT_SUBTITLE_STYLE.lineHeight,
      textAlign: src.textAlign || DEFAULT_SUBTITLE_STYLE.textAlign,
      color: src.color || src.text_color || DEFAULT_SUBTITLE_STYLE.color,
      secondaryColor: src.secondaryColor || src.secondary_color || DEFAULT_SUBTITLE_STYLE.secondaryColor,
      opacity: typeof src.opacity === "number" ? src.opacity : DEFAULT_SUBTITLE_STYLE.opacity,
      strokeEnabled: typeof src.strokeEnabled === "boolean" ? src.strokeEnabled : strokeW > 0,
      strokeColor: src.strokeColor || src.stroke_color || DEFAULT_SUBTITLE_STYLE.strokeColor,
      strokeWidth: strokeW,
      bgEnabled: typeof src.bgEnabled === "boolean" ? src.bgEnabled : bgOpacityVal > 0,
      bgColor: src.bgColor || src.bg_color || DEFAULT_SUBTITLE_STYLE.bgColor,
      bgOpacity: bgOpacityVal,
      bgPaddingX: typeof src.bgPaddingX === "number" ? src.bgPaddingX : DEFAULT_SUBTITLE_STYLE.bgPaddingX,
      bgPaddingY: typeof src.bgPaddingY === "number" ? src.bgPaddingY : DEFAULT_SUBTITLE_STYLE.bgPaddingY,
      bgBorderRadius: typeof src.bgBorderRadius === "number" ? src.bgBorderRadius : DEFAULT_SUBTITLE_STYLE.bgBorderRadius,
      shadowEnabled: typeof src.shadowEnabled === "boolean" ? src.shadowEnabled : shadowOpacityVal > 0,
      shadowColor: src.shadowColor || DEFAULT_SUBTITLE_STYLE.shadowColor,
      shadowOpacity: shadowOpacityVal,
      shadowBlur: typeof src.shadowBlur === "number" ? src.shadowBlur : DEFAULT_SUBTITLE_STYLE.shadowBlur,
      shadowOffsetX: typeof src.shadowOffsetX === "number" ? src.shadowOffsetX : DEFAULT_SUBTITLE_STYLE.shadowOffsetX,
      shadowOffsetY: typeof src.shadowOffsetY === "number" ? src.shadowOffsetY : DEFAULT_SUBTITLE_STYLE.shadowOffsetY,
      posX: typeof src.posX === "number" ? src.posX : typeof src.pos_x_pct === "number" ? src.pos_x_pct : DEFAULT_SUBTITLE_STYLE.posX,
      posY: typeof src.posY === "number" ? src.posY : typeof src.pos_y_pct === "number" ? src.pos_y_pct : DEFAULT_SUBTITLE_STYLE.posY,
      scale: typeof src.scale === "number" ? src.scale : DEFAULT_SUBTITLE_STYLE.scale,
    };
  }

  /**
   * Convert SubtitleStyle to backend-compatible project.subtitle_style dict
   * (preserving both camelCase v2 fields and legacy snake_case keys).
   * @param {SubtitleStyle} st
   * @returns {Record<string, any>}
   */
  function toBackendDict(st) {
    return {
      ...st,
      display_mode: st.displayMode,
      font_family: st.fontFamily,
      font_size: Math.round((st.fontSize / 100) * 1080),
      text_color: st.color,
      secondary_color: st.secondaryColor,
      stroke_color: st.strokeColor,
      stroke_width: st.strokeEnabled ? st.strokeWidth : 0,
      shadow_opacity: st.shadowEnabled ? Number((st.shadowOpacity / 100).toFixed(2)) : 0,
      bg_color: st.bgColor,
      bg_opacity: st.bgEnabled ? Number((st.bgOpacity / 100).toFixed(2)) : 0,
      pos_x_pct: st.posX,
      pos_y_pct: st.posY,
    };
  }

  class SubtitleStyleStore {
    constructor() {
      /** @type {SubtitleStyle} */
      this.globalStyle = normalizeStyle(DEFAULT_SUBTITLE_STYLE);
      /** @type {EditScopeMode} */
      this.editScope = "global";
      /** @type {string | null} */
      this.activeCueId = null;
      /** @type {string | null} */
      this.activePresetId = null;
      /** @type {Set<Function>} */
      this._listeners = new Set();
      /** @type {(() => any) | null} */
      this._getProject = null;
      /** @type {(() => void) | null} */
      this._onPersist = null;
    }

    /**
     * Bind store to host app project state & persistence callback.
     * @param {() => any} getProjectFn
     * @param {() => void} onPersistFn
     */
    bindProjectAccessors(getProjectFn, onPersistFn) {
      this._getProject = getProjectFn;
      this._onPersist = onPersistFn;
    }

    /** @param {Function} fn */
    subscribe(fn) {
      this._listeners.add(fn);
      return () => this._listeners.delete(fn);
    }

    _emit() {
      this._listeners.forEach((fn) => {
        try {
          fn(this.getEffectiveStyle());
        } catch (err) {
          console.error("[subtitleStyleStore listener error]", err);
        }
      });
    }

    /** @param {any} project @param {string | null} [selectedCueId] */
    loadFromProject(project, selectedCueId = null) {
      this.globalStyle = normalizeStyle(project ? project.subtitle_style : null);
      this.activeCueId = selectedCueId;
      this.activePresetId = null;
      this._emit();
    }

    /** @param {string | null} cueId */
    setActiveCueId(cueId) {
      this.activeCueId = cueId;
      this._emit();
    }

    /** @param {EditScopeMode} scope */
    setEditScope(scope) {
      this.editScope = scope === "cue" ? "cue" : "global";
      this._emit();
    }

    /** @returns {any | null} */
    getActiveCue() {
      const proj = this._getProject ? this._getProject() : null;
      if (!proj || !Array.isArray(proj.cues) || !this.activeCueId) return null;
      return proj.cues.find((c) => c.id === this.activeCueId) || null;
    }

    /**
     * Compute effective style for either a given cue or the active cue/global.
     * @param {any | null} [cue]
     * @returns {SubtitleStyle}
     */
    getEffectiveStyle(cue = undefined) {
      const targetCue = cue === undefined ? this.getActiveCue() : cue;
      if (targetCue && targetCue.style_override && typeof targetCue.style_override === "object") {
        return normalizeStyle({ ...this.globalStyle, ...targetCue.style_override });
      }
      return { ...this.globalStyle };
    }

    /**
     * Return the style currently being edited in the Style Panel:
     * globalStyle when editScope === "global", or active cue's effective style when "cue".
     * @returns {SubtitleStyle}
     */
    getEditingStyle() {
      if (this.editScope === "global") {
        return { ...this.globalStyle };
      }
      return this.getEffectiveStyle();
    }

    /**
     * Update one or more properties on either globalStyle or active cue override.
     * @param {Partial<SubtitleStyle>} patch
     * @param {{persist?: boolean, clearPreset?: boolean}} [opts]
     */
    updateStyle(patch, opts = {}) {
      const { persist = true, clearPreset = true } = opts;
      if (typeof window.pushUndoSnapshotForGesture === "function") {
        window.pushUndoSnapshotForGesture("sub-style");
      }
      if (clearPreset) this.activePresetId = null;

      const proj = this._getProject ? this._getProject() : null;
      const cue = this.getActiveCue();

      if (this.editScope === "cue" && cue) {
        cue.style_override = { ...(cue.style_override || {}), ...patch };
      } else {
        this.globalStyle = normalizeStyle({ ...this.globalStyle, ...patch });
        if (proj) {
          proj.subtitle_style = toBackendDict(this.globalStyle);
        }
      }

      this._emit();
      if (persist && this._onPersist) this._onPersist();
    }

    /** @param {keyof SubtitleStyle} key */
    resetProperty(key) {
      this.updateStyle({ [key]: DEFAULT_SUBTITLE_STYLE[key] });
    }

    /** @param {string} presetId */
    applyPreset(presetId) {
      const preset = SUBTITLE_STYLE_PRESETS.find((p) => p.id === presetId);
      if (!preset) return;
      this.activePresetId = preset.id;
      this.updateStyle({ ...preset.patch }, { clearPreset: false });
    }

    /**
     * Apply the currently effective style to ALL cues (clearing per-cue overrides).
     */
    applyToAll() {
      if (typeof window.pushUndoSnapshot === "function") {
        window.pushUndoSnapshot();
      }
      const effective = this.getEffectiveStyle();
      this.globalStyle = normalizeStyle(effective);
      const proj = this._getProject ? this._getProject() : null;
      if (proj) {
        proj.subtitle_style = toBackendDict(this.globalStyle);
        if (Array.isArray(proj.cues)) {
          proj.cues.forEach((c) => {
            if (c.style_override) delete c.style_override;
          });
        }
      }
      this.editScope = "global";
      this._emit();
      if (this._onPersist) this._onPersist();
    }

    /** Clear per-cue override for active cue so it inherits globalStyle. */
    clearActiveCueOverride() {
      const cue = this.getActiveCue();
      if (cue && cue.style_override) {
        if (typeof window.pushUndoSnapshot === "function") {
          window.pushUndoSnapshot();
        }
        delete cue.style_override;
        this._emit();
        if (this._onPersist) this._onPersist();
      }
    }
  }

  window.CineWeaveSubtitle = {
    DEFAULT_SUBTITLE_STYLE,
    SUBTITLE_STYLE_PRESETS,
    FONT_OPTIONS,
    normalizeStyle,
    toBackendDict,
    store: new SubtitleStyleStore(),
  };
})();
