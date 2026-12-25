(() => {
  const TYPE_LABELS = {
    category_table: { label: "Category Table", cls: "badge-cat" },
    id_table: { label: "ID Table", cls: "badge-id" },
    dated_id_table: { label: "Dated ID Table", cls: "badge-list" },
    numbered_list: { label: "Numbered List", cls: "badge-list" },
    non_list: { label: "Notice", cls: "" },
  };

  let requiresAdminKey = false;
  let currentSourceLabel = "Document Feed";
  let currentBotHandle = "";
  let currentBotDeepLinkBase = "";

  const esc = (str) =>
    String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");

  function maskIdentifierPreview(raw) {
    const compact = raw.trim().toUpperCase().replace(/[\s\-_/]+/g, "");
    if (!compact) return { state: "empty", value: null, prefix: "", suffix: "" };
    const maskedMatch = compact.match(/^([A-Z0-9]{4})[*X.'"\-~+_]{1,4}([A-Z0-9]{2})$/);
    if (maskedMatch) {
      return { state: "valid", value: `${maskedMatch[1]}**${maskedMatch[2]}`, prefix: maskedMatch[1], suffix: maskedMatch[2] };
    }
    const partialMatch = compact.match(/^([A-Z][A-Z0-9]\d{2})(\d{2})$/);
    if (partialMatch) {
      return { state: "valid", value: `${partialMatch[1]}**${partialMatch[2]}`, prefix: partialMatch[1], suffix: partialMatch[2] };
    }
    const fullMatch = compact.match(/^([A-Z0-9]{4})[A-Z0-9]{1,3}([A-Z0-9]{2})$/);
    if (fullMatch && compact.length >= 7 && compact.length <= 9) {
      return { state: "valid", value: `${fullMatch[1]}**${fullMatch[2]}`, prefix: fullMatch[1], suffix: fullMatch[2] };
    }
    return { state: "invalid", value: null, prefix: "", suffix: "" };
  }

  function formatDate(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      });
    } catch {
      return iso;
    }
  }

  function typeBadge(typeKey) {
    const info = TYPE_LABELS[typeKey] || { label: typeKey || "Notice", cls: "" };
    return `<span class="badge ${info.cls}">${esc(info.label)}</span>`;
  }

  async function loadHealth() {
    try {
      const res = await fetch("/api/health");
      const data = await res.json();
      requiresAdminKey = Boolean(data.requires_admin_key);
      currentSourceLabel = data.source_label || "Document Feed";
      currentBotHandle = data.bot_handle || "";
      currentBotDeepLinkBase = data.bot_deep_link_base || "";
      if (data.app_name) {
        const titleEl = document.querySelector(".brand-title");
        if (titleEl) titleEl.textContent = data.app_name;
        document.title = `${data.app_name} — List Alerts`;
      }
      document.getElementById("pillSource").textContent = `Watching ${currentSourceLabel}`;
      const scanBtn = document.getElementById("scanNowBtn");
      if (scanBtn) {
        scanBtn.classList.toggle("hidden", !data.source_configured);
      }
      const handleLabel = currentBotHandle ? `@${currentBotHandle}` : "the alert bot";
      document.querySelectorAll(".bot-handle-label").forEach((el) => {
        el.textContent = handleLabel;
      });
      const days = Math.round(data.scan_interval_hours / 24);
      document.getElementById("pillCadence").textContent =
        days === 1 ? "Checks daily" : `Checks every ${days} days`;
      document.getElementById("pillIndexed").textContent =
        `${data.entries_count} names indexed · ${data.active_subscriptions} active alerts`;

      const lastScanEl = document.getElementById("lastScanText");
      if (data.last_scan) {
        const s = data.last_scan;
        lastScanEl.textContent =
          `Last scan: ${formatDate(s.finished_at || s.started_at)} (${s.status}) · ` +
          `${s.images_processed} images, ${s.entries_extracted} entries extracted`;
      } else {
        lastScanEl.textContent = "No scans synced yet. Check back after the next scheduled update.";
      }
    } catch {
      document.getElementById("pillIndexed").textContent = "Status unavailable";
    }
  }

  async function loadPosts() {
    const tbody = document.getElementById("postsTableBody");
    try {
      const res = await fetch("/api/posts?limit=15");
      const data = await res.json();
      if (!data.posts || data.posts.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">No posts indexed yet.</td></tr>';
        return;
      }
      tbody.innerHTML = data.posts
        .map((p) => {
          const types = p.doc_types && p.doc_types.length
            ? p.doc_types.map(typeBadge).join(" ")
            : (p.status === "skipped_docs_only" ? '<span class="badge">Document files</span>' : '<span class="badge">Notice</span>');
          const dates = p.list_dates && p.list_dates.length
            ? p.list_dates.map(esc).join(", ")
            : "—";
          const statusCls = p.status === "processed" ? "badge-id" : (p.status === "error" ? "badge-err" : "");
          const postCell = p.source_url
            ? `<a href="${esc(p.source_url)}" target="_blank" rel="noopener" class="mono">#${esc(p.id)}</a>`
            : `<span class="mono">#${esc(p.id)}</span>`;
          return `
            <tr>
              <td>${postCell}</td>
              <td>${esc(formatDate(p.posted_at))}</td>
              <td>${types}</td>
              <td>${dates}</td>
              <td><strong>${esc(p.entry_count)}</strong></td>
              <td><span class="badge ${statusCls}">${esc(p.status)}</span></td>
            </tr>
          `;
        })
        .join("");
    } catch {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Failed to load posts.</td></tr>';
    }
  }

  function formatShortDate(iso) {
    if (!iso) return "";
    try {
      return new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
    } catch {
      return iso;
    }
  }

  function renderMatchCard(item) {
    const transition =
      item.from_category && item.to_category ? ` · ${esc(item.from_category)} → ${esc(item.to_category)}` : "";
    const listDate = item.list_date ? `List date: <strong>${esc(item.list_date)}</strong>` : "See source notice";
    const postedDate = item.posted_at ? ` · Posted: ${esc(formatShortDate(item.posted_at))}` : "";
    const idText = item.masked_identifier ? `<span class="mono">${esc(item.masked_identifier)}</span>` : "No ID listed";
    const sourceLink = item.source_url
      ? `<div class="result-meta"><a href="${esc(item.source_url)}" target="_blank" rel="noopener">View original post #${esc(item.post_id)} ↗</a></div>`
      : "";
    return `
      <div class="result-item">
        <div>
          <div class="result-name">${esc(item.raw_name || item.name)}</div>
          <div class="result-meta">${idText}${transition} · ${listDate}${postedDate}</div>
          ${sourceLink}
        </div>
        <div>${typeBadge(item.list_type)}</div>
      </div>
    `;
  }

  async function runSearch(e) {
    if (e) e.preventDefault();
    const q = document.getElementById("searchName").value.trim();
    const identifier = document.getElementById("searchIdentifier").value.trim();
    const meta = document.getElementById("searchMeta");
    const list = document.getElementById("searchResults");

    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (identifier) params.set("identifier", identifier);
    params.set("limit", "40");

    meta.textContent = "Searching…";
    try {
      const res = await fetch(`/api/search?${params.toString()}`);
      const data = await res.json();
      const extra = data.masked_identifier_query ? ` (masked: ${data.masked_identifier_query})` : "";
      meta.textContent = `${data.count} matching entr${data.count === 1 ? "y" : "ies"} found${extra}.`;
      if (!data.results.length) {
        list.innerHTML = '<div class="muted" style="padding:12px 0;">No matches in recently scanned posts yet. Subscribe on the left to get notified when your name shows up.</div>';
        return;
      }
      list.innerHTML = data.results.map(renderMatchCard).join("");
    } catch {
      meta.textContent = "Search failed. Please try again.";
    }
  }

  // Identifier mode toggle & segmented masked input
  let idMode = "name_only";
  const modeNameOnlyBtn = document.getElementById("modeNameOnly");
  const modePartialBtn = document.getElementById("modePartialId");
  const partialWrap = document.getElementById("partialIdWrap");
  const prefixInput = document.getElementById("subIdPrefix");
  const suffixInput = document.getElementById("subIdSuffix");
  const maskPreview = document.getElementById("maskPreview");

  const PREFIX_RE = /^[A-Z][A-Z0-9]\d{2}$/;
  const SUFFIX_RE = /^\d{2}$/;

  function updateIdPreview() {
    maskPreview.classList.remove("valid", "invalid");
    if (idMode === "name_only") {
      maskPreview.textContent =
        "Name-only alert — no ID details needed. You'll be notified whenever your name matches.";
      return;
    }

    const prefix = prefixInput.value.trim().toUpperCase();
    const suffix = suffixInput.value.trim();

    if (!prefix && !suffix) {
      maskPreview.innerHTML =
        "Optional: enter first 2 letters + 2 digits (e.g. <code>AB12</code>) and last 2 digits (e.g. <code>56</code>), or switch back to Name only.";
      return;
    }

    if (PREFIX_RE.test(prefix) && SUFFIX_RE.test(suffix)) {
      maskPreview.classList.add("valid");
      maskPreview.innerHTML =
        `Will be saved as <strong class="mono">${esc(prefix)}**${esc(suffix)}</strong> — middle 2 digits are never collected or stored.`;
      return;
    }

    maskPreview.classList.add("invalid");
    if (prefix && !PREFIX_RE.test(prefix)) {
      maskPreview.innerHTML =
        "First box needs 2 letters + 2 digits (e.g. <code>AB12</code> or <code>A199</code>).";
    } else {
      maskPreview.innerHTML =
        "Second box needs the last 2 digits (e.g. <code>56</code>).";
    }
  }

  function setIdMode(nextMode) {
    idMode = nextMode;
    const isPartial = nextMode === "partial_id";
    modeNameOnlyBtn.classList.toggle("active", !isPartial);
    modeNameOnlyBtn.setAttribute("aria-checked", String(!isPartial));
    modePartialBtn.classList.toggle("active", isPartial);
    modePartialBtn.setAttribute("aria-checked", String(isPartial));
    partialWrap.classList.toggle("hidden", !isPartial);
    if (isPartial) {
      prefixInput.focus();
    }
    updateIdPreview();
  }

  modeNameOnlyBtn.addEventListener("click", () => setIdMode("name_only"));
  modePartialBtn.addEventListener("click", () => setIdMode("partial_id"));

  prefixInput.addEventListener("input", () => {
    const cleaned = prefixInput.value.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 4);
    prefixInput.value = cleaned;
    if (cleaned.length === 4) {
      suffixInput.focus();
    }
    updateIdPreview();
  });

  prefixInput.addEventListener("paste", (e) => {
    const text = (e.clipboardData || window.clipboardData)?.getData("text") || "";
    const parsed = maskIdentifierPreview(text);
    if (parsed.state === "valid") {
      e.preventDefault();
      prefixInput.value = parsed.prefix;
      suffixInput.value = parsed.suffix;
      suffixInput.focus();
      updateIdPreview();
    }
  });

  suffixInput.addEventListener("input", () => {
    suffixInput.value = suffixInput.value.replace(/\D/g, "").slice(0, 2);
    updateIdPreview();
  });

  suffixInput.addEventListener("keydown", (e) => {
    if (e.key === "Backspace" && suffixInput.value === "") {
      prefixInput.focus();
    }
  });

  // Subscribe form submission (Bot DM only)
  document.getElementById("subscribeForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("subSubmitBtn");
    const box = document.getElementById("subResult");
    box.className = "callout hidden";

    let identifierValue = null;
    if (idMode === "partial_id") {
      const prefix = prefixInput.value.trim().toUpperCase();
      const suffix = suffixInput.value.trim();
      if (prefix || suffix) {
        if (!PREFIX_RE.test(prefix) || !SUFFIX_RE.test(suffix)) {
          box.className = "callout callout-err";
          box.textContent =
            "Please enter both parts (e.g. AB12 and 56), or switch back to “Name only (no ID)”.";
          return;
        }
        identifierValue = `${prefix}**${suffix}`;
      }
    }

    const payload = {
      name: document.getElementById("subName").value.trim(),
      identifier: identifierValue,
      notify_channel: "bot_dm",
      email: null,
      notify_once: document.getElementById("subNotifyOnce").checked,
    };

    btn.disabled = true;
    btn.textContent = "Saving…";
    try {
      const res = await fetch("/api/subscriptions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        const msg = typeof data.detail === "string" ? data.detail : "Please check your inputs and try again.";
        box.className = "callout callout-err";
        box.textContent = msg;
        return;
      }

      const idNote = data.masked_identifier
        ? ` (ID saved as <span class="mono">${esc(data.masked_identifier)}</span>)`
        : " (name-only alert)";

      let pairingHtml = "";
      if (data.bot_link_token) {
        const linkCmd = `/link ${data.bot_link_token}`;
        if (data.bot_deep_link && currentBotHandle) {
          pairingHtml = `
            <div class="activate-card">
              <div class="activate-title">Final step — 1 tap left to activate alerts</div>
              <ol class="activate-steps">
                <li>Click the button below to open <strong>@${esc(currentBotHandle)}</strong>.</li>
                <li>Tap <strong>Start</strong> in the chat — the bot will instantly reply to confirm your alert is active.</li>
              </ol>
              <a class="btn btn-primary btn-activate" href="${esc(data.bot_deep_link)}" target="_blank" rel="noopener">Open @${esc(currentBotHandle)} &amp; Tap Start ↗</a>
              <p class="bot-tip">
                Inside <strong>@${esc(currentBotHandle)}</strong>, use the menu buttons anytime to search lists, watch another name, or manage your alerts.
              </p>
              <details class="manual-link-details">
                <summary>Button didn't open? Connect manually</summary>
                <div class="manual-link-body">
                  <span>Send <code class="mono">${esc(linkCmd)}</code> to <strong>@${esc(currentBotHandle)}</strong></span>
                  <button type="button" class="btn btn-outline btn-sm" id="copyLinkCmdBtn">Copy code</button>
                </div>
              </details>
            </div>
          `;
        } else {
          pairingHtml = `
            <div class="link-box">
              <div style="font-size:12.5px;color:#334155;line-height:1.45;">
                Your alert is saved! Direct-message delivery isn't connected to an alert bot on this server yet — once connected, you'll get a one-click button here to activate DMs (reference code: <span class="mono">${esc(data.bot_link_token)}</span>).
              </div>
            </div>
          `;
        }
      }

      if (data.immediate_matches && data.immediate_matches.length > 0) {
        const botHomeUrl =
          currentBotHandle && currentBotDeepLinkBase
            ? `${currentBotDeepLinkBase.replace(/\/+$/, "")}/${encodeURIComponent(currentBotHandle)}`
            : "";
        const postMatchNote =
          data.status === "matched"
            ? `<p style="margin:10px 0 0;font-size:13px;color:#166534;">
                Your one-time alert matched right away — check the original post above!
                ${botHomeUrl ? `<br /><a href="${esc(botHomeUrl)}" target="_blank" rel="noopener">Open @${esc(currentBotHandle)} to watch another name ↗</a>` : ""}
               </p>`
            : pairingHtml;
        box.className = "callout callout-ok";
        box.innerHTML = `
          <strong>Match found!</strong>
          <p style="margin:6px 0 10px;">
            Alert saved for <strong>${esc(data.name)}</strong>${idNote} and matched in recently scanned posts:
          </p>
          <div class="results-list">${data.immediate_matches.map(renderMatchCard).join("")}</div>
          ${postMatchNote}
          <p style="margin:10px 0 0;font-size:12px;">
            <a href="${esc(data.unsubscribe_url)}">Stop this alert</a>
          </p>
        `;
      } else {
        const deliveryNote = currentBotHandle
          ? "Complete the step below to turn on instant direct-message alerts."
          : "Your alert is saved and ready once bot alerts are connected.";
        box.className = "callout callout-ok";
        box.innerHTML = `
          <strong>Alert created!</strong>
          Watching <strong>${esc(currentSourceLabel)}</strong>
          for <strong>${esc(data.name)}</strong>${idNote}. ${deliveryNote}
          ${pairingHtml}
          <div style="margin-top:8px;font-size:12px;"><a href="${esc(data.unsubscribe_url)}">Unsubscribe link</a></div>
        `;
      }

      const copyBtn = document.getElementById("copyLinkCmdBtn");
      if (copyBtn && data.bot_link_token) {
        copyBtn.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(`/link ${data.bot_link_token}`);
            copyBtn.textContent = "Copied!";
          } catch {
            copyBtn.textContent = `/link ${data.bot_link_token}`;
          }
        });
      }

      box.scrollIntoView({ behavior: "smooth", block: "nearest" });
      await loadHealth();
    } catch {
      box.className = "callout callout-err";
      box.textContent = "Network error while saving alert.";
    } finally {
      btn.disabled = false;
      btn.textContent = "Create Free Alert";
    }
  });

  // Search form (submit + 250ms debounced type-as-you-go)
  document.getElementById("searchForm").addEventListener("submit", runSearch);
  let searchDebounceTimer = null;
  function handleLiveSearchInput() {
    window.clearTimeout(searchDebounceTimer);
    searchDebounceTimer = window.setTimeout(() => {
      const q = document.getElementById("searchName").value.trim();
      const id = document.getElementById("searchIdentifier").value.trim();
      if (!q && !id) {
        document.getElementById("searchMeta").textContent =
          "Type at least 2 letters above to search across all indexed lists.";
        document.getElementById("searchResults").innerHTML = "";
        return;
      }
      if (q.length >= 2 || id.length >= 4) {
        runSearch();
      }
    }, 250);
  }
  document.getElementById("searchName").addEventListener("input", handleLiveSearchInput);
  document.getElementById("searchIdentifier").addEventListener("input", handleLiveSearchInput);

  // Manual scan trigger
  document.getElementById("scanNowBtn").addEventListener("click", async () => {
    const btn = document.getElementById("scanNowBtn");
    const box = document.getElementById("scanFeedback");
    box.className = "callout hidden";

    const headers = { "Content-Type": "application/json" };
    if (requiresAdminKey) {
      const key = window.prompt("Enter ADMIN_API_KEY to trigger a manual scan:");
      if (!key) return;
      headers["X-Admin-Key"] = key;
    }

    btn.disabled = true;
    btn.textContent = "Scanning…";
    try {
      const res = await fetch("/api/scan", {
        method: "POST",
        headers,
        body: JSON.stringify({ max_pages: 1 }),
      });
      const data = await res.json();
      if (!res.ok) {
        box.className = "callout callout-err";
        box.textContent = data.detail || "Scan failed.";
        return;
      }
      box.className = data.status === "failed" ? "callout callout-err" : "callout callout-ok";
      box.textContent =
        `Scan ${data.status}: checked ${data.posts_checked} posts, processed ${data.images_processed} new images, ` +
        `extracted ${data.entries_extracted} entries, found ${data.matches_found} matches.`;
      await Promise.all([loadHealth(), loadPosts(), runSearch()]);
    } catch {
      box.className = "callout callout-err";
      box.textContent = "Network error while triggering scan.";
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Scan Now";
    }
  });

  // Initial load
  loadHealth();
  loadPosts();
})();
