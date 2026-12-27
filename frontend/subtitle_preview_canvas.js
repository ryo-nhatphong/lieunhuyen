// @ts-check
(() => {
  /**
   * @typedef {import("./subtitle_style_store.js").SubtitleStyle} SubtitleStyle
   */

  /**
   * Convert #RRGGBB + 0-100 opacity to rgba(...) string.
   * @param {string} hex
   * @param {number} opacityPct
   */
  function hexToRgba(hex, opacityPct) {
    const clean = (hex || "#000000").replace("#", "");
    const r = parseInt(clean.slice(0, 2) || "00", 16);
    const g = parseInt(clean.slice(2, 4) || "00", 16);
    const b = parseInt(clean.slice(4, 6) || "00", 16);
    const a = Math.max(0, Math.min(1, (Number(opacityPct) || 0) / 100));
    return `rgba(${r}, ${g}, ${b}, ${a})`;
  }

  class SubtitlePreviewCanvas {
    /**
     * @param {HTMLCanvasElement} canvasEl
     * @param {HTMLVideoElement} videoEl
     * @param {any} store
     * @param {() => any} getActiveCueFn
     */
    constructor(canvasEl, videoEl, store, getActiveCueFn) {
      this.canvas = canvasEl;
      this.ctx = canvasEl.getContext("2d");
      this.video = videoEl;
      this.store = store;
      this.getActiveCueFn = getActiveCueFn;

      this._dragging = false;
      this._dragStartClientX = 0;
      this._dragStartClientY = 0;
      this._dragStartPosX = 50;
      this._dragStartPosY = 84;
      this._snapXActive = false;
      this._snapYActive = false;
      /** @type {{x:number,y:number,w:number,h:number}|null} */
      this._lastHitBox = null;
      this._cw = 0;
      this._ch = 0;
      this._lastRenderKey = "";

      this._resizeObserver = new ResizeObserver(() => this._syncCanvasSize());
      this._resizeObserver.observe(this.canvas);
      window.addEventListener("resize", () => this._syncCanvasSize());

      this._bindPointerEvents();
      this._unsub = this.store.subscribe(() => this.render(true));
      this._syncCanvasSize();
    }

    destroy() {
      if (this._unsub) this._unsub();
      if (this._resizeObserver) this._resizeObserver.disconnect();
    }

    _syncCanvasSize() {
      const rect = this.canvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      this._cw = rect.width || 1;
      this._ch = rect.height || 1;
      const w = Math.max(1, Math.round(rect.width * dpr));
      const h = Math.max(1, Math.round(rect.height * dpr));
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w;
        this.canvas.height = h;
      }
      this.render(true);
    }

    /** Compute the actual rendered video rectangle in CSS/canvas-logical pixels. */
    _getVideoRect() {
      let cw = this._cw;
      let ch = this._ch;
      if (!cw || !ch) {
        const rect = this.canvas.getBoundingClientRect();
        cw = rect.width || 1;
        ch = rect.height || 1;
        this._cw = cw;
        this._ch = ch;
      }
      const vw = this.video && this.video.videoWidth ? this.video.videoWidth : 1920;
      const vh = this.video && this.video.videoHeight ? this.video.videoHeight : 1080;
      const videoAspect = vw / vh;
      const boxAspect = cw / ch;

      let rw = cw;
      let rh = ch;
      let rx = 0;
      let ry = 0;
      if (boxAspect > videoAspect) {
        rh = ch;
        rw = ch * videoAspect;
        rx = (cw - rw) / 2;
      } else {
        rw = cw;
        rh = cw / videoAspect;
        ry = (ch - rh) / 2;
      }
      return { x: rx, y: ry, w: rw, h: rh };
    }

    _bindPointerEvents() {
      const hitTarget = this.canvas.parentElement || this.canvas;
      hitTarget.addEventListener("mousedown", (e) => {
        if (!this._lastHitBox) return;
        const targetEl = /** @type {HTMLElement|null} */ (e.target);
        if (targetEl && targetEl.closest && targetEl.closest("#liveBlurOverlay")) return;
        const rect = this.canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        const b = this._lastHitBox;
        if (mx >= b.x - 10 && mx <= b.x + b.w + 10 && my >= b.y - 10 && my <= b.y + b.h + 10) {
          e.preventDefault();
          e.stopPropagation();
          const st = this.store.getEffectiveStyle();
          this._dragging = true;
          this._dragStartClientX = e.clientX;
          this._dragStartClientY = e.clientY;
          this._dragStartPosX = st.posX;
          this._dragStartPosY = st.posY;
          hitTarget.style.cursor = "grabbing";
        }
      });

      window.addEventListener("mousemove", (e) => {
        if (!this._dragging) {
          if (!this._lastHitBox) {
            hitTarget.style.cursor = "default";
            return;
          }
          const rect = this.canvas.getBoundingClientRect();
          const mx = e.clientX - rect.left;
          const my = e.clientY - rect.top;
          const b = this._lastHitBox;
          const inside =
            mx >= b.x - 10 && mx <= b.x + b.w + 10 && my >= b.y - 10 && my <= b.y + b.h + 10;
          hitTarget.style.cursor = inside ? "grab" : "default";
          return;
        }

        const vRect = this._getVideoRect();
        const dxPct = ((e.clientX - this._dragStartClientX) / Math.max(1, vRect.w)) * 100;
        const dyPct = ((e.clientY - this._dragStartClientY) / Math.max(1, vRect.h)) * 100;
        let nextX = Math.max(4, Math.min(96, this._dragStartPosX + dxPct));
        let nextY = Math.max(6, Math.min(95, this._dragStartPosY + dyPct));

        // Smart center-axis snap
        this._snapXActive = Math.abs(nextX - 50) <= 1.8;
        if (this._snapXActive) nextX = 50;
        this._snapYActive = Math.abs(nextY - 50) <= 1.8;
        if (this._snapYActive) nextY = 50;

        this.store.updateStyle(
          { posX: Number(nextX.toFixed(1)), posY: Number(nextY.toFixed(1)) },
          { persist: false }
        );
      });

      window.addEventListener("mouseup", () => {
        if (!this._dragging) return;
        this._dragging = false;
        this._snapXActive = false;
        this._snapYActive = false;
        hitTarget.style.cursor = "grab";
        const st = this.store.getEffectiveStyle();
        this.store.updateStyle({ posX: st.posX, posY: st.posY }, { persist: true });
        this.render(true);
      });
    }

    /**
     * Wrap a single string into lines fitting maxWidth.
     * @param {CanvasRenderingContext2D} ctx
     * @param {string} text
     * @param {number} maxWidth
     * @param {number} letterSpacingPx
     * @returns {string[]}
     */
    _wrapText(ctx, text, maxWidth, letterSpacingPx) {
      const paragraphs = String(text || "").normalize("NFC").split(/\r?\n/);
      /** @type {string[]} */
      const out = [];
      const pushLongToken = (token) => {
        let seg = "";
        for (const ch of token) {
          const cand = seg + ch;
          if (seg && this._measureText(ctx, cand, letterSpacingPx) > maxWidth) {
            out.push(seg);
            seg = ch;
          } else {
            seg = cand;
          }
        }
        return seg;
      };
      for (const para of paragraphs) {
        const words = para.trim().split(/\s+/).filter(Boolean);
        if (!words.length) continue;
        let line = "";
        for (const word of words) {
          const test = line ? line + " " + word : word;
          if (this._measureText(ctx, test, letterSpacingPx) <= maxWidth) {
            line = test;
          } else {
            if (line) out.push(line);
            if (this._measureText(ctx, word, letterSpacingPx) > maxWidth) {
              line = pushLongToken(word);
            } else {
              line = word;
            }
          }
        }
        if (line) out.push(line);
      }
      return out;
    }

    /**
     * @param {CanvasRenderingContext2D} ctx
     * @param {string} text
     * @param {number} letterSpacingPx
     */
    _measureText(ctx, text, letterSpacingPx) {
      const base = ctx.measureText(text).width;
      if (!letterSpacingPx || text.length <= 1) return base;
      return base + letterSpacingPx * (text.length - 1);
    }

    /**
     * Draw text with optional letter spacing, stroke-before-fill, and underline.
     * @param {CanvasRenderingContext2D} ctx
     * @param {string} text
     * @param {number} x
     * @param {number} y
     * @param {SubtitleStyle} style
     * @param {string} fillColor
     * @param {number} fontPx
     * @param {number} scaleRatio
     */
    _drawStyledLine(ctx, text, x, y, style, fillColor, fontPx, scaleRatio, strokeScale = 1.0, forceOpaque = false) {
      const normText = String(text || "").normalize("NFC");
      const ls = (style.letterSpacing || 0) * scaleRatio;
      const totalW = this._measureText(ctx, normText, ls);
      const effectiveOpacity = forceOpaque ? 100 : style.opacity;
      let startX = x;
      if (style.textAlign === "center") startX = x - totalW / 2;
      else if (style.textAlign === "right") startX = x - totalW;

      ctx.save();
      if (style.shadowEnabled) {
        ctx.shadowColor = hexToRgba(style.shadowColor, style.shadowOpacity);
        ctx.shadowBlur = (style.shadowBlur || 0) * scaleRatio;
        ctx.shadowOffsetX = (style.shadowOffsetX || 0) * scaleRatio;
        ctx.shadowOffsetY = (style.shadowOffsetY || 0) * scaleRatio;
      }

      const drawGlyphs = (mode) => {
        if (!ls) {
          if (mode === "stroke") ctx.strokeText(normText, startX, y);
          else ctx.fillText(normText, startX, y);
          return;
        }
        let cursor = startX;
        for (const ch of normText) {
          if (mode === "stroke") ctx.strokeText(ch, cursor, y);
          else ctx.fillText(ch, cursor, y);
          cursor += ctx.measureText(ch).width + ls;
        }
      };

      ctx.textAlign = "left";
      ctx.textBaseline = "middle";

      // Stroke first so outline never eats into fill (scaled consistently with ASS export)
      if (style.strokeEnabled && style.strokeWidth > 0) {
        ctx.lineJoin = "round";
        ctx.miterLimit = 2;
        ctx.lineWidth = Math.max(1, style.strokeWidth * 2 * scaleRatio * (style.scale || 1.0) * strokeScale);
        ctx.strokeStyle = hexToRgba(style.strokeColor, effectiveOpacity);
        drawGlyphs("stroke");
      }

      // Fill without duplicating heavy shadow if stroke already cast it
      if (style.strokeEnabled && style.strokeWidth > 0) {
        ctx.shadowColor = "transparent";
      }
      ctx.fillStyle = hexToRgba(fillColor, effectiveOpacity);
      drawGlyphs("fill");

      if (style.underline) {
        ctx.shadowColor = "transparent";
        ctx.strokeStyle = hexToRgba(fillColor, effectiveOpacity);
        ctx.lineWidth = Math.max(1, fontPx * 0.07);
        const uy = y + fontPx * 0.44;
        ctx.beginPath();
        ctx.moveTo(startX, uy);
        ctx.lineTo(startX + totalW, uy);
        ctx.stroke();
      }
      ctx.restore();
    }

    render(force = false) {
      if (!this.ctx) return;
      const dpr = window.devicePixelRatio || 1;
      let cw = this._cw;
      let ch = this._ch;
      if (!cw || !ch) {
        const rect = this.canvas.getBoundingClientRect();
        cw = rect.width || 1;
        ch = rect.height || 1;
        this._cw = cw;
        this._ch = ch;
      }

      const cue = this.getActiveCueFn ? this.getActiveCueFn() : null;
      const style = this.store.getEffectiveStyle(cue);
      const vRect = this._getVideoRect();

      let primaryText = "";
      let secondaryText = "";
      if (cue && style.displayMode !== "hidden") {
        const viRaw = (cue.translated_text || cue.vi_text || "").trim();
        const zhRaw = (cue.source_text || cue.zh_text || "").trim();
        if (style.displayMode === "bilingual") {
          primaryText = viRaw || zhRaw;
          secondaryText = viRaw && zhRaw ? zhRaw : "";
        } else if (style.displayMode === "zh") {
          primaryText = zhRaw || viRaw;
        } else {
          primaryText = viRaw || zhRaw;
        }
        if (primaryText && style.textTransform === "uppercase") {
          primaryText = primaryText.toUpperCase();
          if (secondaryText) secondaryText = secondaryText.toUpperCase();
        }
      }

      const r05 = (v) => Math.round(v * 2) / 2;
      const isEmpty = !cue || style.displayMode === "hidden" || !primaryText;
      const renderKey = isEmpty
        ? `EMPTY|${r05(cw)}|${r05(ch)}`
        : [
            cue.id || "",
            primaryText,
            secondaryText,
            style.fontFamily,
            style.fontSize,
            style.scale,
            style.fontWeight,
            style.italic ? 1 : 0,
            style.underline ? 1 : 0,
            style.color,
            style.secondaryColor,
            style.opacity,
            style.strokeEnabled ? 1 : 0,
            style.strokeColor,
            style.strokeWidth,
            style.shadowEnabled ? 1 : 0,
            style.shadowColor,
            style.shadowOpacity,
            style.shadowBlur,
            style.shadowOffsetX,
            style.shadowOffsetY,
            style.bgEnabled ? 1 : 0,
            style.bgColor,
            style.bgOpacity,
            style.bgBorderRadius,
            style.bgPaddingX,
            style.bgPaddingY,
            style.posX,
            style.posY,
            style.textAlign,
            style.lineHeight,
            style.letterSpacing,
            style.displayMode,
            style.textTransform,
            r05(vRect.x),
            r05(vRect.y),
            r05(vRect.w),
            r05(vRect.h),
            r05(cw),
            r05(ch),
            this._dragging ? 1 : 0,
            this._snapXActive ? 1 : 0,
            this._snapYActive ? 1 : 0,
          ].join("|");

      if (!force && renderKey === this._lastRenderKey) {
        return;
      }
      this._lastRenderKey = renderKey;

      const ctx = this.ctx;
      ctx.save();
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cw, ch);

      if (isEmpty) {
        this._lastHitBox = null;
        ctx.restore();
        return;
      }

      // Match render_service.py scale_factor (min(vw, vh) / 1080) on both landscape 16:9 and portrait 9:16
      const scaleRatio = Math.min(vRect.w, vRect.h) / 1080.0;
      const fontPx = Math.max(10, (style.fontSize / 100) * vRect.h * style.scale);
      const secFontPx = Math.max(9, fontPx * 0.78);
      const maxTextWidth = vRect.w * 0.88;

      const fontPrefix = `${style.italic ? "italic " : ""}${style.fontWeight === "bold" ? "700 " : (Number(style.fontWeight)||400)+" "}`;
      ctx.font = `${fontPrefix}${fontPx}px "${style.fontFamily}", "Segoe UI", sans-serif`;
      const primaryLines = this._wrapText(
        ctx,
        primaryText,
        maxTextWidth,
        (style.letterSpacing || 0) * scaleRatio
      );

      let secondaryLines = [];
      if (secondaryText) {
        ctx.font = `${fontPrefix}${secFontPx}px "${style.fontFamily}", "Segoe UI", sans-serif`;
        secondaryLines = this._wrapText(
          ctx,
          secondaryText,
          maxTextWidth,
          (style.letterSpacing || 0) * scaleRatio
        );
      }

      // Measure bounding box
      const lineStep = fontPx * style.lineHeight;
      const secLineStep = secFontPx * style.lineHeight;
      let maxLineW = 0;

      ctx.font = `${fontPrefix}${fontPx}px "${style.fontFamily}", "Segoe UI", sans-serif`;
      for (const ln of primaryLines) {
        maxLineW = Math.max(maxLineW, this._measureText(ctx, ln, (style.letterSpacing || 0) * scaleRatio));
      }
      if (secondaryLines.length) {
        ctx.font = `${fontPrefix}${secFontPx}px "${style.fontFamily}", "Segoe UI", sans-serif`;
        for (const ln of secondaryLines) {
          maxLineW = Math.max(maxLineW, this._measureText(ctx, ln, (style.letterSpacing || 0) * scaleRatio));
        }
      }

      const totalTextH =
        primaryLines.length * lineStep +
        (secondaryLines.length ? secondaryLines.length * secLineStep + fontPx * 0.15 : 0);

      const padX = (style.bgPaddingX || 0) * scaleRatio * style.scale;
      const padY = (style.bgPaddingY || 0) * scaleRatio * style.scale;
      const boxW = maxLineW + padX * 2;
      const boxH = totalTextH + padY * 2;

      const anchorX = vRect.x + (style.posX / 100) * vRect.w;
      const anchorY = vRect.y + (style.posY / 100) * vRect.h;

      let boxLeft = anchorX - boxW / 2;
      if (style.textAlign === "left") boxLeft = anchorX - padX;
      else if (style.textAlign === "right") boxLeft = anchorX - boxW + padX;
      if (boxW < vRect.w - 8) {
        boxLeft = Math.max(vRect.x + 4, Math.min(vRect.x + vRect.w - boxW - 4, boxLeft));
      }
      const boxTop = anchorY - boxH / 2;

      // Smart snap guide lines during drag
      if (this._dragging) {
        ctx.save();
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 1;
        ctx.strokeStyle = "rgba(56, 189, 248, 0.85)";
        if (this._snapXActive) {
          ctx.beginPath();
          ctx.moveTo(vRect.x + vRect.w / 2, vRect.y);
          ctx.lineTo(vRect.x + vRect.w / 2, vRect.y + vRect.h);
          ctx.stroke();
        }
        if (this._snapYActive) {
          ctx.beginPath();
          ctx.moveTo(vRect.x, vRect.y + vRect.h / 2);
          ctx.lineTo(vRect.x + vRect.w, vRect.y + vRect.h / 2);
          ctx.stroke();
        }
        ctx.restore();
      }

      // Draw Background Box (roundRect)
      if (style.bgEnabled && style.bgOpacity > 0) {
        const radius = Math.min(boxH / 2, (style.bgBorderRadius || 0) * scaleRatio * style.scale);
        ctx.save();
        ctx.fillStyle = hexToRgba(style.bgColor, style.bgOpacity);
        ctx.beginPath();
        if (typeof ctx.roundRect === "function") {
          ctx.roundRect(boxLeft, boxTop, boxW, boxH, radius);
        } else {
          ctx.rect(boxLeft, boxTop, boxW, boxH);
        }
        ctx.fill();
        ctx.restore();
      }

      // Draw text lines (use offscreen layer when opacity < 100% so inner stroke never bleeds through fill)
      let drawX = boxLeft + boxW / 2;
      if (style.textAlign === "left") drawX = boxLeft + padX;
      else if (style.textAlign === "right") drawX = boxLeft + boxW - padX;

      const useOffscreenAlpha = style.opacity < 99.5 && style.strokeEnabled && style.strokeWidth > 0;
      let textCtx = ctx;
      if (useOffscreenAlpha) {
        if (!this._offCanvas) this._offCanvas = document.createElement("canvas");
        if (this._offCanvas.width !== this.canvas.width || this._offCanvas.height !== this.canvas.height) {
          this._offCanvas.width = this.canvas.width;
          this._offCanvas.height = this.canvas.height;
        }
        const offCtx = this._offCanvas.getContext("2d");
        if (offCtx) {
          offCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
          offCtx.clearRect(0, 0, cw, ch);
          textCtx = offCtx;
        }
      }

      let cursorY = boxTop + padY + lineStep / 2;
      textCtx.font = `${fontPrefix}${fontPx}px "${style.fontFamily}", "Segoe UI", sans-serif`;
      for (const ln of primaryLines) {
        this._drawStyledLine(textCtx, ln, drawX, cursorY, style, style.color, fontPx, scaleRatio, 1.0, useOffscreenAlpha);
        cursorY += lineStep;
      }

      if (secondaryLines.length) {
        cursorY += fontPx * 0.15 - lineStep / 2 + secLineStep / 2;
        textCtx.font = `${fontPrefix}${secFontPx}px "${style.fontFamily}", "Segoe UI", sans-serif`;
        for (const ln of secondaryLines) {
          this._drawStyledLine(
            textCtx,
            ln,
            drawX,
            cursorY,
            style,
            style.secondaryColor,
            secFontPx,
            scaleRatio,
            0.78,
            useOffscreenAlpha
          );
          cursorY += secLineStep;
        }
      }

      if (useOffscreenAlpha && this._offCanvas) {
        ctx.save();
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.globalAlpha = Math.max(0, Math.min(1, style.opacity / 100));
        ctx.drawImage(this._offCanvas, 0, 0);
        ctx.restore();
      }

      this._lastHitBox = { x: boxLeft, y: boxTop, w: boxW, h: boxH };
      ctx.restore();
    }
  }

  window.CineWeaveSubtitle.SubtitlePreviewCanvas = SubtitlePreviewCanvas;
})();
