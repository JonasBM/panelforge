(() => {
  const root = document.getElementById("editor");
  if (!root) return;
  const bookId = Number(root.dataset.bookId);
  const writable = root.dataset.writable === "1";
  const csrfToken = root.dataset.csrf || "";
  const canvas = document.getElementById("page-canvas");
  const ctx = canvas.getContext("2d");
  const previewModal = document.getElementById("preview-modal");
  const previewCanvas = document.getElementById("preview-canvas");
  const pctx = previewCanvas.getContext("2d");
  const statusEl = document.getElementById("editor-status");
  const saveStatus = document.getElementById("save-status");
  const listEl = document.getElementById("panel-list");
  const candidateSelect = document.getElementById("candidate-select");
  const pageInput = document.getElementById("page-number");
  const pageIndicator = document.getElementById("page-indicator");
  const toolbar = root.querySelector(".editor-toolbar");
  let lastFocused = null;

  const state = {
    payload: null, panels: [], selected: new Set(), mode: "select",
    img: new Image(), revision: 0, dirty: false, fullPage: false,
    approved: false, candidateId: "automatic", undo: [], redo: [],
    drag: null, flagged: [], previewIndex: 0,
  };

  const clone = (v) => JSON.parse(JSON.stringify(v));
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const rectOf = (p) => ({ ...p.source });
  const right = (r) => r.x + r.w;
  const bottom = (r) => r.y + r.h;
  const inside = (r, x, y) => x >= r.x && x <= right(r) && y >= r.y && y <= bottom(r);
  const union = (a, b) => ({
    x: Math.min(a.x, b.x), y: Math.min(a.y, b.y),
    w: Math.max(right(a), right(b)) - Math.min(a.x, b.x),
    h: Math.max(bottom(a), bottom(b)) - Math.min(a.y, b.y),
  });
  const contains = (outer, inner) =>
    outer.x <= inner.x + 1e-6 && outer.y <= inner.y + 1e-6 &&
    right(outer) >= right(inner) - 1e-6 && bottom(outer) >= bottom(inner) - 1e-6;

  function setBusy(busy) {
    if (!toolbar) return;
    toolbar.querySelectorAll("button, input, select").forEach((el) => {
      if (busy) { el.dataset.busyWasDisabled = el.disabled ? "1" : "0"; el.disabled = true; }
      else if (el.dataset.busyWasDisabled !== "1") el.disabled = false;
    });
    if (!busy) updateToolbar();
  }

  async function responseError(resp) {
    const text = await resp.text();
    let detail = "";
    try {
      const data = JSON.parse(text);
      detail = typeof data?.detail === "string" ? data.detail : "";
    } catch {}
    if (detail) return detail;
    if (text && !text.trim().startsWith("{")) return text.trim();
    if (resp.status === 409) return "This page changed in another session. Reload before saving again.";
    if (resp.status === 403) return "Your session does not allow this change. Sign in again.";
    return `Request failed (HTTP ${resp.status})`;
  }

  function setDirty(value = true) {
    state.dirty = value;
    saveStatus.textContent = value ? "Unsaved changes" : "";
  }

  function snapshot() {
    return { panels: clone(state.panels), fullPage: state.fullPage, approved: state.approved };
  }

  function pushUndo() {
    state.undo.push(snapshot());
    if (state.undo.length > 60) state.undo.shift();
    state.redo = [];
  }

  function restore(snap) {
    state.panels = clone(snap.panels);
    state.fullPage = snap.fullPage;
    state.approved = snap.approved;
    state.selected = new Set();
    renumber();
    setDirty();
    render();
  }

  function renumber() {
    state.panels.sort((a, b) => (a.ordinal || 0) - (b.ordinal || 0));
    state.panels.forEach((p, i) => { p.ordinal = i + 1; });
  }

  function normalizePanels(panels) {
    const out = (panels || []).map((p, i) => ({
      ordinal: Number(p.ordinal || i + 1),
      source: { ...(p.source || p.rect) },
      viewport: { ...(p.viewport || p.source || p.rect) },
    }));
    out.sort((a, b) => a.ordinal - b.ordinal);
    out.forEach((p, i) => { p.ordinal = i + 1; });
    return out;
  }

  function pagePoint(evt) {
    const r = canvas.getBoundingClientRect();
    return {
      x: clamp((evt.clientX - r.left) / r.width, 0, 1),
      y: clamp((evt.clientY - r.top) / r.height, 0, 1),
      px: evt.clientX - r.left, py: evt.clientY - r.top, scale: r.width,
    };
  }

  function draw() {
    const img = state.img;
    if (!img.complete || !img.naturalWidth) return;
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0);
    if (state.fullPage) {
      ctx.fillStyle = "rgba(255,255,255,.75)";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.fillStyle = "#111827";
      ctx.font = `bold ${Math.round(canvas.width / 24)}px sans-serif`;
      ctx.textAlign = "center";
      ctx.fillText("Intentional full-page illustration", canvas.width / 2, canvas.height / 2);
      ctx.textAlign = "start";
    }
    const lw = Math.max(2, canvas.width / 500);
    for (const p of state.panels) {
      const s = p.source, v = p.viewport || p.source;
      if (!contains(v, s)) {
        ctx.setLineDash([lw * 3, lw * 2]);
        ctx.strokeStyle = "#f59e0b";
        ctx.lineWidth = lw * 1.5;
        ctx.strokeRect(s.x * canvas.width, s.y * canvas.height, s.w * canvas.width, s.h * canvas.height);
      }
      ctx.setLineDash([lw * 3, lw * 2]);
      ctx.strokeStyle = "#2563eb";
      ctx.lineWidth = lw;
      ctx.strokeRect(v.x * canvas.width, v.y * canvas.height, v.w * canvas.width, v.h * canvas.height);
      ctx.setLineDash([]);
      ctx.strokeStyle = "#dc2626";
      ctx.lineWidth = lw * 1.5;
      ctx.strokeRect(s.x * canvas.width, s.y * canvas.height, s.w * canvas.width, s.h * canvas.height);
      if (state.selected.has(p.ordinal)) {
        ctx.fillStyle = "rgba(37,99,235,.16)";
        ctx.fillRect(s.x * canvas.width, s.y * canvas.height, s.w * canvas.width, s.h * canvas.height);
      }
      const label = String(p.ordinal);
      ctx.font = `bold ${Math.max(14, Math.round(canvas.width / 55))}px sans-serif`;
      const tw = ctx.measureText(label).width;
      const bx = s.x * canvas.width + 3, by = s.y * canvas.height + 3;
      ctx.fillStyle = "rgba(220,38,38,.92)";
      ctx.fillRect(bx, by, tw + 10, Math.max(20, canvas.width / 55) + 4);
      ctx.fillStyle = "#fff";
      ctx.fillText(label, bx + 5, by + Math.max(17, canvas.width / 62));
      if (state.selected.size === 1 && state.selected.has(p.ordinal)) {
        for (const [hx, hy] of handles(p)) drawHandle(hx, hy);
      }
    }
    updateList();
    updateToolbar();
  }

  const render = draw;

  function handles(p) {
    const s = p.source;
    return [
      [s.x, s.y], [right(s), s.y], [s.x, bottom(s)], [right(s), bottom(s)],
    ];
  }

  function drawHandle(x, y) {
    const size = Math.max(8, canvas.width / 160);
    ctx.fillStyle = "#fff";
    ctx.strokeStyle = "#dc2626";
    ctx.lineWidth = 2;
    ctx.fillRect(x * canvas.width - size / 2, y * canvas.height - size / 2, size, size);
    ctx.strokeRect(x * canvas.width - size / 2, y * canvas.height - size / 2, size, size);
  }

  function updateList() {
    document.getElementById("panel-count").textContent = String(state.panels.length);
    listEl.innerHTML = "";
    for (const p of state.panels) {
      const li = document.createElement("li");
      li.className = state.selected.has(p.ordinal) ? "selected" : "";
      const s = p.source;
      li.textContent = `${p.ordinal}. x${s.x.toFixed(3)} y${s.y.toFixed(3)} w${s.w.toFixed(3)} h${s.h.toFixed(3)}`;
      li.onclick = (evt) => {
        if (!evt.shiftKey) state.selected.clear();
        if (state.selected.has(p.ordinal) && evt.shiftKey) state.selected.delete(p.ordinal);
        else state.selected.add(p.ordinal);
        draw();
      };
      listEl.appendChild(li);
    }
  }

  function updateToolbar() {
    const selected = state.panels.filter((p) => state.selected.has(p.ordinal));
    const one = selected.length === 1;
    document.getElementById("split-h").disabled = !one;
    document.getElementById("split-v").disabled = !one;
    document.getElementById("merge").disabled = selected.length < 2;
    document.getElementById("delete").disabled = selected.length === 0;
    document.getElementById("up").disabled = !one;
    document.getElementById("down").disabled = !one;
    document.getElementById("undo").disabled = state.undo.length === 0;
    document.getElementById("redo").disabled = state.redo.length === 0;
    for (const id of ["mode-select", "mode-add", "mode-viewport"]) {
      document.getElementById(id).classList.toggle("active",
        state.mode === id.replace("mode-", ""));
    }
    document.getElementById("draw-hint").textContent = state.mode === "add"
      ? "Drag on the page to draw a new activation panel."
      : state.mode === "viewport"
        ? "Select a panel, then drag the effective zoom region (it must contain the activation rectangle)."
        : "Click to select; drag to move; drag a corner to resize. Shift-click to multi-select.";
  }

  function hitPanel(x, y) {
    const ordered = [...state.panels].sort((a, b) => b.ordinal - a.ordinal);
    return ordered.find((p) => inside(p.source, x, y)) || null;
  }

  function hitHandle(p, x, y, threshold) {
    for (let i = 0; i < 4; i++) {
      const [hx, hy] = handles(p)[i];
      if (Math.abs(hx - x) <= threshold && Math.abs(hy - y) <= threshold) return i;
    }
    return -1;
  }

  canvas.addEventListener("pointerdown", (evt) => {
    if (!writable || !state.img.complete) return;
    const pt = pagePoint(evt);
    canvas.setPointerCapture(evt.pointerId);
    if (state.mode === "add") {
      pushUndo();
      state.drag = { type: "draw", start: pt, current: pt };
      state.selected.clear();
      return;
    }
    const selectedPanels = state.panels.filter((p) => state.selected.has(p.ordinal));
    if (state.mode === "viewport" && selectedPanels.length === 1) {
      pushUndo();
      state.drag = { type: "viewport", start: pt, current: pt, panel: selectedPanels[0] };
      return;
    }
    const current = selectedPanels.length === 1 ? selectedPanels[0] : null;
    const threshold = 12 / Math.max(1, canvas.getBoundingClientRect().width);
    const h = current ? hitHandle(current, pt.x, pt.y, threshold) : -1;
    if (h >= 0) {
      pushUndo();
      state.drag = { type: "resize", handle: h, start: pt, panel: current, original: clone(current.source) };
      return;
    }
    const panel = hitPanel(pt.x, pt.y);
    if (panel) {
      if (evt.shiftKey) {
        if (state.selected.has(panel.ordinal)) state.selected.delete(panel.ordinal);
        else state.selected.add(panel.ordinal);
      } else if (!state.selected.has(panel.ordinal)) {
        state.selected.clear();
        state.selected.add(panel.ordinal);
      }
      pushUndo();
      state.drag = { type: "move", start: pt, panel, original: clone(panel.source), originalViewport: clone(panel.viewport || panel.source) };
    } else {
      state.selected.clear();
      state.drag = null;
    }
    draw();
  });

  canvas.addEventListener("pointermove", (evt) => {
    if (!state.drag) return;
    const pt = pagePoint(evt);
    const d = state.drag;
    d.current = pt;
    if (d.type === "draw") {
      draw();
      const s = normRect(d.start, pt);
      ctx.setLineDash([]);
      ctx.strokeStyle = "#dc2626";
      ctx.lineWidth = Math.max(2, canvas.width / 400);
      ctx.strokeRect(s.x * canvas.width, s.y * canvas.height, s.w * canvas.width, s.h * canvas.height);
      return;
    }
    if (d.type === "move") {
      const dx = pt.x - d.start.x, dy = pt.y - d.start.y;
      const s = d.original;
      d.panel.source = {
        x: clamp(s.x + dx, 0, 1 - s.w), y: clamp(s.y + dy, 0, 1 - s.h),
        w: s.w, h: s.h,
      };
      const oldV = d.originalViewport;
      d.panel.viewport = {
        x: clamp(oldV.x + dx, 0, 1 - oldV.w), y: clamp(oldV.y + dy, 0, 1 - oldV.h),
        w: oldV.w, h: oldV.h,
      };
      if (!contains(d.panel.viewport, d.panel.source)) {
        d.panel.viewport = union(d.panel.viewport, d.panel.source);
      }
      draw();
      return;
    }
    if (d.type === "resize") {
      const s = d.original;
      const x1 = pt.x, y1 = pt.y;
      let x0 = s.x, y0 = s.y, x2 = right(s), y2 = bottom(s);
      if (d.handle === 0) { x0 = Math.min(x1, x2 - 0.01); y0 = Math.min(y1, y2 - 0.01); }
      if (d.handle === 1) { x2 = Math.max(x1, x0 + 0.01); y0 = Math.min(y1, y2 - 0.01); }
      if (d.handle === 2) { x0 = Math.min(x1, x2 - 0.01); y2 = Math.max(y1, y0 + 0.01); }
      if (d.handle === 3) { x2 = Math.max(x1, x0 + 0.01); y2 = Math.max(y1, y0 + 0.01); }
      d.panel.source = { x: clamp(x0, 0, 1), y: clamp(y0, 0, 1), w: clamp(x2, 0, 1) - clamp(x0, 0, 1), h: clamp(y2, 0, 1) - clamp(y0, 0, 1) };
      d.panel.viewport = union(d.panel.viewport || d.panel.source, d.panel.source);
      draw();
      return;
    }
    if (d.type === "viewport") {
      const drawn = normRect(d.start, pt);
      d.panel.viewport = union(drawn, d.panel.source);
      draw();
    }
  });

  function finishDrag() {
    if (!state.drag) return;
    const d = state.drag;
    state.drag = null;
    if (d.type === "draw") {
      const s = normRect(d.start, d.current);
      if (s.w < 0.005 || s.h < 0.005) { draw(); return; }
      const panel = { ordinal: state.panels.length + 1, source: s, viewport: { ...s } };
      state.panels.push(panel);
      state.selected = new Set([panel.ordinal]);
      renumber();
      state.fullPage = false;
    }
    setDirty();
    renumber();
    draw();
  }

  canvas.addEventListener("pointerup", finishDrag);
  canvas.addEventListener("pointercancel", finishDrag);

  function normRect(a, b) {
    const x0 = clamp(Math.min(a.x, b.x), 0, 1), y0 = clamp(Math.min(a.y, b.y), 0, 1);
    const x1 = clamp(Math.max(a.x, b.x), 0, 1), y1 = clamp(Math.max(a.y, b.y), 0, 1);
    return { x: x0, y: y0, w: Math.max(0, x1 - x0), h: Math.max(0, y1 - y0) };
  }

  function selectedPanels() {
    return state.panels.filter((p) => state.selected.has(p.ordinal));
  }

  document.getElementById("delete").onclick = () => {
    if (!selectedPanels().length) return;
    pushUndo();
    state.panels = state.panels.filter((p) => !state.selected.has(p.ordinal));
    state.selected.clear(); renumber(); setDirty(); draw();
  };

  document.getElementById("split-h").onclick = () => {
    const p = selectedPanels()[0]; if (!p) return;
    pushUndo();
    const s = p.source, mid = s.y + s.h / 2;
    const first = { ordinal: p.ordinal, source: { ...s, h: s.h / 2 }, viewport: { ...s, h: s.h / 2 } };
    const second = { ordinal: p.ordinal + 0.5, source: { x: s.x, y: mid, w: s.w, h: s.h / 2 }, viewport: { x: s.x, y: mid, w: s.w, h: s.h / 2 } };
    state.panels = state.panels.filter((x) => x !== p).concat([first, second]);
    state.selected = new Set(); renumber(); setDirty(); draw();
  };

  document.getElementById("split-v").onclick = () => {
    const p = selectedPanels()[0]; if (!p) return;
    pushUndo();
    const s = p.source, mid = s.x + s.w / 2;
    const first = { ordinal: p.ordinal, source: { ...s, w: s.w / 2 }, viewport: { ...s, w: s.w / 2 } };
    const second = { ordinal: p.ordinal + 0.5, source: { x: mid, y: s.y, w: s.w / 2, h: s.h }, viewport: { x: mid, y: s.y, w: s.w / 2, h: s.h } };
    state.panels = state.panels.filter((x) => x !== p).concat([first, second]);
    state.selected = new Set(); renumber(); setDirty(); draw();
  };

  document.getElementById("merge").onclick = () => {
    const chosen = selectedPanels(); if (chosen.length < 2) return;
    pushUndo();
    let source = clone(chosen[0].source), viewport = clone(chosen[0].viewport || chosen[0].source);
    let ordinal = Math.min(...chosen.map((p) => p.ordinal));
    for (const p of chosen.slice(1)) {
      source = union(source, p.source); viewport = union(viewport, p.viewport || p.source);
    }
    state.panels = state.panels.filter((p) => !chosen.includes(p));
    state.panels.push({ ordinal, source, viewport });
    state.selected = new Set(); renumber(); setDirty(); draw();
  };

  function moveOrder(delta) {
    const p = selectedPanels()[0]; if (!p) return;
    pushUndo();
    renumber();
    const i = state.panels.indexOf(p);
    const j = clamp(i + delta, 0, state.panels.length - 1);
    if (i === j) { state.undo.pop(); return; }
    [state.panels[i], state.panels[j]] = [state.panels[j], state.panels[i]];
    state.panels.forEach((x, k) => { x.ordinal = k + 1; });
    state.selected = new Set([p.ordinal]); setDirty(); draw();
  }
  document.getElementById("up").onclick = () => moveOrder(-1);
  document.getElementById("down").onclick = () => moveOrder(1);

  document.getElementById("undo").onclick = () => {
    if (!state.undo.length) return;
    state.redo.push(snapshot());
    restore(state.undo.pop());
  };
  document.getElementById("redo").onclick = () => {
    if (!state.redo.length) return;
    state.undo.push(snapshot());
    restore(state.redo.pop());
  };

  document.getElementById("full-page").onclick = () => {
    pushUndo();
    state.fullPage = true; state.panels = []; state.selected.clear();
    setDirty(); draw();
  };

  for (const [id, mode] of [["mode-select", "select"], ["mode-add", "add"], ["mode-viewport", "viewport"]]) {
    document.getElementById(id).onclick = () => { state.mode = mode; draw(); };
  }

  candidateSelect.onchange = () => {
    const cand = (state.payload?.candidates || []).find((c) => c.id === candidateSelect.value);
    if (!cand) return;
    pushUndo();
    state.panels = normalizePanels(cand.panels);
    state.fullPage = state.panels.length === 0;
    state.candidateId = cand.id;
    state.selected.clear();
    setDirty(); draw();
  };

  async function loadPage(page) {
    if (!writable && state.payload === null) { /* read-only still loads */ }
    const resp = await fetch(`/api/books/${bookId}/editor?page=${page}`);
    if (!resp.ok) { statusEl.textContent = await responseError(resp); return; }
    state.payload = await resp.json();
    state.revision = state.payload.overrides_revision;
    state.panels = normalizePanels(state.payload.page.panels);
    state.fullPage = state.payload.page.full_page;
    state.approved = state.payload.page.approved;
    state.flagged = state.payload.flagged_pages || [];
    state.selected.clear();
    state.undo = []; state.redo = [];
    state.candidateId = state.payload.candidates.some((c) => c.id === "saved_override") ? "saved_override" : "automatic";
    pageInput.value = String(page);
    pageIndicator.textContent = `page ${page} / ${state.payload.book.page_count}`;
    const review = state.payload.page.review_required
      ? `review: ${(state.payload.page.review_reasons || []).join(", ")}`
      : (state.fullPage ? "intentional full page" : "no review flag");
    const approved = state.payload.book.book_approved ? " · book approved" : "";
    statusEl.textContent = `${state.payload.book.title} · ${state.payload.book.direction.toUpperCase()} · ${review}${approved}`;
    candidateSelect.innerHTML = "";
    for (const c of state.payload.candidates) {
      const opt = document.createElement("option");
      opt.value = c.id;
      opt.textContent = `${c.id} (${c.detector_version || ""})${c.warnings?.length ? " ⚠" : ""}`;
      candidateSelect.appendChild(opt);
    }
    candidateSelect.value = state.candidateId;
    document.getElementById("build-candidates").title = state.payload.candidate_store_present
      ? "Candidate store present" : "Run detectors once and cache per-page alternatives";
    setDirty(false);
    state.img = new Image();
    state.img.onload = draw;
    state.img.src = state.payload.image_url;
    draw();
  }

  async function save(queueExport, approvedOverride) {
    if (!writable) return;
    const payload = {
      panels: state.fullPage ? [] : state.panels.map((p) => ({
        ordinal: p.ordinal, source: p.source, viewport: p.viewport || p.source,
      })),
      full_page: state.fullPage,
      approved: approvedOverride === undefined ? state.approved : approvedOverride,
      candidate_id: state.candidateId,
      revision: state.revision,
      queue_export: !!queueExport,
    };
    saveStatus.textContent = "Saving…";
    const resp = await fetch(`/api/books/${bookId}/editor/page/${pageInput.value}`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      saveStatus.textContent = `Save failed: ${await responseError(resp)}`;
      return;
    }
    const data = await resp.json();
    state.revision = data.revision;
    if (approvedOverride !== undefined) state.approved = approvedOverride;
    setDirty(false);
    saveStatus.textContent = data.job_id ? `Saved; re-export queued (#${data.job_id})` : "Saved";
  }
  document.getElementById("save").onclick = () => save(false);
  document.getElementById("save-export").onclick = () => save(true);
  document.getElementById("approve-page").onclick = () => save(false, true);

  document.getElementById("reset-page").onclick = async () => {
    if (!writable) return;
    const resp = await fetch(`/api/books/${bookId}/editor/page/${pageInput.value}/reset`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify({ revision: state.revision, queue_export: false }),
    });
    if (!resp.ok) { saveStatus.textContent = `Reset failed: ${await responseError(resp)}`; return; }
    await loadPage(Number(pageInput.value));
    saveStatus.textContent = "Reset to automatic detection";
  };

  document.getElementById("approve-book").onclick = async () => {
    if (!writable) return;
    const resp = await fetch(`/api/books/${bookId}/editor/approve-book`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify({ revision: state.revision, queue_export: false, confirm: true }),
    });
    if (!resp.ok) { saveStatus.textContent = `Approve failed: ${await responseError(resp)}`; return; }
    const data = await resp.json(); state.revision = data.revision;
    saveStatus.textContent = "Whole book approved; re-export when ready";
  };

  document.getElementById("build-candidates").onclick = async () => {
    if (!writable) return;
    saveStatus.textContent = "Running detectors once…";
    const resp = await fetch(`/api/books/${bookId}/editor/build-candidates`, {
      method: "POST", headers: { "X-CSRF-Token": csrfToken },
    });
    if (!resp.ok) { saveStatus.textContent = `Candidate build failed: ${await responseError(resp)}`; return; }
    await loadPage(Number(pageInput.value));
    saveStatus.textContent = "Detector candidates cached";
  };

  pageInput.onchange = () => loadPage(clamp(Number(pageInput.value) || 1, 1, state.payload?.book.page_count || 1));
  function jumpFlagged(delta) {
    if (!state.flagged.length) return;
    const current = Number(pageInput.value);
    let idx = state.flagged.findIndex((p) => p >= current);
    if (idx < 0) idx = delta > 0 ? 0 : state.flagged.length - 1;
    else idx = (idx + delta + state.flagged.length) % state.flagged.length;
    loadPage(state.flagged[idx]);
  }
  document.getElementById("prev-flagged").onclick = () => jumpFlagged(-1);
  document.getElementById("next-flagged").onclick = () => jumpFlagged(1);

  function closePreview() {
    previewModal.classList.add("hidden");
    previewModal.setAttribute("aria-hidden", "true");
    if (lastFocused) lastFocused.focus();
  }
  document.getElementById("preview").onclick = () => {
    if (!state.img.complete) return;
    lastFocused = document.activeElement;
    state.previewIndex = 0;
    previewModal.classList.remove("hidden");
    previewModal.setAttribute("aria-hidden", "false");
    document.getElementById("preview-close").focus();
    drawPreview();
  };
  document.getElementById("preview-close").onclick = closePreview;
  previewModal.addEventListener("click", (event) => {
    if (event.target === previewModal) closePreview();
  });
  document.addEventListener("keydown", (event) => {
    if (previewModal.classList.contains("hidden")) return;
    if (event.key === "Escape") { event.preventDefault(); closePreview(); return; }
    if (event.key !== "Tab") return;
    const focusable = [...previewModal.querySelectorAll("button, [href], input, select, [tabindex]:not([tabindex='-1'])")]
      .filter((el) => !el.disabled);
    if (!focusable.length) return;
    const first = focusable[0], last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  document.getElementById("preview-prev").onclick = () => { state.previewIndex = Math.max(0, state.previewIndex - 1); drawPreview(); };
  document.getElementById("preview-next").onclick = () => { state.previewIndex = Math.min(state.panels.length - 1, state.previewIndex + 1); drawPreview(); };

  function drawPreview() {
    previewCanvas.width = 900; previewCanvas.height = 620;
    pctx.fillStyle = "#111827"; pctx.fillRect(0, 0, 900, 620);
    if (!state.panels.length) {
      pctx.fillStyle = "#e5e7eb"; pctx.font = "22px sans-serif"; pctx.textAlign = "center";
      pctx.fillText(state.fullPage ? "Intentional full-page illustration" : "No panels", 450, 310);
      document.getElementById("preview-label").textContent = "—";
      return;
    }
    const panel = state.panels[state.previewIndex];
    const v = panel.viewport || panel.source;
    const img = state.img;
    const sx = v.x * img.naturalWidth, sy = v.y * img.naturalHeight;
    const sw = v.w * img.naturalWidth, sh = v.h * img.naturalHeight;
    const scale = Math.min(880 / sw, 580 / sh);
    const dw = sw * scale, dh = sh * scale;
    pctx.drawImage(img, sx, sy, sw, sh, (900 - dw) / 2, 20, dw, dh);
    pctx.strokeStyle = "#93c5fd"; pctx.lineWidth = 2;
    pctx.strokeRect((900 - dw) / 2, 20, dw, dh);
    document.getElementById("preview-label").textContent =
      `panel ${panel.ordinal} / ${state.panels.length} · effective viewport x${v.x.toFixed(3)} y${v.y.toFixed(3)} w${v.w.toFixed(3)} h${v.h.toFixed(3)}`;
  }

  if (!writable) {
    root.querySelectorAll("button, input, select").forEach((el) => { el.disabled = true; });
    saveStatus.textContent = "Read-only: log in as administrator to edit panels.";
  }
  window.addEventListener("beforeunload", (evt) => {
    if (state.dirty) { evt.preventDefault(); evt.returnValue = ""; }
  });
  setBusy(true);
  loadPage(Math.max(1, Number(root.dataset.page) || 1)).finally(() => setBusy(false));
})();
