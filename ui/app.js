(() => {
  const TOKEN = document.body.dataset.token || "";
  const FIELDS = [
    ["name", "Employee Name", "span-6"],
    ["designation", "Designation", "span-4"],
    ["ecpf_no", "ECPF No", "span-2"],
    ["dob", "Date of Birth", "span-2"],
    ["blood_group", "Blood Group", "span-2"],
    ["aadhaar_no", "Aadhaar No", "span-2"],
    ["contact_no1", "Contact No 1", "span-3"],
    ["contact_no2", "Contact No 2", "span-3"],
    ["address_line1", "Address Line 1", "span-6"],
    ["address_line2", "Address Line 2", "span-6"],
    ["address_taluk", "Taluk", "span-2"],
    ["address_district", "District", "span-2"],
    ["address_pincode", "PIN Code", "span-2"],
  ];

  const state = {
    queue: { items: [], active_id: null, settings: {}, effective_export_dir: "" },
    filter: "ALL",
    zoom: 1,
    rotation: 0,
    side: "front",
    viewMode: "split",
    batchFormat: "svg",
    lastSavedFile: "",
    lastSavedDir: "",
    drag: null,
    drafts: {}, // item id -> fields typed but not yet stored by the server
    formId: null, // item whose values the form is showing
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function setStatus(msg) {
    $("status-msg").textContent = msg;
  }

  function showDownloadFeedback(msg, isError = false, hasFile = false) {
    const box = $("download-feedback");
    $("download-feedback-msg").textContent = msg;
    box.classList.toggle("is-error", isError);
    $("download-feedback-actions").hidden = isError || !hasFile;
    if ($("btn-save-as")) $("btn-save-as").hidden = !window.pywebview;
    box.hidden = false;
  }

  function hideDownloadFeedback() {
    $("download-feedback").hidden = true;
  }

  function clearFieldErrors() {
    document.querySelectorAll("#fields-grid input.invalid").forEach((el) => el.classList.remove("invalid"));
    document.querySelectorAll("#fields-grid .field-error").forEach((el) => (el.textContent = ""));
  }

  function applyFieldIssues(issues) {
    clearFieldErrors();
    if (!issues || typeof issues !== "object") return false;
    const entries = Object.entries(issues);
    if (!entries.length) return false;
    let firstInput = null;
    for (const [key, msg] of entries) {
      const input = $(`f-${key}`);
      const err = $(`err-${key}`);
      if (input) {
        input.classList.add("invalid");
        if (!firstInput) firstInput = input;
      }
      if (err) err.textContent = msg;
    }
    if (firstInput) {
      firstInput.focus();
      firstInput.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    return true;
  }

  function triggerBrowserDownload(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  async function api(url, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (opts.method && opts.method !== "GET") {
      headers["X-Session-Token"] = TOKEN;
    }
    const res = await fetch(url, { ...opts, headers });
    if (!res.ok) {
      let err = `HTTP ${res.status}`;
      let payload = {};
      try {
        payload = await res.json();
        err = payload.error || err;
      } catch {}
      const error = new Error(err);
      error.status = res.status;
      error.payload = payload;
      throw error;
    }
    return res;
  }

  function activeItem() {
    return state.queue.items.find((x) => x.id === state.queue.active_id) || null;
  }

  // Every server reply goes through here, so it can never wipe unsaved typing.
  function setQueue(queue) {
    if ((queue.rev || 0) < (state.queue.rev || 0)) return; // a slow, older reply
    state.queue = { ...queue, effective_export_dir: queue.effective_export_dir || state.queue.effective_export_dir };
    for (const item of state.queue.items) {
      Object.assign(item.record, state.drafts[item.id]);
      if (state.drag && state.drag.id === item.id) item[`${state.drag.kind}_crop`] = state.drag.next;
    }
  }

  let draftTimer = 0;
  function scheduleDraftSave() {
    clearTimeout(draftTimer);
    draftTimer = setTimeout(() => {
      flushDrafts().then(render, (err) => setStatus(`Not saved yet: ${err.message}`));
    }, 500);
  }

  // Sends only what changed, so a save can't blank out values OCR has just filled in.
  async function postSave(item, extra = {}) {
    const sent = { ...state.drafts[item.id] };
    const res = await api("/api/queue/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id: item.id,
        record: sent,
        ...extra,
      }),
    });
    const data = await res.json();
    const draft = state.drafts[item.id] || {};
    // Keep anything typed while the request was on its way.
    for (const key of Object.keys(draft)) if (draft[key] === sent[key]) delete draft[key];
    if (!Object.keys(draft).length) delete state.drafts[item.id];
    setQueue(data.queue);
    return data.item;
  }

  async function flushDrafts() {
    clearTimeout(draftTimer);
    for (const id of Object.keys(state.drafts)) {
      const item = state.queue.items.find((x) => x.id === id);
      if (item) await postSave(item);
      else delete state.drafts[id];
    }
  }

  async function selectItem(id) {
    await flushDrafts();
    const res = await api("/api/queue/select", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    setQueue(await res.json());
  }

  // The preview is the same drawing the server exports, so the two cannot differ.
  let previewKey = "";
  let previewBusy = false;
  async function renderCards(item) {
    const body = JSON.stringify(
      item ? { id: item.id, record: item.record, branch: item.branch, card_color: item.card_color, v: item.updated_at } : {}
    );
    if (previewBusy || body === previewKey) return; // when busy, the running request re-checks below
    previewBusy = true;
    previewKey = body;
    try {
      const res = await api("/api/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body });
      const card = await res.json();
      const now = activeItem();
      if ((now && now.id) === (item && item.id)) {
        $("svg-front").innerHTML = card.front;
        $("svg-back").innerHTML = card.back;
        if (item) $("card-color").value = card.card_color;
      }
    } catch (err) {
      previewKey = "";
      setStatus(`Preview not updated: ${err.message}`);
      return;
    } finally {
      previewBusy = false;
    }
    renderCards(activeItem()); // catch up with anything typed meanwhile
  }

  function buildForm() {
    $("fields-grid").innerHTML = FIELDS.map(
      ([key, label, span]) => `
      <div class="field ${span}">
        <label for="f-${key}">${label}</label>
        <input id="f-${key}" name="${key}" data-field="${key}" type="text" />
        <span class="field-error" id="err-${key}"></span>
      </div>`
    ).join("");

    const inputs = Array.from($("fields-grid").querySelectorAll("input"));
    inputs.forEach((input, idx) => {
      input.addEventListener("input", () => {
        input.classList.remove("invalid");
        const err = $(`err-${input.dataset.field}`);
        if (err) err.textContent = "";
        const item = activeItem();
        if (!item) return;
        item.record[input.dataset.field] = input.value;
        (state.drafts[item.id] ||= {})[input.dataset.field] = input.value;
        renderCards(item);
        scheduleDraftSave();
      });
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing) {
          e.preventDefault();
          const next = inputs[idx + 1];
          if (next) next.focus();
          else saveActive(true).catch((err) => setStatus(err.message));
        }
      });
      input.addEventListener("focus", () => highlightRegion(input.dataset.field));
      input.addEventListener("blur", () => {
        $("region-highlight").hidden = true;
        const item = activeItem();
        if (item && item.id === state.formId) input.value = item.record[input.dataset.field] || "";
      });
    });
  }

  function highlightRegion(field) {
    const item = activeItem();
    const regions = item && item.extraction && item.extraction.regions;
    const box = regions && regions[field];
    const el = $("region-highlight");
    if (!box || box.length !== 4) {
      el.hidden = true;
      return;
    }
    el.style.left = `${box[0] * 100}%`;
    el.style.top = `${box[1] * 100}%`;
    el.style.width = `${box[2] * 100}%`;
    el.style.height = `${box[3] * 100}%`;
    el.hidden = false;
  }

  function clamp01(n) {
    return Math.max(0, Math.min(1, n));
  }

  function applyBox(el, box) {
    if (!el || !box || box.length !== 4) return;
    el.style.left = `${box[0] * 100}%`;
    el.style.top = `${box[1] * 100}%`;
    el.style.width = `${box[2] * 100}%`;
    el.style.height = `${box[3] * 100}%`;
  }

  function renderCrops(item) {
    const photo = $("crop-photo");
    const sig = $("crop-signature");
    if (!item) {
      photo.hidden = true;
      sig.hidden = true;
      return;
    }
    photo.hidden = false;
    sig.hidden = false;
    applyBox(photo, item.photo_crop);
    applyBox(sig, item.signature_crop);
  }

  function clientToFrac(evt) {
    const stage = $("scan-stage");
    const w = stage.offsetWidth || 1;
    const h = stage.offsetHeight || 1;
    const rect = stage.getBoundingClientRect();
    let x = evt.clientX - (rect.left + rect.width / 2);
    let y = evt.clientY - (rect.top + rect.height / 2);
    x /= state.zoom || 1;
    y /= state.zoom || 1;
    const rad = (-(state.rotation || 0) * Math.PI) / 180;
    const cos = Math.cos(rad);
    const sin = Math.sin(rad);
    const rx = x * cos - y * sin;
    const ry = x * sin + y * cos;
    return [clamp01(rx / w + 0.5), clamp01(ry / h + 0.5)];
  }

  function constrainBox(box) {
    const min = 0.02;
    let [x, y, w, h] = box.map(Number);
    w = Math.max(min, w);
    h = Math.max(min, h);
    x = clamp01(x);
    y = clamp01(y);
    if (x + w > 1) w = 1 - x;
    if (y + h > 1) h = 1 - y;
    return [x, y, Math.max(min, w), Math.max(min, h)];
  }

  function resizeBox(orig, handle, dx, dy) {
    let [x, y, w, h] = orig;
    if (handle.includes("w")) {
      const nx = x + dx;
      w = w - dx;
      x = nx;
    }
    if (handle.includes("e")) w += dx;
    if (handle.includes("n")) {
      const ny = y + dy;
      h = h - dy;
      y = ny;
    }
    if (handle.includes("s")) h += dy;
    return constrainBox([x, y, w, h]);
  }

  async function persistCrop(drag) {
    const res = await api("/api/crops", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id: drag.id,
        [`${drag.kind}_crop`]: drag.next,
      }),
    });
    const data = await res.json();
    setQueue(data.queue);
    render();
  }

  function bindCropBox(el) {
    el.addEventListener("pointerdown", (e) => {
      const item = activeItem();
      if (!item) return;
      e.preventDefault();
      e.stopPropagation();
      el.setPointerCapture(e.pointerId);
      $("scan-stage").classList.add("dragging");
      const handle = e.target.dataset.handle || "move";
      state.drag = {
        id: item.id,
        next: null,
        kind: el.dataset.kind,
        handle,
        start: clientToFrac(e),
        box: [...(el.dataset.kind === "photo" ? item.photo_crop : item.signature_crop)],
      };
      state.drag.next = state.drag.box;
    });
    el.addEventListener("pointermove", (e) => {
      if (!state.drag || state.drag.kind !== el.dataset.kind) return;
      const item = activeItem();
      if (!item) return;
      const [x, y] = clientToFrac(e);
      const dx = x - state.drag.start[0];
      const dy = y - state.drag.start[1];
      let next;
      if (state.drag.handle === "move") {
        next = constrainBox([state.drag.box[0] + dx, state.drag.box[1] + dy, state.drag.box[2], state.drag.box[3]]);
      } else {
        next = resizeBox(state.drag.box, state.drag.handle, dx, dy);
      }
      if (state.drag.kind === "photo") item.photo_crop = next;
      else item.signature_crop = next;
      state.drag.next = next;
      applyBox(el, next);
    });
    el.addEventListener("pointerup", () => {
      const drag = state.drag;
      if (!drag) return;
      state.drag = null;
      $("scan-stage").classList.remove("dragging");
      if (drag.next === drag.box) return; // a click, not a move
      persistCrop(drag).catch((err) => setStatus(err.message));
    });
  }

  function warnMissingMedia(item) {
    const missing = [];
    if (!item.has_photo) missing.push("photo");
    if (!item.has_signature) missing.push("holder signature");
    if (!missing.length) return true;
    return window.confirm(`This card is missing a ${missing.join(" and ")}. Download anyway?`);
  }

  function updateBatchButton() {
    const list = state.queue.items || [];
    const exportable = list.filter((x) => x.status === "REVIEWED" || x.status === "EXPORTED").length;
    const fmtLabel = state.batchFormat === "jpg" ? "JPEG" : "SVG";
    $("btn-export-all").disabled = exportable === 0;
    $("btn-export-all").textContent = exportable
      ? `Download All ${fmtLabel} (${exportable})`
      : `Download All ${fmtLabel} (ZIP)`;
  }

  function renderQueue() {
    const list = state.queue.items || [];
    const filtered = state.filter === "ALL" ? list : list.filter((x) => x.status === state.filter);
    $("queue-summary").textContent = `${list.length} items`;
    updateBatchButton();

    $("queue-list").innerHTML = filtered
      .map(
        (item) => `
      <div class="queue-item ${item.id === state.queue.active_id ? "active" : ""}" data-id="${item.id}">
        <div class="queue-item-top">
          <span class="queue-name">${esc((item.record && item.record.name) || item.filename)}</span>
        </div>
        <div class="queue-meta">
          <span>${esc(item.status.replaceAll("_", " "))}</span>
          <span class="mono">${esc(item.branch.toUpperCase())}</span>
        </div>
      </div>`
      )
      .join("");

    $("queue-list").querySelectorAll(".queue-item").forEach((el) => {
      el.addEventListener("click", async () => {
        try {
          await selectItem(el.dataset.id);
          clearFieldErrors();
          hideDownloadFeedback();
          render();
        } catch (err) {
          setStatus(err.message);
        }
      });
    });
  }

  function renderActive() {
    const item = activeItem();
    const effectiveDir = state.queue.effective_export_dir || "";
    const configuredDir = (state.queue.settings && state.queue.settings.output_dir) || "";
    $("export-dir").value = configuredDir || effectiveDir;

    const disabled = !item;
    $("btn-normalize").disabled = disabled;
    $("btn-save-review").disabled = disabled;
    $("btn-download-svg").disabled = disabled;
    $("btn-download-jpg").disabled = disabled;

    // Only protect the field being typed in while the same form stays open.
    const sameForm = Boolean(item) && state.formId === item.id;
    state.formId = item ? item.id : null;

    if (!item) {
      $("scan-empty").hidden = false;
      $("scan-stage").hidden = true;
      $("scan-img").removeAttribute("src");
      $("scan-title").textContent = "Source Scan";
      FIELDS.forEach(([key]) => {
        const el = $(`f-${key}`);
        if (el) el.value = "";
      });
      renderCrops(null);
      renderCards(null);
      return;
    }

    $("scan-title").textContent = item.filename;
    $("scan-empty").hidden = true;
    $("scan-stage").hidden = false;
    $("scan-img").src = `/api/media/${item.id}/scan`;
    state.rotation = item.rotation || 0;
    applyTransform();

    document.querySelectorAll(".branch-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.branch === item.branch);
    });
    $("card-color").value = item.card_color || "blue";

    FIELDS.forEach(([key]) => {
      const el = $(`f-${key}`);
      if (el && !(sameForm && document.activeElement === el)) {
        el.value = (item.record && item.record[key]) || "";
      }
    });
    renderCrops(item);
    renderCards(item);
  }

  function applyTransform() {
    $("zoom-label").textContent = `${Math.round(state.zoom * 100)}%`;
    $("scan-stage").style.transform = `scale(${state.zoom}) rotate(${state.rotation}deg)`;
  }

  function render() {
    renderQueue();
    renderActive();
  }

  async function saveActive(markReviewed = false, silent = false, extra = {}) {
    const item = activeItem();
    if (!item) return null;
    clearTimeout(draftTimer);
    let saved;
    try {
      saved = await postSave(item, { ...extra, mark_reviewed: markReviewed });
    } catch (err) {
      if (markReviewed) {
        // Persist draft & retrieve exact field issues so we can highlight them cleanly.
        const draft = await postSave(item);
        render();
        applyFieldIssues(draft && draft.issues);
      }
      throw err;
    }
    if (!silent) {
      setStatus(markReviewed ? "Saved & marked reviewed" : "Normalized fields saved");
    }
    if (markReviewed) {
      clearFieldErrors();
      const next = state.queue.items.find((x) => x.status === "READY_FOR_REVIEW");
      if (next) await selectItem(next.id);
    }
    render();
    return saved;
  }

  async function downloadCurrent(format) {
    const item = activeItem();
    if (!item) return;
    const svgBtn = $("btn-download-svg");
    const jpgBtn = $("btn-download-jpg");
    svgBtn.disabled = true;
    jpgBtn.disabled = true;
    hideDownloadFeedback();

    try {
      const savedItem = await saveActive(false, true);
      if (savedItem && savedItem.issues && Object.keys(savedItem.issues).length > 0) {
        applyFieldIssues(savedItem.issues);
        showDownloadFeedback("Fix the highlighted field(s) before downloading.", true);
        setStatus("Fix highlighted fields before downloading");
        return;
      }

      const freshItem = activeItem() || item;
      if (!warnMissingMedia(freshItem)) return;

      const side = $("download-side")?.value || "sheet";
      const kind = `${side}_${format}`;
      const dpi = Number($("export-dpi")?.value || 600);
      setStatus(format === "svg" ? `Downloading ${side} SVG...` : `Downloading ${side} JPEG @ ${dpi} DPI...`);

      const res = await api("/api/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: freshItem.id, kind, dpi, confirm_missing_media: true }),
      });

      const fname = decodeURIComponent(res.headers.get("X-Filename") || `${side}.${format}`);
      const savedTo = decodeURIComponent(res.headers.get("X-Saved-To") || "");
      const savedFile = decodeURIComponent(res.headers.get("X-Saved-File") || "");
      const blob = await res.blob();

      if (!window.pywebview) {
        triggerBrowserDownload(blob, fname);
      }

      state.lastSavedFile = savedFile;
      state.lastSavedDir = savedTo;
      clearFieldErrors();
      showDownloadFeedback(
        savedTo ? `Saved ${fname} in ${savedTo}` : `Downloaded ${fname}`,
        false,
        Boolean(savedFile)
      );
      setStatus(savedTo ? `Downloaded ${fname} to ${savedTo}` : `Downloaded ${fname}`);
      await refreshQueue();
    } catch (e) {
      if (e.status === 422 && e.payload && e.payload.issues) {
        applyFieldIssues(e.payload.issues);
        showDownloadFeedback("Fix the highlighted field(s) before downloading.", true);
      } else {
        showDownloadFeedback(e.message || "Download failed", true);
      }
      setStatus(e.message || "Download failed");
    } finally {
      const hasItem = Boolean(activeItem());
      svgBtn.disabled = !hasItem;
      jpgBtn.disabled = !hasItem;
    }
  }

  async function refreshQueue() {
    const res = await api("/api/queue");
    setQueue(await res.json());
    render();
  }

  function setRightView(mode) {
    state.viewMode = mode;
    const body = $("visual-body");
    body.classList.remove("mode-split", "mode-scan", "mode-card");
    body.classList.add(`mode-${mode}`);
    ["view-split", "view-scan", "view-card"].forEach((id) => {
      $(id).classList.toggle("active", $(id).dataset.view === mode);
    });
  }

  function bindEvents() {
    $("btn-import").addEventListener("click", () => $("file-input").click());
    $("btn-biodata-form").addEventListener("click", async () => {
      const btn = $("btn-biodata-form");
      btn.disabled = true;
      setStatus("Preparing A4 Bio-Data Form PDF...");
      try {
        const res = await api("/api/biodata-form", { method: "POST", body: "{}" });
        const fname = decodeURIComponent(res.headers.get("X-Filename") || "TNCSC_Employee_Bio_Data_Form.pdf");
        const savedTo = decodeURIComponent(res.headers.get("X-Saved-To") || "");
        const savedFile = decodeURIComponent(res.headers.get("X-Saved-File") || "");
        const blob = await res.blob();
        if (!window.pywebview) {
          triggerBrowserDownload(blob, fname);
        }
        state.lastSavedFile = savedFile;
        state.lastSavedDir = savedTo;
        showDownloadFeedback(
          savedTo ? `Saved ${fname} in ${savedTo}` : `Downloaded ${fname}`,
          false,
          Boolean(savedFile)
        );
        setStatus(savedTo ? `Bio-Data Form saved to ${savedTo}` : `Downloaded ${fname}`);
        if (window.pywebview && savedFile) {
          await api("/api/open-path", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path: savedFile, reveal: false }),
          });
        }
      } catch (err) {
        setStatus(err.message || "Failed to generate Bio-Data Form");
      } finally {
        btn.disabled = false;
      }
    });
    $("btn-clear-cache").addEventListener("click", async () => {
      const count = (state.queue.items || []).length;
      const promptMsg = count
        ? `Clear ${count} item(s) and cached scans from session memory?\n\nFiles already saved in your download folder will not be deleted.`
        : "Clear cached session files from app memory?";
      if (!window.confirm(promptMsg)) return;
      const btn = $("btn-clear-cache");
      btn.disabled = true;
      try {
        const res = await api("/api/cache/clear", { method: "POST", body: "{}" });
        const data = await res.json();
        clearTimeout(draftTimer);
        state.drafts = {};
        setQueue(data.queue);
        state.filter = "ALL";
        state.zoom = 1;
        state.rotation = 0;
        state.lastSavedFile = "";
        state.lastSavedDir = "";
        $("filter-row").querySelectorAll(".filter-btn").forEach((b) => {
          b.classList.toggle("active", b.dataset.filter === "ALL");
        });
        clearFieldErrors();
        hideDownloadFeedback();
        applyTransform();
        render();
        setStatus(`Cleared session cache (${data.cleared_items} item(s), ${data.cleared_files} cached entry/entries)`);
      } catch (err) {
        setStatus(err.message || "Failed to clear cache");
      } finally {
        btn.disabled = false;
      }
    });
    $("file-input").addEventListener("change", async (e) => {
      const files = Array.from(e.target.files || []);
      if (!files.length) return;
      let shown = false;
      const failed = [];
      for (const file of files) {
        setStatus(`Importing ${file.name}...`);
        try {
          const res = await api("/api/import-batch", {
            method: "POST",
            headers: { "X-Filename": encodeURIComponent(file.name) },
            body: file,
          });
          const data = await res.json();
          setQueue(data.queue);
          if (!shown && data.imported_ids.length) {
            shown = true;
            await selectItem(data.imported_ids[0]);
            clearFieldErrors();
            hideDownloadFeedback();
          }
          render();
        } catch (err) {
          failed.push(`${file.name} (${err.message})`);
        }
      }
      e.target.value = "";
      setStatus(
        failed.length
          ? `Could not import: ${failed.join(", ")}`
          : `Imported ${files.length} file(s); background OCR running`
      );
    });

    document.querySelectorAll(".branch-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = activeItem();
        if (!item) return;
        item.branch = btn.dataset.branch;
        saveActive(false, false, { branch: item.branch }).catch((err) => setStatus(err.message));
      });
    });

    $("filter-row").querySelectorAll(".filter-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.filter = btn.dataset.filter;
        $("filter-row").querySelectorAll(".filter-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderQueue();
      });
    });

    ["view-split", "view-scan", "view-card"].forEach((id) => {
      $(id).addEventListener("click", () => setRightView($(id).dataset.view));
    });

    ["batch-fmt-svg", "batch-fmt-jpg"].forEach((id) => {
      $(id).addEventListener("click", () => {
        state.batchFormat = $(id).dataset.fmt;
        ["batch-fmt-svg", "batch-fmt-jpg"].forEach((bid) => {
          $(bid).classList.toggle("active", $(bid).dataset.fmt === state.batchFormat);
        });
        updateBatchButton();
      });
    });

    $("side-front").addEventListener("click", () => {
      state.side = "front";
      $("side-front").classList.add("active");
      $("side-back").classList.remove("active");
      $("card-flip").classList.remove("flipped");
    });
    $("side-back").addEventListener("click", () => {
      state.side = "back";
      $("side-back").classList.add("active");
      $("side-front").classList.remove("active");
      $("card-flip").classList.add("flipped");
    });

    $("card-color").addEventListener("change", () => {
      const item = activeItem();
      if (!item) return;
      item.card_color = $("card-color").value;
      saveActive(false, false, { card_color: item.card_color }).catch((err) => setStatus(err.message));
    });
    $("btn-normalize").addEventListener("click", () => saveActive(false).catch((err) => setStatus(err.message)));
    $("btn-save-review").addEventListener("click", () => saveActive(true).catch((err) => setStatus(err.message)));
    $("btn-zoom-in").addEventListener("click", () => { state.zoom = Math.min(2.5, state.zoom + 0.2); applyTransform(); });
    $("btn-zoom-out").addEventListener("click", () => { state.zoom = Math.max(0.5, state.zoom - 0.2); applyTransform(); });
    $("btn-rotate").addEventListener("click", () => {
      state.rotation = (state.rotation + 90) % 360;
      applyTransform();
      const item = activeItem();
      if (item) {
        item.rotation = state.rotation;
        saveActive(false, false, { rotation: item.rotation }).catch((err) => setStatus(err.message));
      }
    });

    bindCropBox($("crop-photo"));
    bindCropBox($("crop-signature"));

    async function replaceMedia(kind, file) {
      const item = activeItem();
      if (!item || !file) return;
      setStatus(`Replacing ${kind}...`);
      const res = await api("/api/media/replace", {
        method: "POST",
        headers: { "X-Item-Id": item.id, "X-Kind": kind, "X-Filename": file.name },
        body: file,
      });
      setQueue(await res.json());
      render();
      setStatus(`Replaced ${kind}`);
    }
    $("photo-replace").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      if (!file) return;
      try { await replaceMedia("photo", file); } catch (err) { setStatus(err.message); }
    });
    $("sig-replace").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      e.target.value = "";
      if (!file) return;
      try { await replaceMedia("signature", file); } catch (err) { setStatus(err.message); }
    });

    $("btn-browse").addEventListener("click", async () => {
      try {
        const res = await api("/api/choose-folder", { method: "POST", body: "{}" });
        const data = await res.json();
        if (data.path) {
          state.queue.settings = data.settings;
          state.queue.effective_export_dir = data.effective_export_dir || data.path;
          $("export-dir").value = data.path;
          setStatus(`Download folder set to ${data.path}`);
        }
      } catch (err) {
        setStatus(err.message);
      }
    });

    $("btn-open-folder").addEventListener("click", async () => {
      try {
        await api("/api/open-path", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: $("export-dir").value || state.lastSavedDir, reveal: false }),
        });
      } catch (err) {
        setStatus(err.message);
      }
    });

    $("btn-open-file").addEventListener("click", async () => {
      if (!state.lastSavedFile) return;
      try {
        await api("/api/open-path", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: state.lastSavedFile, reveal: false }),
        });
      } catch (err) {
        setStatus(err.message);
      }
    });

    $("btn-reveal-file").addEventListener("click", async () => {
      if (!state.lastSavedFile) return;
      try {
        await api("/api/open-path", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: state.lastSavedFile, reveal: true }),
        });
      } catch (err) {
        setStatus(err.message);
      }
    });

    $("btn-save-as").addEventListener("click", async () => {
      if (!state.lastSavedFile) return;
      try {
        const res = await api("/api/save-as", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ source_path: state.lastSavedFile }),
        });
        const data = await res.json();
        if (data.saved && data.path) {
          setStatus(`Saved copy to ${data.path}`);
          showDownloadFeedback(`Saved copy to ${data.path}`, false, true);
          state.lastSavedFile = data.path;
        }
      } catch (err) {
        setStatus(err.message);
      }
    });

    $("btn-download-svg").addEventListener("click", () => downloadCurrent("svg"));
    $("btn-download-jpg").addEventListener("click", () => downloadCurrent("jpg"));

    $("btn-export-all").addEventListener("click", async () => {
      const btn = $("btn-export-all");
      btn.disabled = true;
      try {
        await flushDrafts();
        const missing = (state.queue.items || []).filter(
          (x) => (x.status === "REVIEWED" || x.status === "EXPORTED") && (!x.has_photo || !x.has_signature)
        );
        if (missing.length && !window.confirm(`${missing.length} reviewed card(s) are missing a photo and/or signature. Download anyway?`)) {
          return;
        }
        const fmt = state.batchFormat;
        const dpi = Number($("export-dpi")?.value || 600);
        setStatus(fmt === "svg" ? "Downloading batch SVG ZIP..." : `Downloading batch JPEG ZIP @ ${dpi} DPI...`);
        const res = await api("/api/export-all", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ format: fmt, dpi }),
        });
        const fname = decodeURIComponent(res.headers.get("X-Filename") || `TNCSC_Reviewed_Batch_${fmt.toUpperCase()}.zip`);
        const savedTo = decodeURIComponent(res.headers.get("X-Saved-To") || "");
        const savedFile = decodeURIComponent(res.headers.get("X-Saved-File") || "");
        const blob = await res.blob();

        if (!window.pywebview) {
          triggerBrowserDownload(blob, fname);
        }

        state.lastSavedFile = savedFile;
        state.lastSavedDir = savedTo;
        showDownloadFeedback(
          savedTo ? `Saved ${fname} in ${savedTo}` : `Downloaded ${fname}`,
          false,
          Boolean(savedFile)
        );
        setStatus(savedTo ? `Batch downloaded to ${savedTo}` : "Batch ZIP downloaded");
        await refreshQueue();
      } catch (e) {
        showDownloadFeedback(e.message || "Batch download failed", true);
        setStatus(e.message);
      } finally {
        updateBatchButton();
      }
    });

    $("btn-check-update").addEventListener("click", async () => {
      setStatus("Checking GitHub Releases...");
      try {
        const res = await api("/api/update/check");
        const data = await res.json();
        setStatus(data.update_available ? `Update available: v${data.latest_version}` : `Up to date (v${data.current_version})`);
      } catch {
        setStatus("Unable to reach update server");
      }
    });

    const DEFAULT_LAYOUT = { queueW: 220, midRatio: 0.59, previewH: 280, uiScale: 1 };

    function loadLayout() {
      try {
        return { ...DEFAULT_LAYOUT, ...JSON.parse(localStorage.getItem("tncsc_layout_prefs") || "{}") };
      } catch {
        return { ...DEFAULT_LAYOUT };
      }
    }

    function saveLayout(prefs) {
      try {
        localStorage.setItem("tncsc_layout_prefs", JSON.stringify(prefs));
      } catch {}
    }

    const layout = loadLayout();

    function applyLayout() {
      const root = document.documentElement;
      const clampedScale = Math.max(0.75, Math.min(1.35, Number(layout.uiScale) || 1));
      const clampedQueue = Math.max(170, Math.min(360, Number(layout.queueW) || 220));
      const clampedRatio = Math.max(0.35, Math.min(0.72, Number(layout.midRatio) || 0.59));
      const clampedPreview = Math.max(165, Math.min(540, Number(layout.previewH) || 280));
      layout.uiScale = Math.round(clampedScale * 100) / 100;
      layout.queueW = Math.round(clampedQueue);
      layout.midRatio = clampedRatio;
      layout.previewH = Math.round(clampedPreview);
      root.style.setProperty("--ui-scale", String(layout.uiScale));
      root.style.setProperty("--queue-w", `${layout.queueW}px`);
      root.style.setProperty("--mid-fr", `${layout.midRatio.toFixed(4)}fr`);
      root.style.setProperty("--right-fr", `${(1 - layout.midRatio).toFixed(4)}fr`);
      root.style.setProperty("--preview-h", `${layout.previewH}px`);
      $("btn-ui-zoom-reset").textContent = `${Math.round(layout.uiScale * 100)}%`;
      saveLayout(layout);
    }

    applyLayout();

    $("btn-ui-zoom-out").addEventListener("click", () => {
      layout.uiScale = Math.max(0.75, layout.uiScale - 0.05);
      applyLayout();
    });
    $("btn-ui-zoom-in").addEventListener("click", () => {
      layout.uiScale = Math.min(1.35, layout.uiScale + 0.05);
      applyLayout();
    });
    $("btn-ui-zoom-reset").addEventListener("click", () => {
      layout.uiScale = 1;
      applyLayout();
    });

    function attachSplitter(el, axis, onDelta, onReset) {
      el.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        el.setPointerCapture(e.pointerId);
        document.body.classList.add(axis === "x" ? "resizing-col" : "resizing-row");
        let last = axis === "x" ? e.clientX : e.clientY;
        const onMove = (ev) => {
          const cur = axis === "x" ? ev.clientX : ev.clientY;
          const delta = cur - last;
          last = cur;
          if (delta !== 0) onDelta(delta);
        };
        const onUp = () => {
          document.body.classList.remove("resizing-col", "resizing-row");
          el.removeEventListener("pointermove", onMove);
          el.removeEventListener("pointerup", onUp);
          el.removeEventListener("pointercancel", onUp);
        };
        el.addEventListener("pointermove", onMove);
        el.addEventListener("pointerup", onUp);
        el.addEventListener("pointercancel", onUp);
      });
      el.addEventListener("dblclick", onReset);
      el.addEventListener("keydown", (e) => {
        if (axis === "x" && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
          e.preventDefault();
          onDelta(e.key === "ArrowLeft" ? -18 : 18);
        } else if (axis === "y" && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
          e.preventDefault();
          onDelta(e.key === "ArrowUp" ? -18 : 18);
        }
      });
    }

    attachSplitter(
      $("split-left"),
      "x",
      (dx) => {
        layout.queueW += dx;
        applyLayout();
      },
      () => {
        layout.queueW = DEFAULT_LAYOUT.queueW;
        applyLayout();
      }
    );

    attachSplitter(
      $("split-right"),
      "x",
      (dx) => {
        const ws = document.querySelector(".workspace");
        const avail = Math.max(400, (ws ? ws.clientWidth : window.innerWidth) - layout.queueW - 12);
        layout.midRatio = (layout.midRatio * avail + dx) / avail;
        applyLayout();
      },
      () => {
        layout.midRatio = DEFAULT_LAYOUT.midRatio;
        applyLayout();
      }
    );

    attachSplitter(
      $("split-visual"),
      "y",
      (dy) => {
        layout.previewH -= dy;
        applyLayout();
      },
      () => {
        layout.previewH = DEFAULT_LAYOUT.previewH;
        applyLayout();
      }
    );

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        saveActive(true).catch((err) => setStatus(err.message));
      } else if ((e.ctrlKey || e.metaKey) && (e.key === "=" || e.key === "+")) {
        e.preventDefault();
        layout.uiScale = Math.min(1.35, layout.uiScale + 0.05);
        applyLayout();
      } else if ((e.ctrlKey || e.metaKey) && e.key === "-") {
        e.preventDefault();
        layout.uiScale = Math.max(0.75, layout.uiScale - 0.05);
        applyLayout();
      } else if ((e.ctrlKey || e.metaKey) && e.key === "0") {
        e.preventDefault();
        layout.uiScale = 1;
        applyLayout();
      }
    });
  }

  async function init() {
    buildForm();
    bindEvents();
    state.queue = await (await api("/api/queue")).json();
    render();
    setInterval(() => {
      if (state.queue.items.some((x) => x.status === "QUEUED" || x.status === "EXTRACTING")) {
        refreshQueue().catch(() => {});
      }
    }, 1800);
  }

  init().catch((err) => setStatus(err.message));
})();
