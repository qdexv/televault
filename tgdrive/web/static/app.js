(() => {
  const state = {
    currentPath: "/",
    query: "",
    view: "files",
    entries: [],
    selected: new Set(),
    lastLogId: 0,
    logs: [],
    status: null,
  };

  const el = (id) => document.getElementById(id);

  function formatBytes(bytes) {
    if (!bytes) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return idx === 0 ? `${Math.round(val)} B` : `${val.toFixed(1)} ${units[idx]}`;
  }

  function formatDate(unixSec) {
    if (!unixSec) return "—";
    return new Date(unixSec * 1000).toLocaleString([], {
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function copyText(text, label = "Copied") {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        () => toast(`${label}: ${text.slice(0, 20)}${text.length > 20 ? "…" : ""}`),
        () => toast("Clipboard copy failed", true)
      );
    } else {
      toast(text);
    }
  }

  function toast(msg, isError = false) {
    const node = document.createElement("div");
    node.className = `toast${isError ? " error" : ""}`;
    node.textContent = msg;
    el("toast-stack").appendChild(node);
    setTimeout(() => node.remove(), 3500);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Request failed (${res.status})`);
    }
    return data;
  }

  function statusPill(syncState) {
    switch (syncState) {
      case "synced":
        return '<span class="status-pill ok">Synced</span>';
      case "uploading":
        return '<span class="status-pill warn">Uploading</span>';
      case "pending":
        return '<span class="status-pill warn">Pending</span>';
      case "error":
        return '<span class="status-pill err">Error</span>';
      default:
        return '<span class="status-pill neutral">Local</span>';
    }
  }

  function renderStatus(s) {
    state.status = s;
    const tgPill = el("tg-status-pill");
    if (s.telegram_connected) {
      tgPill.className = "status-pill ok";
      tgPill.textContent = "Connected";
      el("btn-connect-tg").classList.add("hidden");
    } else {
      tgPill.className = s.telegram_error ? "status-pill err" : "status-pill neutral";
      tgPill.textContent = s.telegram_error ? "Error" : "Offline";
      el("btn-connect-tg").classList.remove("hidden");
    }

    el("channel-meta").textContent = s.channel_id
      ? `${s.channel_title} (#${s.channel_id})`
      : `${s.channel_title} (not linked)`;

    const mountPill = el("mount-status-pill");
    const mountBtn = el("btn-mount-toggle");
    const driveSel = el("drive-select");
    if (s.mounted) {
      mountPill.className = "status-pill ok";
      mountPill.textContent = `${s.mounted_drive}\\`;
      mountBtn.textContent = "Unmount";
      mountBtn.className = "btn btn-secondary btn-sm flex-1";
      driveSel.value = s.mounted_drive;
      driveSel.disabled = true;
    } else {
      mountPill.className = "status-pill neutral";
      mountPill.textContent = "Unmounted";
      mountBtn.textContent = "Mount Drive";
      mountBtn.className = "btn btn-primary btn-sm flex-1";
      if (!driveSel.matches(":focus")) {
        driveSel.value = s.drive_letter || "T:";
      }
      driveSel.disabled = false;
    }

    el("stat-files").textContent = String(s.stats.files);
    el("stat-dirs").textContent = `${s.stats.dirs} folder(s)`;
    el("stat-bytes").textContent = formatBytes(s.stats.total_bytes);
    el("stat-cache").textContent = formatBytes(s.cache_used_bytes);
    el("stat-cache-limit").textContent = s.auto_evict
      ? "Zero-cache mode"
      : `Limit: ${s.cache_max_mb} MB`;
    el("stat-pending").textContent = `${s.stats.pending} queued`;
    el("stat-engine").textContent = `${s.upload_workers || 6}x workers · ${s.stats.errors} error(s)`;

    const activeList = s.active_transfers || [];
    const activePanel = el("active-transfers-panel");
    if (activeList.length > 0) {
      activePanel.classList.remove("hidden");
      const totalSpeed = activeList.reduce((acc, t) => acc + (t.speed_bps || 0), 0);
      el("active-transfer-summary").textContent = `${activeList.length} active · ${formatBytes(totalSpeed)}/s`;
      el("active-transfer-list").innerHTML = activeList
        .map(
          (t) => `
          <div class="transfer-row">
            <div class="transfer-meta">
              <span><span class="mono">${escapeHtml(t.uid)}</span> ${escapeHtml(t.path)}</span>
              <span class="mono">${formatBytes(t.sent)} / ${formatBytes(t.total)} (${t.percent}%) · ${formatBytes(t.speed_bps)}/s</span>
            </div>
            <div class="progress-track">
              <div class="progress-fill" style="width:${t.percent}%"></div>
            </div>
          </div>`
        )
        .join("");
    } else {
      activePanel.classList.add("hidden");
    }

    const badge = el("nav-pending-badge");
    const activeCount = s.stats.pending + s.stats.errors + activeList.length;
    if (activeCount > 0) {
      badge.textContent = String(activeCount);
      badge.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
    }

    el("info-api-id").textContent = s.api_id || "—";
    el("info-api-hash").textContent = s.api_hash_masked || "—";
    el("info-channel-name").textContent = s.channel_title || "—";
    el("info-channel-id").textContent = s.channel_id || "Not created yet";
    el("info-mount-status").textContent = s.mounted ? `Mounted at ${s.mounted_drive}\\` : "Unmounted";
    el("info-crypto").textContent = s.crypto_backend || "—";

    if (document.activeElement !== el("setting-drive")) {
      el("setting-drive").value = s.drive_letter || "T:";
    }
    if (document.activeElement !== el("setting-channel-title")) {
      el("setting-channel-title").value = s.channel_title || "TG Drive";
    }
    if (document.activeElement !== el("setting-cache-dir")) {
      el("setting-cache-dir").value = s.cache_dir || "";
    }
    if (document.activeElement !== el("setting-cache-mb")) {
      el("setting-cache-mb").value = s.cache_max_mb ?? 0;
    }
    if (document.activeElement !== el("setting-auto-evict")) {
      el("setting-auto-evict").checked = s.auto_evict !== false;
    }
    if (document.activeElement !== el("setting-upload-workers")) {
      el("setting-upload-workers").value = s.upload_workers || 6;
    }
    if (document.activeElement !== el("setting-chunk-concurrency")) {
      el("setting-chunk-concurrency").value = s.chunk_concurrency || 8;
    }
    if (document.activeElement !== el("setting-zip-files")) {
      el("setting-zip-files").checked = s.zip_files !== false;
    }
  }

  function renderBreadcrumbs() {
    const container = el("breadcrumbs");
    container.innerHTML = "";
    const parts = state.currentPath.split("/").filter(Boolean);

    const addCrumb = (label, target, isCurrent) => {
      const btn = document.createElement("button");
      btn.className = `crumb-btn${isCurrent ? " current" : ""}`;
      btn.textContent = label;
      btn.onclick = () => {
        state.query = "";
        el("search-input").value = "";
        loadFiles(target);
      };
      container.appendChild(btn);
    };

    addCrumb("TG Drive", "/", parts.length === 0 && !state.query);
    let acc = "";
    parts.forEach((p, i) => {
      const sep = document.createElement("span");
      sep.className = "crumb-sep";
      sep.textContent = "/";
      container.appendChild(sep);
      acc += `/${p}`;
      addCrumb(p, acc, i === parts.length - 1 && !state.query);
    });

    if (state.query) {
      const sep = document.createElement("span");
      sep.className = "crumb-sep";
      sep.textContent = "/";
      container.appendChild(sep);
      const label = document.createElement("span");
      label.className = "crumb-btn current";
      label.textContent = `Search: "${state.query}"`;
      container.appendChild(label);
    }
  }

  function renderFiles() {
    renderBreadcrumbs();
    const tbody = el("file-tbody");
    const empty = el("empty-state");
    tbody.innerHTML = "";

    el("folder-heading").textContent = state.query
      ? `Results for "${state.query}"`
      : state.currentPath === "/"
      ? "Root"
      : state.currentPath;
    el("item-count").textContent = `${state.entries.length} item(s)`;

    if (state.entries.length === 0) {
      empty.classList.remove("hidden");
    } else {
      empty.classList.add("hidden");
    }

    for (const item of state.entries) {
      const tr = document.createElement("tr");
      const checked = state.selected.has(item.path) ? "checked" : "";
      const iconSvg = item.is_dir
        ? '<svg class="entry-icon dir" width="17" height="17" viewBox="0 0 24 24" fill="currentColor"><path d="M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8l-2-2z"/></svg>'
        : '<svg class="entry-icon" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>';

      const archiveTag =
        item.archive_format === "zip"
          ? " · zip"
          : item.archive_format === "bundle_zip"
          ? " · folder zip"
          : "";
      const msgLabel = item.is_dir
        ? "—"
        : item.msg_ids && item.msg_ids.length
        ? item.msg_ids.map((m) => `#${m}`).join(", ") + archiveTag
        : "—";

      const actionButtons = [];
      if (item.is_dir) {
        actionButtons.push(`<button class="btn btn-ghost btn-sm" data-act="pack" title="Pack this folder as one .zip on Telegram">Pack TG Zip</button>`);
      }
      if (!item.is_dir) {
        actionButtons.push(`<button class="btn btn-ghost btn-sm" data-act="preview">Preview</button>`);
        actionButtons.push(`<button class="btn btn-ghost btn-sm" data-act="download">Download</button>`);
      }
      if (!item.is_dir && (item.sync_state === "error" || item.sync_state === "pending")) {
        actionButtons.push(`<button class="btn btn-ghost btn-sm" data-act="retry">Retry</button>`);
      }
      actionButtons.push(`<button class="btn btn-ghost btn-sm" data-act="rename">Rename</button>`);
      actionButtons.push(`<button class="btn btn-ghost btn-sm" data-act="delete">Delete</button>`);

      const subPathHtml = state.query
        ? `<div class="sub-path">${escapeHtml(item.path)}</div>`
        : "";
      const errHtml = item.last_error
        ? `<div class="sub-path" style="color:#991b1b">${escapeHtml(item.last_error)}</div>`
        : "";

      const idHashHtml = `
        <div class="id-stack">
          <span class="uid-label">${escapeHtml(item.uid || `TG-${item.id}`)}</span>
          ${
            item.sha256
              ? `<button type="button" class="hash-chip" data-copy-hash="${escapeHtml(item.sha256)}" title="Copy full SHA-256">${escapeHtml(item.short_hash || item.sha256.slice(0, 12))}</button>`
              : ""
          }
        </div>
      `;

      tr.innerHTML = `
        <td class="col-check"><input type="checkbox" class="row-check" ${checked} /></td>
        <td>
          <div class="name-cell">
            ${iconSvg}
            <div>
              <button class="name-btn">${escapeHtml(item.name)}</button>
              ${subPathHtml}${errHtml}
            </div>
          </div>
        </td>
        <td class="col-idhash">${idHashHtml}</td>
        <td class="col-size mono">${item.is_dir ? "—" : formatBytes(item.size)}</td>
        <td class="col-date">${formatDate(item.mtime)}</td>
        <td class="col-status">${item.is_dir ? '<span class="status-pill neutral">Folder</span>' : statusPill(item.sync_state)}</td>
        <td class="col-msg mono">${escapeHtml(msgLabel)}</td>
        <td class="col-actions"><div class="row-actions">${actionButtons.join("")}</div></td>
      `;

      const copyBtn = tr.querySelector("[data-copy-hash]");
      if (copyBtn) {
        copyBtn.onclick = () => copyText(copyBtn.dataset.copyHash, "SHA-256 copied");
      }

      const cb = tr.querySelector(".row-check");
      cb.onchange = () => {
        if (cb.checked) state.selected.add(item.path);
        else state.selected.delete(item.path);
        updateSelectionUi();
      };

      tr.querySelector(".name-btn").onclick = () => {
        if (item.is_dir) {
          state.query = "";
          el("search-input").value = "";
          loadFiles(item.path);
        } else {
          openPreview(item);
        }
      };

      tr.querySelectorAll("[data-act]").forEach((btn) => {
        btn.onclick = () => handleRowAction(btn.dataset.act, item);
      });

      tbody.appendChild(tr);
    }
    updateSelectionUi();
  }

  function updateSelectionUi() {
    const delBtn = el("btn-delete-selected");
    if (state.selected.size > 0) {
      delBtn.textContent = `Delete Selected (${state.selected.size})`;
      delBtn.classList.remove("hidden");
    } else {
      delBtn.classList.add("hidden");
    }
    const allBox = el("select-all");
    allBox.checked =
      state.entries.length > 0 && state.entries.every((e) => state.selected.has(e.path));
  }

  function renderLogs() {
    const box = el("log-console");
    if (state.logs.length === 0) {
      box.innerHTML = '<div class="empty-sub">No events logged yet.</div>';
      return;
    }
    box.innerHTML = state.logs
      .map(
        (l) =>
          `<div class="log-entry"><span class="log-ts">${escapeHtml(l.ts)}</span><span>${escapeHtml(l.message)}</span></div>`
      )
      .join("");
    box.scrollTop = box.scrollHeight;
  }

  async function refreshStatus() {
    try {
      const s = await api("/api/status");
      renderStatus(s);
    } catch (_) {}
  }

  async function refreshLogs() {
    try {
      const data = await api(`/api/logs?since=${state.lastLogId}`);
      if (data.logs && data.logs.length > 0) {
        state.logs.push(...data.logs);
        if (state.logs.length > 250) {
          state.logs = state.logs.slice(-250);
        }
        state.lastLogId = data.logs[data.logs.length - 1].id;
        renderLogs();
      }
    } catch (_) {}
  }

  async function loadFiles(path = state.currentPath) {
    state.currentPath = path;
    state.selected.clear();
    const params = new URLSearchParams({ path: state.currentPath });
    if (state.query) params.set("q", state.query);
    try {
      const data = await api(`/api/files?${params.toString()}`);
      state.entries = data.entries;
      renderFiles();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function openModal({ title, bodyHtml, footerButtons = [], wide = false }) {
    const backdrop = el("modal-backdrop");
    const modal = backdrop.querySelector(".modal");
    modal.className = `modal${wide ? " modal-wide" : ""}`;
    el("modal-title").textContent = title;
    el("modal-body").innerHTML = bodyHtml;
    const footer = el("modal-footer");
    footer.innerHTML = "";
    for (const cfg of footerButtons) {
      const btn = document.createElement("button");
      btn.className = `btn ${cfg.cls || "btn-secondary"}`;
      btn.textContent = cfg.label;
      btn.onclick = cfg.onClick;
      footer.appendChild(btn);
    }
    backdrop.classList.remove("hidden");
  }

  function closeModal() {
    el("modal-backdrop").classList.add("hidden");
    el("modal-body").innerHTML = "";
  }

  function openPreview(item) {
    const ext = (item.name.split(".").pop() || "").toLowerCase();
    const url = `/api/download?path=${encodeURIComponent(item.path)}&inline=1`;
    const dlUrl = `/api/download?path=${encodeURIComponent(item.path)}&inline=0`;

    let bodyHtml = `<p>Loading preview for <strong>${escapeHtml(item.name)}</strong>...</p>`;
    if (["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp"].includes(ext)) {
      bodyHtml = `<img class="preview-media" src="${url}" alt="${escapeHtml(item.name)}" />`;
    } else if (["mp4", "webm", "mov"].includes(ext)) {
      bodyHtml = `<video class="preview-media" controls src="${url}"></video>`;
    } else if (["mp3", "wav", "ogg", "m4a", "flac"].includes(ext)) {
      bodyHtml = `<audio style="width:100%" controls src="${url}"></audio>`;
    } else if (ext === "pdf") {
      bodyHtml = `<iframe class="preview-frame" src="${url}"></iframe>`;
    } else if (
      ["txt", "md", "json", "py", "js", "ts", "css", "html", "xml", "csv", "log", "yml", "yaml", "ini", "bat", "ps1", "sh"].includes(ext) &&
      item.size <= 512 * 1024
    ) {
      bodyHtml = `<pre class="preview-text" id="preview-text-box">Fetching from TG Drive...</pre>`;
      fetch(url)
        .then((r) => {
          if (!r.ok) throw new Error("Unable to fetch file");
          return r.text();
        })
        .then((txt) => {
          const box = el("preview-text-box");
          if (box) box.textContent = txt;
        })
        .catch((err) => {
          const box = el("preview-text-box");
          if (box) box.textContent = err.message;
        });
    } else {
      bodyHtml = `<p>${escapeHtml(item.name)} (${formatBytes(item.size)}). Download the file to open it locally.</p>`;
    }

    const metaBlock = `
      <div class="meta-grid">
        <span class="meta-label">File ID</span>
        <span class="mono">${escapeHtml(item.uid || `TG-${item.id}`)}</span>
        <span class="meta-label">Path</span>
        <span class="mono">${escapeHtml(item.path)}</span>
        <span class="meta-label">SHA-256</span>
        <span class="mono" style="word-break:break-all">${escapeHtml(item.sha256 || "Pending")}</span>
        <span class="meta-label">Telegram Msg</span>
        <span class="mono">${item.msg_ids && item.msg_ids.length ? item.msg_ids.map((m) => `#${m}`).join(", ") : "—"}</span>
      </div>
    `;

    openModal({
      title: item.name,
      wide: true,
      bodyHtml: metaBlock + bodyHtml,
      footerButtons: [
        ...(item.sha256
          ? [{ label: "Copy SHA-256", cls: "btn-secondary", onClick: () => copyText(item.sha256, "SHA-256 copied") }]
          : []),
        { label: "Close", cls: "btn-secondary", onClick: closeModal },
        {
          label: "Download",
          cls: "btn-primary",
          onClick: () => {
            window.location.href = dlUrl;
          },
        },
      ],
    });
  }

  async function handleRowAction(act, item) {
    if (act === "pack") {
      try {
        toast(`Packing ${item.name} as Telegram .zip...`);
        const res = await api("/api/pack-folder", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: item.path }),
        });
        toast(`Packed ${res.packed} file(s) into folder zip on Telegram`);
        await Promise.all([loadFiles(), refreshStatus(), refreshLogs()]);
      } catch (err) {
        toast(err.message, true);
      }
      return;
    }
    if (act === "preview") {
      openPreview(item);
      return;
    }
    if (act === "download") {
      window.location.href = `/api/download?path=${encodeURIComponent(item.path)}`;
      return;
    }
    if (act === "retry") {
      try {
        await api("/api/retry", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ entry_id: item.id }),
        });
        toast(`Re-queued upload for ${item.name}`);
        await Promise.all([loadFiles(), refreshStatus()]);
      } catch (err) {
        toast(err.message, true);
      }
      return;
    }
    if (act === "rename") {
      openModal({
        title: `Rename / Move ${item.name}`,
        bodyHtml: `
          <label class="field">
            <span>New path</span>
            <input type="text" id="rename-input" class="input mono" value="${escapeHtml(item.path)}" />
          </label>
        `,
        footerButtons: [
          { label: "Cancel", cls: "btn-secondary", onClick: closeModal },
          {
            label: "Save",
            cls: "btn-primary",
            onClick: async () => {
              const newPath = el("rename-input").value.trim();
              if (!newPath) return;
              try {
                await api("/api/rename", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ old_path: item.path, new_path: newPath }),
                });
                closeModal();
                toast("Renamed successfully");
                await Promise.all([loadFiles(), refreshStatus()]);
              } catch (err) {
                toast(err.message, true);
              }
            },
          },
        ],
      });
      setTimeout(() => el("rename-input")?.focus(), 20);
      return;
    }
    if (act === "delete") {
      openModal({
        title: `Delete ${item.name}?`,
        bodyHtml: `<p>This removes <strong>${escapeHtml(item.path)}</strong> from the drive, local cache, and your private Telegram channel.</p>`,
        footerButtons: [
          { label: "Cancel", cls: "btn-secondary", onClick: closeModal },
          {
            label: "Delete",
            cls: "btn-danger",
            onClick: async () => {
              try {
                await api("/api/delete", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ path: item.path, recursive: true }),
                });
                closeModal();
                toast(`Deleted ${item.name}`);
                await Promise.all([loadFiles(), refreshStatus()]);
              } catch (err) {
                toast(err.message, true);
              }
            },
          },
        ],
      });
    }
  }

  function uploadFileList(fileList) {
    if (!fileList || fileList.length === 0) return;
    const form = new FormData();
    form.append("path", state.currentPath);
    for (const f of fileList) {
      form.append("files", f, f.name);
    }

    const banner = el("upload-progress-bar");
    const fill = el("upload-banner-fill");
    const pct = el("upload-banner-pct");
    const txt = el("upload-banner-text");
    banner.classList.remove("hidden");
    txt.textContent = `Uploading ${fileList.length} file(s) to ${state.currentPath}...`;
    fill.style.width = "0%";
    pct.textContent = "0%";

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/upload");
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) {
        const p = Math.round((ev.loaded / ev.total) * 100);
        fill.style.width = `${p}%`;
        pct.textContent = `${p}%`;
      }
    };
    xhr.onload = async () => {
      banner.classList.add("hidden");
      if (xhr.status >= 200 && xhr.status < 300) {
        toast(`Queued ${fileList.length} file(s) for Telegram upload`);
        await Promise.all([loadFiles(), refreshStatus(), refreshLogs()]);
      } else {
        let msg = "Upload failed";
        try {
          msg = JSON.parse(xhr.responseText).detail || msg;
        } catch (_) {}
        toast(msg, true);
      }
    };
    xhr.onerror = () => {
      banner.classList.add("hidden");
      toast("Network error during upload", true);
    };
    xhr.send(form);
  }

  function uploadFolderEntries(folderName, items) {
    if (!items || items.length === 0) return;
    const form = new FormData();
    form.append("path", state.currentPath);
    form.append("folder_name", folderName);
    const relPaths = [];
    for (const it of items) {
      relPaths.push(it.relPath);
      form.append("files", it.file, it.file.name);
    }
    form.append("relative_paths", JSON.stringify(relPaths));

    const banner = el("upload-progress-bar");
    const fill = el("upload-banner-fill");
    const pct = el("upload-banner-pct");
    const txt = el("upload-banner-text");
    banner.classList.remove("hidden");
    txt.textContent = `Packing & uploading folder "${folderName}" (${items.length} file(s)) as Telegram .zip...`;
    fill.style.width = "0%";
    pct.textContent = "0%";

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/upload-folder");
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) {
        const p = Math.round((ev.loaded / ev.total) * 100);
        fill.style.width = `${p}%`;
        pct.textContent = `${p}%`;
      }
    };
    xhr.onload = async () => {
      banner.classList.add("hidden");
      if (xhr.status >= 200 && xhr.status < 300) {
        toast(`Folder "${folderName}" stored as .zip on Telegram (visible as normal folder on PC)`);
        await Promise.all([loadFiles(), refreshStatus(), refreshLogs()]);
      } else {
        let msg = "Folder upload failed";
        try {
          msg = JSON.parse(xhr.responseText).detail || msg;
        } catch (_) {}
        toast(msg, true);
      }
    };
    xhr.onerror = () => {
      banner.classList.add("hidden");
      toast("Network error during folder upload", true);
    };
    xhr.send(form);
  }

  async function readDroppedEntry(entry, prefix = "") {
    if (entry.isFile) {
      const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
      const relPath = prefix ? `${prefix}/${file.name}` : file.name;
      return [{ relPath, file }];
    }
    if (entry.isDirectory) {
      const reader = entry.createReader();
      const allChildren = [];
      while (true) {
        const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
        if (!batch.length) break;
        allChildren.push(...batch);
      }
      const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
      const out = [];
      for (const child of allChildren) {
        out.push(...(await readDroppedEntry(child, nextPrefix)));
      }
      return out;
    }
    return [];
  }

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.onclick = () => {
      const view = btn.dataset.view;
      state.view = view;
      document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".view-panel").forEach((p) => {
        p.classList.toggle("hidden", p.id !== `view-${view}`);
      });
    };
  });

  el("btn-upload").onclick = () => el("file-input").click();
  el("file-input").onchange = (e) => {
    uploadFileList(e.target.files);
    e.target.value = "";
  };

  el("btn-upload-folder").onclick = () => el("folder-input").click();
  el("folder-input").onchange = (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    const firstRel = files[0].webkitRelativePath || files[0].name;
    const folderName = firstRel.includes("/") ? firstRel.split("/")[0] : "UploadedFolder";
    const items = files.map((file) => {
      const wp = file.webkitRelativePath || file.name;
      const relPath = wp.startsWith(folderName + "/") ? wp.slice(folderName.length + 1) : wp;
      return { relPath, file };
    });
    uploadFolderEntries(folderName, items);
  };

  el("btn-new-folder").onclick = () => {
    openModal({
      title: "New Folder",
      bodyHtml: `
        <label class="field">
          <span>Folder name in ${escapeHtml(state.currentPath)}</span>
          <input type="text" id="mkdir-input" class="input" placeholder="e.g. Backups" />
        </label>
      `,
      footerButtons: [
        { label: "Cancel", cls: "btn-secondary", onClick: closeModal },
        {
          label: "Create",
          cls: "btn-primary",
          onClick: async () => {
            const name = el("mkdir-input").value.trim();
            if (!name) return;
            try {
              await api("/api/mkdir", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ parent: state.currentPath, name }),
              });
              closeModal();
              toast(`Created folder ${name}`);
              await Promise.all([loadFiles(), refreshStatus()]);
            } catch (err) {
              toast(err.message, true);
            }
          },
        },
      ],
    });
    setTimeout(() => el("mkdir-input")?.focus(), 20);
  };

  el("btn-refresh").onclick = () => Promise.all([loadFiles(), refreshStatus(), refreshLogs()]);

  el("select-all").onchange = (e) => {
    if (e.target.checked) {
      state.entries.forEach((item) => state.selected.add(item.path));
    } else {
      state.selected.clear();
    }
    renderFiles();
  };

  el("btn-delete-selected").onclick = () => {
    const paths = Array.from(state.selected);
    if (!paths.length) return;
    openModal({
      title: `Delete ${paths.length} selected item(s)?`,
      bodyHtml: `<p>All selected files and folders will be removed from the drive, local cache, and Telegram channel.</p>`,
      footerButtons: [
        { label: "Cancel", cls: "btn-secondary", onClick: closeModal },
        {
          label: "Delete All",
          cls: "btn-danger",
          onClick: async () => {
            try {
              for (const p of paths) {
                await api("/api/delete", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ path: p, recursive: true }),
                });
              }
              closeModal();
              toast(`Deleted ${paths.length} item(s)`);
              await Promise.all([loadFiles(), refreshStatus()]);
            } catch (err) {
              toast(err.message, true);
            }
          },
        },
      ],
    });
  };

  let searchTimer = null;
  el("search-input").oninput = (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query = e.target.value.trim();
      loadFiles(state.currentPath);
    }, 200);
  };

  const dropZone = el("drop-zone");
  const overlay = el("drop-overlay");
  let dragDepth = 0;
  dropZone.addEventListener("dragenter", (e) => {
    e.preventDefault();
    dragDepth += 1;
    overlay.classList.remove("hidden");
  });
  dropZone.addEventListener("dragover", (e) => e.preventDefault());
  dropZone.addEventListener("dragleave", (e) => {
    e.preventDefault();
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) overlay.classList.add("hidden");
  });
  dropZone.addEventListener("drop", async (e) => {
    e.preventDefault();
    dragDepth = 0;
    overlay.classList.add("hidden");
    const dtItems = Array.from(e.dataTransfer.items || []);
    const entries = dtItems
      .map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null))
      .filter(Boolean);

    const dirEntries = entries.filter((ent) => ent.isDirectory);
    const fileEntries = entries.filter((ent) => ent.isFile);

    if (dirEntries.length > 0) {
      for (const dirEnt of dirEntries) {
        const items = await readDroppedEntry(dirEnt, "");
        const stripped = items.map((x) => ({
          relPath: x.relPath.startsWith(dirEnt.name + "/")
            ? x.relPath.slice(dirEnt.name.length + 1)
            : x.relPath,
          file: x.file,
        }));
        uploadFolderEntries(dirEnt.name, stripped);
      }
      if (fileEntries.length > 0) {
        const files = await Promise.all(
          fileEntries.map((fe) => new Promise((res, rej) => fe.file(res, rej)))
        );
        uploadFileList(files);
      }
      return;
    }
    uploadFileList(e.dataTransfer.files);
  });

  el("btn-mount-toggle").onclick = async () => {
    const btn = el("btn-mount-toggle");
    btn.disabled = true;
    try {
      if (state.status && state.status.mounted) {
        await api("/api/unmount", { method: "POST" });
        toast("Drive unmounted");
      } else {
        const drive = el("drive-select").value;
        await api("/api/mount", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ drive_letter: drive }),
        });
        toast(`Mounted at ${drive}\\`);
      }
      await refreshStatus();
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  };

  el("btn-connect-tg").onclick = async () => {
    try {
      await api("/api/connect", { method: "POST" });
      toast("Connected to Telegram");
      await refreshStatus();
    } catch (err) {
      toast(err.message, true);
    }
  };

  el("btn-sync-channel").onclick = async () => {
    const btn = el("btn-sync-channel");
    btn.disabled = true;
    try {
      const res = await api("/api/sync", { method: "POST" });
      toast(`Synced ${res.synced} entry(s) from channel`);
      await Promise.all([loadFiles(), refreshStatus()]);
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  };

  el("btn-clear-cache").onclick = async () => {
    try {
      const res = await api("/api/cache/clear", { method: "POST" });
      toast(`Cleared ${res.removed} cached file(s) (${formatBytes(res.freed_bytes)})`);
      await Promise.all([refreshStatus(), loadFiles()]);
    } catch (err) {
      toast(err.message, true);
    }
  };

  el("btn-clear-log-view").onclick = () => {
    state.logs = [];
    renderLogs();
  };

  el("settings-form").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const s = await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          drive_letter: el("setting-drive").value,
          channel_title: el("setting-channel-title").value.trim(),
          cache_dir: el("setting-cache-dir").value.trim(),
          cache_max_mb: Number(el("setting-cache-mb").value),
          auto_evict: el("setting-auto-evict").checked,
          upload_workers: Number(el("setting-upload-workers").value),
          chunk_concurrency: Number(el("setting-chunk-concurrency").value),
          zip_files: el("setting-zip-files").checked,
        }),
      });
      renderStatus(s);
      toast("Settings saved");
    } catch (err) {
      toast(err.message, true);
    }
  };

  el("modal-close").onclick = closeModal;
  el("modal-backdrop").onclick = (e) => {
    if (e.target === el("modal-backdrop")) closeModal();
  };

  Promise.all([refreshStatus(), loadFiles(), refreshLogs()]);
  setInterval(async () => {
    await Promise.all([refreshStatus(), refreshLogs()]);
    if (state.view === "files" && state.status && state.status.stats.pending > 0) {
      await loadFiles();
    }
  }, 2000);
})();
