(() => {
  const $ = (id) => document.getElementById("cw" + id),
    dialog = $("Studio"),
    store = window.CineWeaveSubtitle.store;
  let fonts = [],
    page = "audio",
    p,
    layers = [],
    current = 0,
    undo = [],
    redo = [],
    audioRows = [],
    clips = [],
    scan = {},
    timer,
    stopAt = Infinity,
    busy = false;
  document
    .getElementById("exportQualityModeSelect")
    ?.addEventListener(
      "change",
      (e) => ($("Custom").hidden = e.target.value !== "custom"),
    );
  const video = () => $("Video"),
    player = () =>
      $("Listen").value && page === "audio" ? $("Audio") : video();
  const projectUrl = () => "/api/projects/" + encodeURIComponent(p.id);
  const api = () => projectUrl() + "/studio";
  const media = (name) =>
    window.tabUrl(projectUrl() + "/media/studio/" + encodeURIComponent(name));
  function message(s = "", error = false) {
    $("Status").textContent = s;
    $("Status").classList.toggle("error", error);
  }
  function safe(fn) {
    return async (e) => {
      try {
        await fn(e);
      } catch (err) {
        message(err.message, true);
      }
    };
  }
  function el(tag, text, cls) {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  }
  function button(label, action, cls) {
    const n = el("button", label, cls);
    n.onclick = safe(action);
    return n;
  }
  async function request(url, method = "GET", body) {
    const form = body instanceof FormData;
    const res = await fetch(url, {
      method,
      body: form ? body : JSON.stringify(body),
      headers: form ? {} : { "Content-Type": "application/json" },
    });
    const data = await res.json();
    if (!res.ok)
      throw Error(
        Array.isArray(data.detail)
          ? data.detail.map((x) => x.loc.at(-1) + " · " + x.msg).join(", ")
          : data.detail || "Lỗi Studio",
      );
    return data;
  }
  function prefs() {
    const cfg = { layers, dictionary: {} };
    for (const n of dialog.querySelectorAll("[data-pref]"))
      cfg[n.dataset.pref] =
        n.type === "checkbox"
          ? n.checked
          : n.type === "number"
            ? n.value
              ? Number(n.value)
              : null
            : n.value;
    for (const line of $("Dictionary")
      .value.split("\n")
      .filter((l) => l.trim())) {
      const i = line.indexOf("=");
      if (i < 1) throw Error("Nhập từ điển theo mẫu Từ = Cách đọc");
      cfg.dictionary[line.slice(0, i).trim()] = line.slice(i + 1).trim();
    }
    return cfg;
  }
  async function save() {
    const settings = await request(api(), "PUT", prefs());
    p.studio = settings;
    if (state.project?.id === p.id) state.project.studio = settings;
    message("Đã lưu thiết lập");
  }
  async function upload(input, url) {
    const data = new FormData();
    data.append("file", input.files[0]);
    input.value = "";
    return request(url, "POST", data);
  }
  async function loadFonts() {
    const list = await request("/api/fonts");
    const opts = window.CineWeaveSubtitle.FONT_OPTIONS;
    for (const f of list) {
      if (!fonts.some((x) => x.id === f.id)) {
        const face = new FontFace(f.family, "url(/api/fonts/" + f.id + ")", {
          weight: String(f.weight),
          style: f.italic ? "italic" : "normal",
        });
        document.fonts.add(face);
        await face.load().catch(() => {});
      }
      if (!opts.some((o) => o.value === f.family))
        opts.push({ value: f.family, label: f.family });
    }
    fonts = list;
    const select = window.subtitlePanel?._bindings.get("fontFamily")?.inputs[0];
    if (select) {
      select.replaceChildren(...opts.map((o) => new Option(o.label, o.value)));
      window.subtitlePanel.syncFromStore();
    }
    window.subtitlePreview?.render();
  }
  function fontRows() {
    const fav = new Set(JSON.parse(localStorage.getItem("cwFav") || "[]")),
      category = $("Category").value,
      rows = $("Rows");
    const chosen = store.getEditingStyle().fontFamily;
    const missing = [
      chosen,
      ...(p.cues || []).map((c) => c.style_override?.fontFamily),
      ...layers.map((l) => l.font),
    ].filter((x) => x && !fonts.some((f) => f.family === x));
    $("Missing").textContent = missing.length
      ? "Chưa đóng gói, tùy font hệ điều hành: " +
        [...new Set(missing)].join(", ")
      : "";
    for (const f of fonts) {
      if (
        !f.family.toLowerCase().includes($("Search").value.toLowerCase()) ||
        !(
          category === "Tất cả" ||
          category === f.category ||
          (category === "Yêu thích" && fav.has(f.id))
        )
      )
        continue;
      const box = el("div", null, "cwRow");
      const sample = button(
        $("Sample").value,
        () => {
          store.updateStyle({
            fontFamily: f.family,
            fontWeight:
              f.weight === 700
                ? "bold"
                : f.weight === 400
                  ? "normal"
                  : String(f.weight),
            italic: f.italic,
          });
          message("Đã áp dụng " + f.family);
          render();
        },
        "sample",
      );
      Object.assign(sample.style, {
        fontFamily: JSON.stringify(f.family),
        fontSize: "21px",
        fontWeight: String(f.weight),
        fontStyle: f.italic ? "italic" : "normal",
      });
      const star = button(fav.has(f.id) ? "★" : "☆", () => {
        if (fav.has(f.id)) fav.delete(f.id);
        else fav.add(f.id);
        localStorage.setItem("cwFav", JSON.stringify([...fav]));
        render();
      });
      star.setAttribute("aria-label", "Yêu thích " + f.family + " " + f.style);
      box.append(
        el("span", f.family + " · " + f.style),
        sample,
        star,
        el("small", f.missing ? "Thiếu " + f.missing : "Đủ dấu Việt"),
      );
      rows.append(box);
    }
  }
  function snapshot() {
    undo.push(structuredClone(layers));
    if (undo.length > 50) undo.shift();
    redo = [];
  }
  function history(a, b) {
    if (!a.length) return;
    b.push(layers);
    layers = a.pop();
    current = Math.min(current, layers.length - 1);
    render();
  }
  function drawLayers() {
    const art = $("Art");
    art.replaceChildren();
    if (page !== "layers") return;
    layers.forEach((l, i) => {
      const n = el(
        l.image ? "img" : "span",
        l.image ? null : l.text,
        i === current ? "selected" : "",
      );
      if (l.image) {
        n.src = media(l.image + ".png");
        n.style.width = l.size + "%";
        n.draggable = false;
      }
      Object.assign(n.style, {
        left: l.x * 100 + "%",
        top: l.y * 100 + "%",
        opacity: l.opacity / 100,
        transform: "translate(-50%,-50%) rotate(" + l.angle + "deg)",
        font: "700 " + l.size + "cqw " + JSON.stringify(l.font),
        color: l.color,
        textShadow: "0 1px 3px black",
      });
      n.onpointerdown = (e) => {
        if (l.locked) return;
        e.preventDefault();
        snapshot();
        current = i;
        const b = art.getBoundingClientRect();
        n.setPointerCapture(e.pointerId);
        const coord = (v) =>
          Math.abs(v - 0.5) < 0.012 ? 0.5 : Math.min(1, Math.max(0, v));
        n.onpointermove = (ev) => {
          l.x = coord((ev.clientX - b.left) / b.width);
          l.y = coord((ev.clientY - b.top) / b.height);
          n.style.left = l.x * 100 + "%";
          n.style.top = l.y * 100 + "%";
        };
        n.onlostpointercapture = () => render();
      };
      art.append(n);
    });
  }
  function editor() {
    $("Layer").replaceChildren(
      ...layers.map(
        (l, i) => new Option(i + 1 + " · " + (l.image ? "Logo" : l.text), i),
      ),
    );
    $("Layer").value = current;
    const box = $("Editor");
    box.replaceChildren();
    const l = layers[current];
    if (!l) return;
    for (const [key, label, type, min, max] of [
      ["locked", "Khóa", "checkbox"],
      ["text", "Nội dung", "text"],
      ["font", "Font", "select"],
      ["color", "Màu", "color"],
      ["size", "Cỡ (% chiều rộng)", "number", 0.5, 100],
      ["opacity", "Độ đậm (%)", "number", 0, 100],
      ["angle", "Góc (°)", "number", -180, 180],
      ["x", "Ngang (%)", "number", 0, 100],
      ["y", "Dọc (%)", "number", 0, 100],
    ]) {
      if (l.image && ["text", "font", "color"].includes(key)) continue;
      const row = el("label", label),
        n = el(type === "select" ? "select" : "input");
      if (type === "select")
        n.append(
          ...[...new Set(fonts.map((f) => f.family))].map(
            (name) => new Option(name, name),
          ),
        );
      else n.type = type;
      const scale = ["x", "y"].includes(key) ? 100 : 1;
      if (type === "number") {
        n.min = min;
        n.max = max;
        n.step = key === "size" ? 0.1 : 1;
        n.value = +(l[key] * scale).toFixed(1);
      } else if (type === "checkbox") n.checked = l[key];
      else n.value = l[key];
      n.disabled = l.locked && key !== "locked";
      n.onfocus = snapshot;
      n.oninput = () => {
        l[key] =
          type === "number"
            ? Math.min(max, Math.max(min, +n.value)) / scale
            : type === "checkbox"
              ? n.checked
              : n.value;
        drawLayers();
      };
      n.onchange = render;
      row.append(n);
      box.append(row);
    }
  }
  function addLayer(image = "") {
    snapshot();
    current = layers.length;
    layers.push({
      text: "Tên phim",
      image,
      font: "Be Vietnam Pro",
      x: 0.5,
      y: 0.16,
      size: image ? 16 : 4,
      color: "#ffffff",
      angle: 0,
      opacity: 100,
      locked: false,
    });
    render();
  }
  function regions() {
    return page === "audio" ? audioRows : clips;
  }
  function drawWave() {
    const canvas = $("Wave"),
      ctx = canvas.getContext("2d"),
      w = canvas.width,
      h = canvas.height,
      d = video().duration || scan.duration || 1;
    ctx.clearRect(0, 0, w, h);
    const levels = scan.levels || [];
    ctx.fillStyle = "#476685";
    levels.forEach((n, i) =>
      ctx.fillRect(
        (w * i) / levels.length,
        (h * (1 - n)) / 2,
        Math.max(1, w / levels.length),
        Math.max(2, n * h),
      ),
    );
    if (["audio", "clips"].includes(page))
      for (const r of regions()) {
        ctx.fillStyle =
          r.status === "match"
            ? "#e6616190"
            : page === "clips"
              ? "#3089ea70"
              : "#eaa93365";
        ctx.fillRect((r.start * w) / d, 0, ((r.end - r.start) * w) / d, h);
      }
    ctx.fillStyle = "#fff";
    ctx.fillRect((player().currentTime * w) / d, 0, 3, h);
  }
  function seek(t, end = Infinity) {
    const a = player();
    a.currentTime = Math.max(0, t);
    stopAt = end;
    a.play().catch(() => message("Track chưa sẵn sàng", true));
  }
  function rows() {
    const wrap = $("Rows"),
      list = regions();
    if (!list.length)
      wrap.append(
        el(
          "p",
          page === "clips"
            ? "Phân tích video hoặc thêm đoạn từ vị trí phát."
            : "Quét để tìm vùng nhạc hoặc thêm vùng thủ công.",
        ),
      );
    list.forEach((r, i) => {
      const row = el("div", null, "cwRow"),
        check = el("input");
      check.type = "checkbox";
      check.checked = !!r.checked;
      check.onchange = () => (r.checked = check.checked);
      check.setAttribute("aria-label", "Chọn vùng " + (i + 1));
      const name =
        r.title ||
        { match: "Bài hát", suspect: "Nghi có nhạc", error: "Lỗi nhận diện" }[
          r.status
        ] ||
        "Vùng " + (i + 1);
      row.append(
        check,
        el(
          "span",
          [
            name,
            r.artist,
            r.album,
            r.score != null ? Math.round(r.score) + " điểm" : "",
          ]
            .filter(Boolean)
            .join(" · "),
          "title",
        ),
      );
      for (const key of ["start", "end"]) {
        const n = el("input");
        n.type = "number";
        n.min = 0;
        n.step = 0.1;
        n.value = +r[key].toFixed(3);
        n.setAttribute(
          "aria-label",
          key === "start" ? "Đầu (giây)" : "Cuối (giây)",
        );
        n.onchange = () => {
          r[key] = +n.value;
          drawWave();
        };
        row.append(n);
      }
      row.append(
        button("Phát", () => seek(r.start, r.end)),
        button("Xóa", () => {
          list.splice(i, 1);
          render();
        }),
      );
      if (page === "clips" && i)
        row.append(
          button("↑", () => {
            [list[i - 1], list[i]] = [r, list[i - 1]];
            render();
          }),
        );
      if (r.description)
        row.append(el("small", r.description + " " + (r.hashtags || "")));
      wrap.append(row);
    });
  }
  function render() {
    dialog
      .querySelectorAll("[data-page]")
      .forEach((n) => n.setAttribute("aria-pressed", n.dataset.page === page));
    dialog
      .querySelectorAll("[data-view]")
      .forEach((n) => (n.hidden = n.dataset.view !== page));
    $("Rows").replaceChildren();
    for (const n of [$("Frame"), $("Wave"), $("Play").parentElement])
      n.hidden = page === "fonts";
    drawLayers();
    if (page === "fonts") fontRows();
    if (page === "layers") editor();
    if (page === "stt") {
      const report = p.stt_report || {};
      $("Report").textContent = report.language
        ? report.language +
          " · " +
          report.cached +
          " đoạn từ cache · " +
          report.duplicates +
          " câu trùng"
        : "Chưa có báo cáo SRT v2.";
      for (const item of [
        ...(report.issues || []),
        ...(report.ocr || []),
        ...(report.names || []),
      ])
        $("Rows").append(
          button((item.ms / 1000).toFixed(2) + "s · " + item.reason, () =>
            seek(item.ms / 1000),
          ),
        );
    }
    if (page === "clips" || page === "audio") rows();
    $("Files").replaceChildren(
      ...(p.studio_outputs || []).map((name) => {
        const n = el("a", "Tải " + name);
        n.href = media(name);
        n.download = name;
        return n;
      }),
    );
    drawWave();
  }
  async function run(action) {
    if (busy) return;
    busy = true;
    $("Pause").textContent = "Tạm dừng";
    $("Pause").hidden = $("Stop").hidden = false;
    message("Đang chuẩn bị…");
    try {
      await window.cinePrepareClose?.();
      await save();
      const req = {
        action,
        regions: regions()
          .filter((r) => r.checked)
          .map(({ start, end }) => ({ start, end })),
        mode: page === "audio" ? $("Mode").value : $("ClipMode").value,
        provider: $("Provider").value,
        deep: $("Depth").value === "deep",
        gain: +$("Gain").value / 100,
        ai: $("AI").value,
        avoid: $("Avoid").checked,
        scenes: $("Scenes").checked,
        length: +$("Length").value,
        count: +$("Count").value,
        intro: +$("Intro").value,
        outro: +$("Outro").value,
        ratio: $("Ratio").value,
      };
      if (
        action === "scan" &&
        req.provider !== "offline" &&
        !confirm(
          "Gửi mẫu âm thanh đến dịch vụ nhận diện? Dịch vụ có thể tính phí.",
        )
      )
        return;
      if (
        action === "analyze" &&
        req.ai !== "local" &&
        !confirm("Gửi dữ liệu đến dịch vụ AI đã chọn và sử dụng hạn mức API?")
      )
        return;
      const result = await request(api() + "/run", "POST", req);
      if (action === "scan") {
        scan = result;
        audioRows = result.regions;
      }
      if (action === "apply") {
        $("Listen").value = "cleaned_audio";
        listen();
      }
      if (action === "analyze")
        clips = result.regions.map((x) => ({ ...x, checked: true }));
      if (action === "export") p.studio_outputs = result.files;
      render();
      message(
        action === "scan"
          ? "Đã quét · " + audioRows.length + " vùng"
          : "Đã hoàn thành",
      );
    } finally {
      busy = false;
      $("Pause").hidden = $("Stop").hidden = true;
    }
  }
  function listen() {
    const a = $("Audio");
    const time = a.hidden ? video().currentTime : a.currentTime;
    video().pause();
    a.pause();
    a.hidden = !$("Listen").value;
    if (!a.hidden) {
      const url = new URL(media($("Listen").value + ".wav"));
      url.searchParams.set("v", Date.now());
      a.src = url.href;
      a.currentTime = time;
    } else video().currentTime = time;
  }
  async function resources() {
    const data = await request("/api/studio/system");
    $("Resources").textContent =
      "CPU " +
      data.cpu +
      "% · RAM " +
      data.ram +
      "% · " +
      data.free +
      " GB trống · " +
      data.encoder;
    if (busy) {
      const job = await request(projectUrl() + "/progress");
      if (job.active) message(Math.round(job.percent) + "% · " + job.detail);
    }
  }
  function bind() {
    dialog.addEventListener("keydown", (ev) => ev.stopPropagation());
    for (const n of dialog.querySelectorAll("[data-page]"))
      n.onclick = () => {
        if (!busy) {
          $("Audio").pause();
          page = n.dataset.page;
          render();
        }
      };
    for (const n of dialog.querySelectorAll("[data-op]"))
      n.onclick = safe(() => run(n.dataset.op));
    $("Close").onclick = () => dialog.close();
    dialog.onclose = () => {
      video().pause();
      $("Audio").pause();
      clearInterval(timer);
    };
    $("Save").onclick = safe(save);
    $("Clear").onclick = safe(async () => {
      const data = await request(api() + "/clear-cache", "POST", {});
      message(
        "Đã dọn " + (data.bytes / 1048576).toFixed(1) + " MB, giữ checkpoint",
      );
    });
    $("Retry").onclick = safe(async () => {
      if (!prefs().stt) throw Error("Hãy chọn SRT v2.");
      if (
        !confirm(
          "Gửi lại đoạn đang xem và những đoạn chưa có cache đến CapCut? Câu thay đổi cần dịch lại.",
        )
      )
        return;
      await window.cinePrepareClose?.();
      await save();
      const id = p.id;
      message("Đang nhận diện lại…");
      await request(projectUrl() + "/capcut-stt", "POST", {
        retry_ms: Math.round(video().currentTime * 1000),
        language: p.studio.language,
      });
      if (state.project?.id === id) {
        dialog.close();
        await loadProject(id);
      }
    });
    $("Recover").onclick = safe(async () => {
      if (!confirm("Thay thế phụ đề hiện tại bằng bản trước lần tách SRT v2?"))
        return;
      await window.cinePrepareClose?.();
      await request(api() + "/restore-srt", "POST", {});
      dialog.close();
      await loadProject(p.id);
    });
    $("Pause").onclick = safe(async () => {
      const next = $("Pause").textContent === "Tạm dừng";
      await request(api() + "/pause?paused=" + next, "POST", {});
      $("Pause").textContent = next ? "Tiếp tục" : "Tạm dừng";
      message(next ? "Sẽ dừng ở mốc xử lý kế tiếp" : "Tiếp tục");
    });
    $("Stop").onclick = safe(() =>
      request(projectUrl() + "/cancel-job", "POST", {}),
    );
    $("Back").onclick = () => seek(player().currentTime - 5);
    $("Fwd").onclick = () => seek(player().currentTime + 5);
    $("Play").onclick = () =>
      player().paused ? seek(player().currentTime) : player().pause();
    $("Wave").onclick = (e) =>
      seek((e.offsetX / $("Wave").clientWidth) * video().duration);
    for (const a of [video(), $("Audio")])
      a.ontimeupdate = () => {
        if (a !== player()) return;
        if (a.currentTime >= stopAt) {
          a.pause();
          stopAt = Infinity;
        }
        $("Time").textContent =
          a.currentTime.toFixed(1) +
          " / " +
          (video().duration || 0).toFixed(1) +
          " s";
        drawWave();
      };
    video().onloadedmetadata = () => {
      $("Frame").style.width =
        "min(100%, " +
        Math.round(
          (innerHeight * 0.43 * video().videoWidth) / video().videoHeight,
        ) +
        "px)";
      drawWave();
    };
    $("Audio").onerror = () =>
      message(
        "Chưa có track này. Hãy tách giọng hoặc lọc âm thanh trước.",
        true,
      );
    $("Listen").onchange = listen;
    $("Restore").onclick = safe(async () => {
      dialog
        .querySelectorAll("[data-pref^=use]")
        .forEach((n) => (n.checked = false));
      $("Listen").value = "";
      listen();
      await save();
    });
    $("All").onclick = () => {
      const v = !audioRows.every((r) => r.checked);
      audioRows.forEach((r) => (r.checked = v));
      render();
    };
    $("Match").onclick = () => {
      audioRows.forEach((r) => (r.checked = r.status === "match"));
      render();
    };
    $("Add").onclick = $("NewClip").onclick = () => {
      const t = player().currentTime;
      regions().push({
        start: t,
        end: Math.min(
          video().duration || t + 10,
          t + (page === "audio" ? 10 : +$("Length").value),
        ),
        checked: true,
      });
      render();
    };
    $("Search").oninput = $("Sample").oninput = $("Category").onchange = render;
    $("Reload").onclick = safe(async () => {
      await loadFonts();
      render();
    });
    $("Font").onchange = safe(async () => {
      await upload($("Font"), "/api/fonts");
      await loadFonts();
      render();
    });
    $("Logo").onchange = safe(async () =>
      addLayer((await upload($("Logo"), api() + "/logo")).image),
    );
    $("NewText").onclick = () => addLayer();
    $("Layer").onchange = (e) => {
      current = +e.target.value;
      render();
    };
    $("Up").onclick = () => {
      if (!layers[current] || layers[current].locked) return;
      snapshot();
      layers.push(...layers.splice(current, 1));
      current = layers.length - 1;
      render();
    };
    $("Remove").onclick = () => {
      if (!layers[current] || layers[current].locked) return;
      snapshot();
      layers.splice(current, 1);
      current = 0;
      render();
    };
    $("Undo").onclick = () => history(undo, redo);
    $("Redo").onclick = () => history(redo, undo);
    $("Template").onclick = () => {
      localStorage.setItem(
        "cwLayers",
        JSON.stringify(layers.filter((l) => !l.image)),
      );
      message("Đã lưu mẫu chữ");
    };
    $("UseTemplate").onclick = () => {
      snapshot();
      layers.push(...JSON.parse(localStorage.getItem("cwLayers") || "[]"));
      current = 0;
      render();
    };
    $("DictSave").onclick = () => {
      localStorage.setItem("cwDict", $("Dictionary").value);
      message("Đã lưu mẫu chung");
    };
    $("DictLoad").onclick = () => {
      $("Dictionary").value = localStorage.getItem("cwDict") || "";
    };
    async function preview() {
      const data = await request(api() + "/preview", "POST", {
        ...prefs(),
        sample: $("Source").value,
      });
      $("Spoken").textContent =
        (data.ancient ? "Vạn, ức" : "Nghìn, triệu, tỷ") + " · " + data.text;
      return data.text;
    }
    $("Check").onclick = safe(preview);
    $("DictImport").onchange = safe(async (e) => {
      $("Dictionary").value = await e.target.files[0].text();
      prefs();
      message("Đã nạp từ điển");
    });
    $("DictExport").onclick = () => {
      const link = el("a");
      link.href = URL.createObjectURL(
        new Blob([$("Dictionary").value], { type: "text/plain;charset=utf-8" }),
      );
      link.download = "cineweave-phat-am.txt";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
    $("Hear").onclick = safe(async () => {
      const text = await preview();
      const r = await fetch("/api/voices/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          voice_type: p.default_voice || "BV074_streaming",
          text,
        }),
      });
      if (!r.ok) throw Error("Không tạo được giọng mẫu");
      const url = URL.createObjectURL(await r.blob()),
        sound = new Audio(url);
      sound.onended = () => URL.revokeObjectURL(url);
      await sound.play();
    });
  }
  async function open(next) {
    if (!state.project) return showToast("Hãy mở dự án trước.", true);
    if (busy) {
      dialog.showModal();
      timer = setInterval(() => resources().catch(() => {}), 2000);
      return;
    }
    if (!dialog.children.length) {
      dialog.innerHTML = await (await fetch("/studio.html")).text();
      bind();
    }
    p = state.project;
    const [data, config] = await Promise.all([
      request(projectUrl()),
      request("/api/studio/config"),
    ]);
    if (state.project?.id !== data.id) return;
    Object.assign(p, {
      studio: data.studio,
      studio_outputs: data.studio_outputs,
      stt_report: data.stt_report,
    });
    page = next;
    message();
    $("Project").textContent = p.name;
    const cfg = p.studio || {};
    for (const n of dialog.querySelectorAll("[data-pref]")) {
      if (n.type === "checkbox") n.checked = cfg[n.dataset.pref] ?? n.defaultChecked;
      else
        n.value =
          cfg[n.dataset.pref] ??
          (n.tagName === "SELECT" ? n.options[0].value : n.defaultValue);
    }
    const engine = dialog.querySelector('[data-pref="tts_engine"]');
    for (const option of engine.options)
      option.disabled = !config.sami_configured && option.value !== "capcut_only";
    engine.value = config.sami_configured
      ? cfg.tts_engine ?? (cfg.sami === false ? "capcut_only" : config.default_tts_engine)
      : "capcut_only";
    $("SamiHint").hidden = config.sami_configured;
    $("Dictionary").value = Object.entries(cfg.dictionary || {})
      .map(([k, v]) => k + " = " + v)
      .join("\n");
    layers = structuredClone(cfg.layers || []);
    current = 0;
    undo = [];
    redo = [];
    scan = data.studio_scan || {};
    audioRows = scan.regions || [];
    clips = (data.studio_clips || []).map((r) => ({ ...r, checked: true }));
    $("Listen").value = "";
    $("Audio").hidden = true;
    $("Source").value =
      p.cues?.find((c) => c.id === state.selectedCueId)?.translated_text ||
      "Nhận 10000 linh thạch và 50% EXP.";
    document.getElementById("mainVideo").pause();
    video().src = window.tabUrl(
      p.video_url || projectUrl() + "/media/" + p.video_file,
    );
    dialog.showModal();
    render();
    resources().catch(() => {});
    timer = setInterval(() => resources().catch(() => {}), 2000);
  }
  $("Launch").onclick = () =>
    open("audio").catch((e) => showToast(e.message, true));
  window.openCineStudio = (page) =>
    open(page).catch((e) => showToast(e.message, true));
  document.querySelectorAll("[data-open-studio]").forEach((button) => {
    button.addEventListener("click", () => window.openCineStudio(button.dataset.openStudio));
  });
  loadFonts().catch((e) => console.warn("Kho font", e));
})();
