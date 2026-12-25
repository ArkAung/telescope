(() => {
  const I18N = {
    en: {
      heroTitle: "Find your name in seconds!",
      heroSubtitle:
        "Search published lists right away — or set an alert and we'll message you when your name appears.",
      tabSearch: "Search Now",
      tabWatch: "Get Alerts",
      searchPlaceholder: "Type your English name (e.g. ALEX MORGAN)",
      searchBtn: "Search",
      searchIdToggleClosed: "+ Add optional 6-char ID",
      searchIdToggleOpen: "− Hide optional ID",
      searchIdLabel: "Partial ID (optional — first 2 letters + 2 digits + last 2 digits)",
      searchIdPlaceholder: "e.g. AB12**56 or AB1256",
      searchIdle: "Type at least 3 letters to check all indexed lists.",
      searchTooShort: "Enter at least 3 letters (or add a partial ID).",
      searching: "Searching…",
      searchFailed: "Search failed. Please try again.",
      busyError: "Service is temporarily busy. Please try again in a few minutes.",
      foundTitle: "Good news — your name is on the list!",
      foundSub: (n) => `${n} matching entr${n === 1 ? "y" : "ies"} found.`,
      metaDate: "List Date",
      metaId: "Masked ID",
      metaNoId: "Not listed",
      metaPosted: "Posted",
      metaCategory: "Category",
      metaSeeNotice: "See original post",
      verifyBtn: "Verify Original Post",
      watchAnotherBtn: "Watch another name",
      notFoundTitle: "Not found yet — don't worry!",
      notFoundText: (q) => `We didn't find "${q}" in the indexed lists yet. Want us to watch it for you?`,
      notFoundEmptyText: "No matches found for that search. Try a shorter name or set up an alert.",
      watchThisNameBtn: (q) => `Watch "${q}"`,
      watchIntro:
        "Enter your English name below. We'll check existing lists first and let you turn on direct-message alerts in one tap.",
      subNameLabel: "Full Name (English)",
      subNamePlaceholder: "e.g. ALEX MORGAN",
      partialIdToggleClosed: "+ Add optional 6-char ID (more accurate)",
      partialIdToggleOpen: "− Skip optional ID (name only)",
      partialIdHelper:
        "Only the first 2 letters + 2 digits and last 2 digits are needed. The middle 2 digits are never collected.",
      segHintPrefix: "First 2 letters + 2 digits",
      segHintStars: "Skipped",
      segHintSuffix: "Last 2 digits",
      idPreviewEmpty: "Optional — leave blank if you only want to match by name.",
      idPreviewValid: (val) => `Will be saved as ${val} — middle 2 digits are never stored.`,
      idPreviewBadPrefix: "First box needs 2 letters + 2 digits (e.g. AB12 or A199).",
      idPreviewBadSuffix: "Second box needs the last 2 digits (e.g. 56).",
      notifyOnceLabel: "Stop watching automatically once my name is found",
      subSubmitBtn: "Create Alert",
      subSavingBtn: "Saving…",
      errPartialIncomplete: "Please enter both parts (e.g. AB12 and 56), or hide the optional ID.",
      errNetwork: "Network error while saving your alert. Please try again.",
      errGeneric: "Please check your inputs and try again.",
      celebrateTitle: "You're almost done!",
      celebrateSub: (name, idNote) => `Alert saved for ${name}${idNote}. Tap Start in the chat below to turn on instant messages.`,
      celebrateSubNoBot: (name, idNote) => `Your alert for ${name}${idNote} is saved and ready once the alert bot is connected.`,
      celebrateStep1: (handle) => `Tap the button below to open @${handle}.`,
      celebrateStep2: "Press Start in the chat — the bot will instantly confirm your alert is active.",
      openBotBtn: (handle) => `Open @${handle} & Tap Start`,
      manualSummary: "Button didn't open? Connect manually",
      manualSendText: (code, handle) => `Send ${code} to @${handle}`,
      copyBtn: "Copy code",
      copiedBtn: "Copied!",
      backToSearchBtn: "Back to Search",
      unsubscribeLink: "Stop this alert",
      immediateMatchSub: "Your one-time alert matched immediately — tap above to verify the original post.",
      freshnessText: (dateStr, count) => `Last checked: ${dateStr} · ${count.toLocaleString("en-US")} names indexed`,
      freshnessEmpty: (count) => `Ready · ${count.toLocaleString("en-US")} names indexed`,
      freshnessLoading: "Loading latest update…",
      freshnessUnavailable: "Status unavailable",
      footer: "Independent helper tool. Always verify details directly on the original published post.",
      idNoteSaved: (masked) => ` (${masked})`,
      idNoteNone: "",
    },
    my: {
      heroTitle: "သင့်အမည်ကို ချက်ချင်း ရှာဖွေပါ!",
      heroSubtitle:
        "စာရင်းတွေထဲမှာ ကိုယ့်အမည် ပါ/မပါ ချက်ချင်းရှာနိုင်ပါတယ် — မပါသေးရင် စောင့်ကြည့်ပေးဖို့ မှတ်ထားနိုင်ပါတယ်။",
      tabSearch: "ရှာဖွေမည်",
      tabWatch: "စောင့်ကြည့်မည်",
      searchPlaceholder: "အင်္ဂလိပ်အမည် ရိုက်ထည့်ပါ (ဥပမာ - ALEX MORGAN)",
      searchBtn: "ရှာဖွေမည်",
      searchIdToggleClosed: "+ နံပါတ်အတို ၆ လုံးနဲ့ တွဲရှာရန် (မထည့်လည်းရပါတယ်)",
      searchIdToggleOpen: "− နံပါတ်အတို မထည့်တော့ပါ",
      searchIdLabel: "နံပါတ်အတို (ရှေ့စာလုံး ၂ + ဂဏန်း ၂ + နောက်ဂဏန်း ၂)",
      searchIdPlaceholder: "ဥပမာ - AB12**56 သို့ AB1256",
      searchIdle: "စာလုံး ၃ လုံးအထက် ရိုက်ထည့်ပြီး ချက်ချင်း ရှာဖွေနိုင်ပါတယ်။",
      searchTooShort: "အနည်းဆုံး စာလုံး ၃ လုံး (သို့) နံပါတ် ရိုက်ထည့်ပေးပါ။",
      searching: "ရှာဖွေနေပါသည်…",
      searchFailed: "ရှာဖွေလို့ မရသေးပါ။ ခဏနေပြီး ထပ်စမ်းကြည့်ပေးပါ။",
      busyError: "လက်ရှိ ဝန်ဆောင်မှု ယာယီ မအားလပ်သေးပါ။ ခဏနေပြီး ထပ်စမ်းကြည့်ပေးပါ။",
      foundTitle: "သင့်အမည် တွေ့ရှိပါပြီ!",
      foundSub: (n) => `စာရင်းထဲမှာ ${n} ခု တွေ့ရှိပါတယ်။`,
      metaDate: "စာရင်းရက်စွဲ",
      metaId: "နံပါတ် (အတို)",
      metaNoId: "မပါဝင်ပါ",
      metaPosted: "တင်သည့်ရက်",
      metaCategory: "အမျိုးအစား",
      metaSeeNotice: "မူရင်းပို့စ်တွင် ကြည့်ပါ",
      verifyBtn: "မူရင်းပို့စ် ဖွင့်ကြည့်ရန်",
      watchAnotherBtn: "အခြားအမည် စောင့်ကြည့်ရန်",
      notFoundTitle: "စာရင်းထဲမှာ မတွေ့သေးပါ",
      notFoundText: (q) => `「${q}」 ကို လက်ရှိစာရင်းများထဲမှာ မတွေ့သေးပါ။ နောက်ထွက်မယ့် စာရင်းတွေမှာ စောင့်ကြည့်ပေးရမလား?`,
      notFoundEmptyText: "တိုက်ဆိုင်တဲ့ အမည် မတွေ့သေးပါ။ အမည်အတိုနဲ့ ထပ်ရှာကြည့်ပါ (သို့) စောင့်ကြည့်ပေးဖို့ မှတ်ထားနိုင်ပါတယ်။",
      watchThisNameBtn: (q) => `「${q}」 ကို စောင့်ကြည့်မည်`,
      watchIntro:
        "အင်္ဂလိပ်အမည် ရိုက်ထည့်လိုက်ပါ။ လက်ရှိစာရင်းထဲမှာ အရင်စစ်ပေးပြီး မတွေ့သေးရင် စောင့်ကြည့်ပေးပါမယ်။",
      subNameLabel: "အင်္ဂလိပ်အမည် အပြည့်အစုံ",
      subNamePlaceholder: "ဥပမာ - ALEX MORGAN",
      partialIdToggleClosed: "+ နံပါတ်အတို ၆ လုံး ထည့်ရန် (မထည့်လည်းရပါတယ်)",
      partialIdToggleOpen: "− နံပါတ်အတို မထည့်တော့ပါ (အမည်တစ်ခုတည်း)",
      partialIdHelper:
        "ရှေ့စာလုံး ၂ လုံး + ဂဏန်း ၂ လုံး နှင့် နောက်ဆုံးဂဏန်း ၂ လုံးသာ လိုအပ်ပါတယ်။ အလယ်ဂဏန်း ၂ လုံးကို လုံးဝ မသိမ်းပါ။",
      segHintPrefix: "ရှေ့စာလုံး ၂ + ဂဏန်း ၂",
      segHintStars: "မလိုပါ",
      segHintSuffix: "နောက်ဆုံး ဂဏန်း ၂",
      idPreviewEmpty: "မထည့်လည်းရပါတယ် — အမည်တစ်ခုတည်းနဲ့လည်း စောင့်ကြည့်နိုင်ပါတယ်။",
      idPreviewValid: (val) => `${val} အဖြစ် သိမ်းဆည်းပါမည် — အလယ်ဂဏန်း ၂ လုံးကို မသိမ်းပါ။`,
      idPreviewBadPrefix: "ပထမအကွက်မှာ စာလုံး ၂ လုံး + ဂဏန်း ၂ လုံး (ဥပမာ AB12) ရိုက်ထည့်ပါ။",
      idPreviewBadSuffix: "ဒုတိယအကွက်မှာ နောက်ဆုံးဂဏန်း ၂ လုံး (ဥပမာ 56) ရိုက်ထည့်ပါ။",
      notifyOnceLabel: "တစ်ကြိမ်တွေ့ပြီးရင် အလိုအလျောက် ရပ်ပေးပါ",
      subSubmitBtn: "စောင့်ကြည့်မည်",
      subSavingBtn: "သိမ်းဆည်းနေပါသည်…",
      errPartialIncomplete: "အကွက် ၂ ခုလုံး ဖြည့်ပေးပါ (ဥပမာ AB12 နဲ့ 56)၊ မထည့်ချင်ရင် နံပါတ်အတိုကို ပြန်ပိတ်ထားနိုင်ပါတယ်။",
      errNetwork: "ချိတ်ဆက်မှု အဆင်မပြေပါ။ ထပ်မံကြိုးစားပေးပါ။",
      errGeneric: "ဖြည့်ထားသော အချက်အလက်ကို ပြန်စစ်ပေးပါ။",
      celebrateTitle: "အဆင်ပြေပါပြီ!",
      celebrateSub: (name, idNote) => `${name}${idNote} ကို မှတ်ထားလိုက်ပါပြီ။ အောက်ကခလုတ်ကိုနှိပ်ပြီး Start နှိပ်လိုက်ရုံနဲ့ အမည်ပါလာတဲ့အခါ အကြောင်းကြားပေးပါမယ်။`,
      celebrateSubNoBot: (name, idNote) => `${name}${idNote} ကို မှတ်ထားလိုက်ပါပြီ။ ချိတ်ဆက်ပြီးတာနဲ့ အကြောင်းကြားပေးပါမယ်။`,
      celebrateStep1: (handle) => `အောက်ကခလုတ်ကိုနှိပ်ပြီး @${handle} ကို ဖွင့်ပါ။`,
      celebrateStep2: "ချက်ထဲမှာ Start နှိပ်လိုက်ရင် ပြီးပါပြီ — အတည်ပြုစာ ချက်ချင်း ပြန်ပို့ပေးပါမယ်။",
      openBotBtn: (handle) => `@${handle} ဖွင့်ပြီး Start နှိပ်ရန်`,
      manualSummary: "ခလုတ်မပွင့်ရင် ကိုယ်တိုင်ချိတ်ဆက်ရန်",
      manualSendText: (code, handle) => `@${handle} သို့ ${code} ပို့ပေးပါ`,
      copyBtn: "ကုဒ်ကူးရန်",
      copiedBtn: "ကူးပြီးပါပြီ!",
      backToSearchBtn: "ပင်မစာမျက်နှာသို့ ပြန်သွားမည်",
      unsubscribeLink: "ဒီသတိပေးချက်ကို ရပ်ရန်",
      immediateMatchSub: "စာရင်းထဲမှာ တွေ့ရှိပြီးသား ဖြစ်ပါတယ်။ အပေါ်ကခလုတ်ကိုနှိပ်ပြီး မူရင်းပို့စ်ကို စစ်ဆေးနိုင်ပါတယ်။",
      freshnessText: (dateStr, count) => `နောက်ဆုံး စစ်ဆေးချိန်: ${dateStr} · အမည် ${count.toLocaleString("en-US")} ခု`,
      freshnessEmpty: (count) => `အသင့်ဖြစ်ပါပြီ · အမည် ${count.toLocaleString("en-US")} ခု`,
      freshnessLoading: "အချက်အလက်များ ဖတ်နေပါသည်…",
      freshnessUnavailable: "အခြေအနေ ကြည့်မရသေးပါ",
      footer: "အကူအညီပေးတဲ့ ကိရိယာတစ်ခုသာ ဖြစ်ပါတယ်။ မူရင်းပို့စ်မှာ အမြဲ ပြန်တိုက်ဆိုင်စစ်ဆေးပေးပါ။",
      idNoteSaved: (masked) => ` (${masked})`,
      idNoteNone: "",
    },
  };

  let locale = "en";
  let userChoseLocale = false;
  let healthLoaded = false;
  let currentAppName = "Telescope";
  const customCopy = {
    heroSubtitleEn: "",
    heroSubtitleMy: "",
    idLabelEn: "",
    idLabelMy: "",
  };
  let currentBotHandle = "";
  let currentBotDeepLinkBase = "";
  let lastHealthData = null;
  let lastSearchPayload = null;
  let lastSubscribeData = null;
  let activeTab = "search";
  let searchIdOpen = false;
  let partialIdOpen = false;

  function t() {
    const base = I18N[locale] || I18N.en;
    if (locale === "my") {
      const idLabel = customCopy.idLabelMy || "နံပါတ်အတို";
      return {
        ...base,
        heroSubtitle: customCopy.heroSubtitleMy || base.heroSubtitle,
        searchIdToggleClosed: `+ ${idLabel} တွဲရှာရန် (မထည့်လည်းရပါတယ်)`,
        searchIdToggleOpen: `− ${idLabel} မထည့်တော့ပါ`,
        searchIdLabel: `${idLabel} (ရှေ့စာလုံး ၂ + ဂဏန်း ၂ + နောက်ဂဏန်း ၂)`,
        metaId: idLabel,
        partialIdToggleClosed: `+ ${idLabel} ထည့်ရန် (မထည့်လည်းရပါတယ်)`,
        partialIdToggleOpen: `− ${idLabel} မထည့်တော့ပါ (အမည်တစ်ခုတည်း)`,
        errPartialIncomplete: `အကွက် ၂ ခုလုံး ဖြည့်ပေးပါ (ဥပမာ AB12 နဲ့ 56)၊ မထည့်ချင်ရင် ${idLabel} ကို ပြန်ပိတ်ထားနိုင်ပါတယ်။`,
      };
    }
    const idLabel = customCopy.idLabelEn;
    return {
      ...base,
      heroSubtitle: customCopy.heroSubtitleEn || base.heroSubtitle,
      ...(idLabel
        ? {
            searchIdToggleClosed: `+ Add optional ${idLabel}`,
            searchIdToggleOpen: `− Hide optional ${idLabel}`,
            searchIdLabel: `${idLabel} (optional — first 2 letters + 2 digits + last 2 digits)`,
            metaId: idLabel,
            partialIdToggleClosed: `+ Add optional ${idLabel} (more accurate)`,
            partialIdToggleOpen: `− Skip optional ${idLabel} (name only)`,
          }
        : {}),
    };
  }

  const esc = (str) =>
    String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");

  const safeHref = (url) => {
    if (typeof url !== "string") return "";
    const trimmed = url.trim();
    return /^https?:\/\//i.test(trimmed) ? trimmed : "";
  };

  const PREFIX_RE = /^[A-Z][A-Z0-9]\d{2}$/;
  const SUFFIX_RE = /^\d{2}$/;

  function maskIdentifierPreview(raw) {
    const compact = raw.trim().toUpperCase().replace(/[\s\-_/]+/g, "");
    if (!compact) return { state: "empty", prefix: "", suffix: "" };
    const maskedMatch = compact.match(/^([A-Z0-9]{4})[*X.'"\-~+_]{1,4}([A-Z0-9]{2})$/);
    if (maskedMatch) return { state: "valid", prefix: maskedMatch[1], suffix: maskedMatch[2] };
    const partialMatch = compact.match(/^([A-Z][A-Z0-9]\d{2})(\d{2})$/);
    if (partialMatch) return { state: "valid", prefix: partialMatch[1], suffix: partialMatch[2] };
    const fullMatch = compact.match(/^([A-Z0-9]{4})[A-Z0-9]{1,3}([A-Z0-9]{2})$/);
    if (fullMatch && compact.length >= 7 && compact.length <= 9) {
      return { state: "valid", prefix: fullMatch[1], suffix: fullMatch[2] };
    }
    return { state: "invalid", prefix: "", suffix: "" };
  }

  function formatDate(iso, short = false) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString(
        "en-US",
        short ? { dateStyle: "medium" } : { dateStyle: "medium", timeStyle: "short" }
      );
    } catch {
      return iso;
    }
  }

  function applyBranding() {
    const titleEl = document.querySelector(".brand-title");
    if (titleEl) titleEl.textContent = currentAppName;
    document.title = locale === "my" ? `${currentAppName} — အမည်ရှာဖွေရေးနှင့် သတိပေးချက်` : `${currentAppName} — List Alerts`;
  }

  function updateFreshness() {
    const el = document.getElementById("freshnessText");
    if (!lastHealthData) {
      el.textContent = healthLoaded ? t().freshnessUnavailable : t().freshnessLoading;
      return;
    }
    const count = Number(lastHealthData.entries_count || 0);
    if (lastHealthData.last_scan) {
      const ts = lastHealthData.last_scan.finished_at || lastHealthData.last_scan.started_at;
      el.textContent = t().freshnessText(formatDate(ts, false), count);
    } else {
      el.textContent = t().freshnessEmpty(count);
    }
  }

  function updateIdPreview() {
    const preview = document.getElementById("maskPreview");
    preview.classList.remove("valid", "invalid");
    const prefix = document.getElementById("subIdPrefix").value.trim().toUpperCase();
    const suffix = document.getElementById("subIdSuffix").value.trim();

    if (!prefix && !suffix) {
      preview.textContent = t().idPreviewEmpty;
      return;
    }
    if (PREFIX_RE.test(prefix) && SUFFIX_RE.test(suffix)) {
      preview.classList.add("valid");
      preview.textContent = t().idPreviewValid(`${prefix}**${suffix}`);
      return;
    }
    preview.classList.add("invalid");
    preview.textContent = prefix && !PREFIX_RE.test(prefix) ? t().idPreviewBadPrefix : t().idPreviewBadSuffix;
  }

  function applyLocaleStrings() {
    const d = t();
    document.documentElement.lang = locale;
    document.getElementById("langMy").classList.toggle("active", locale === "my");
    document.getElementById("langEn").classList.toggle("active", locale === "en");

    document.getElementById("heroTitle").textContent = d.heroTitle;
    document.getElementById("heroSubtitle").textContent = d.heroSubtitle;
    document.getElementById("tabSearchLabel").textContent = d.tabSearch;
    document.getElementById("tabWatchLabel").textContent = d.tabWatch;

    document.getElementById("searchName").placeholder = d.searchPlaceholder;
    document.getElementById("searchBtnLabel").textContent = d.searchBtn;
    document.getElementById("toggleSearchIdBtn").textContent = searchIdOpen
      ? d.searchIdToggleOpen
      : d.searchIdToggleClosed;
    document.getElementById("searchIdLabel").textContent = d.searchIdLabel;
    document.getElementById("searchIdentifier").placeholder = d.searchIdPlaceholder;

    document.getElementById("watchIntro").textContent = d.watchIntro;
    document.getElementById("subNameLabel").textContent = d.subNameLabel;
    document.getElementById("subName").placeholder = d.subNamePlaceholder;
    document.getElementById("togglePartialIdBtn").textContent = partialIdOpen
      ? d.partialIdToggleOpen
      : d.partialIdToggleClosed;
    document.getElementById("partialIdHelper").textContent = d.partialIdHelper;
    document.getElementById("segHintPrefix").textContent = d.segHintPrefix;
    document.getElementById("segHintStars").textContent = d.segHintStars;
    document.getElementById("segHintSuffix").textContent = d.segHintSuffix;
    document.getElementById("notifyOnceLabel").textContent = d.notifyOnceLabel;
    document.getElementById("subSubmitLabel").textContent = d.subSubmitBtn;
    document.getElementById("footerText").textContent = d.footer;

    applyBranding();
    updateFreshness();
    updateIdPreview();

    if (lastSearchPayload) {
      renderSearchResults(lastSearchPayload.data, lastSearchPayload.query);
    } else {
      document.getElementById("searchMeta").textContent = d.searchIdle;
    }
    if (lastSubscribeData) {
      renderSubscribeSuccess(lastSubscribeData);
    }
  }

  function setLocale(nextLocale, manual = false) {
    if (nextLocale !== "my" && nextLocale !== "en") return;
    if (manual) userChoseLocale = true;
    locale = nextLocale;
    applyLocaleStrings();
  }

  function setActiveTab(nextTab) {
    activeTab = nextTab;
    const isSearch = nextTab === "search";
    document.getElementById("tabSearch").classList.toggle("active", isSearch);
    document.getElementById("tabSearch").setAttribute("aria-selected", String(isSearch));
    document.getElementById("tabWatch").classList.toggle("active", !isSearch);
    document.getElementById("tabWatch").setAttribute("aria-selected", String(!isSearch));
    document.getElementById("searchPanel").classList.toggle("hidden", !isSearch);
    document.getElementById("watchPanel").classList.toggle("hidden", isSearch);
  }

  function buildMatchCardHtml(item) {
    const d = t();
    const listDate = item.list_date || d.metaSeeNotice;
    const idVal = item.masked_identifier || d.metaNoId;
    const postedVal = item.posted_at ? formatDate(item.posted_at, true) : "";
    const catVal =
      item.from_category && item.to_category ? `${item.from_category} → ${item.to_category}` : "";

    const safeSourceUrl = safeHref(item.source_url);
    const verifyBtn = safeSourceUrl
      ? `<a class="btn btn-green" href="${esc(safeSourceUrl)}" target="_blank" rel="noopener noreferrer">${esc(d.verifyBtn)} ↗</a>`
      : "";

    return `
      <article class="match-card">
        <div class="match-name">${esc(item.raw_name || item.name)}</div>
        <div class="match-meta-grid">
          <div class="meta-tile">
            <span class="meta-label">📅 ${esc(d.metaDate)}</span>
            <span class="meta-value">${esc(listDate)}</span>
          </div>
          <div class="meta-tile">
            <span class="meta-label">🪪 ${esc(d.metaId)}</span>
            <span class="meta-value mono">${esc(idVal)}</span>
          </div>
          ${catVal ? `<div class="meta-tile"><span class="meta-label">↔️ ${esc(d.metaCategory)}</span><span class="meta-value">${esc(catVal)}</span></div>` : ""}
          ${postedVal ? `<div class="meta-tile"><span class="meta-label">🕒 ${esc(d.metaPosted)}</span><span class="meta-value">${esc(postedVal)}</span></div>` : ""}
        </div>
        <div class="match-actions">
          ${verifyBtn}
          <button type="button" class="btn btn-ghost btn-sm js-watch-another">${esc(d.watchAnotherBtn)}</button>
        </div>
      </article>
    `;
  }

  function renderSearchResults(data, query) {
    const d = t();
    const meta = document.getElementById("searchMeta");
    const container = document.getElementById("searchResults");

    if (!data.results || data.results.length === 0) {
      meta.textContent = "";
      const cleanQ = (query || "").trim().toUpperCase();
      const bodyText = cleanQ ? d.notFoundText(cleanQ) : d.notFoundEmptyText;
      const ctaBtn = cleanQ
        ? `<button type="button" class="btn btn-amber" id="pivotWatchBtn">${esc(d.watchThisNameBtn(cleanQ))} →</button>`
        : `<button type="button" class="btn btn-amber" id="pivotWatchBtn">${esc(d.tabWatch)} →</button>`;
      container.innerHTML = `
        <div class="not-found-card">
          <p class="not-found-title">${esc(d.notFoundTitle)}</p>
          <p class="not-found-text">${esc(bodyText)}</p>
          ${ctaBtn}
        </div>
      `;
      const pivotBtn = document.getElementById("pivotWatchBtn");
      if (pivotBtn) {
        pivotBtn.addEventListener("click", () => {
          lastSubscribeData = null;
          document.getElementById("subResult").classList.add("hidden");
          if (cleanQ) document.getElementById("subName").value = cleanQ;
          const sid = document.getElementById("searchIdentifier").value.trim();
          const parsed = maskIdentifierPreview(sid);
          if (parsed.state === "valid") {
            partialIdOpen = true;
            document.getElementById("partialIdWrap").classList.remove("hidden");
            document.getElementById("togglePartialIdBtn").setAttribute("aria-expanded", "true");
            document.getElementById("togglePartialIdBtn").textContent = t().partialIdToggleOpen;
            document.getElementById("subIdPrefix").value = parsed.prefix;
            document.getElementById("subIdSuffix").value = parsed.suffix;
            updateIdPreview();
          }
          setActiveTab("watch");
          document.getElementById("subName").focus();
        });
      }
      return;
    }

    meta.textContent = "";
    container.innerHTML = `
      <div class="found-group">
        <div class="found-banner">
          <span class="found-check" aria-hidden="true">✓</span>
          <div>
            <p class="found-banner-title">${esc(d.foundTitle)}</p>
            <p class="found-banner-sub">${esc(d.foundSub(data.count))}</p>
          </div>
        </div>
        <div class="found-cards-list">
          ${data.results.map(buildMatchCardHtml).join("")}
        </div>
      </div>
    `;

    container.querySelectorAll(".js-watch-another").forEach((btn) => {
      btn.addEventListener("click", () => {
        lastSubscribeData = null;
        document.getElementById("subResult").classList.add("hidden");
        document.getElementById("subName").value = "";
        setActiveTab("watch");
        document.getElementById("subName").focus();
      });
    });
  }

  const searchCache = new Map();
  const SEARCH_CACHE_MAX = 50;
  const SEARCH_CACHE_TTL_MS = 300000;

  async function runSearch(e) {
    if (e) e.preventDefault();
    const d = t();
    const q = document.getElementById("searchName").value.trim();
    const identifier = document.getElementById("searchIdentifier").value.trim();
    const meta = document.getElementById("searchMeta");
    const container = document.getElementById("searchResults");

    let safeIdentifier = identifier;
    if (identifier) {
      const parsed = maskIdentifierPreview(identifier);
      if (parsed.state === "valid") {
        safeIdentifier = `${parsed.prefix}**${parsed.suffix}`;
      }
    }

    if (!q && !safeIdentifier) {
      lastSearchPayload = null;
      meta.textContent = d.searchIdle;
      container.innerHTML = "";
      return;
    }

    if (q.length < 3 && !safeIdentifier) {
      lastSearchPayload = null;
      meta.textContent = d.searchTooShort;
      container.innerHTML = "";
      return;
    }

    const cacheKey = `${q.toLowerCase()}|${safeIdentifier.toLowerCase()}|10`;

    const cached = searchCache.get(cacheKey);
    if (cached && Date.now() - cached.ts < SEARCH_CACHE_TTL_MS) {
      lastSearchPayload = { data: cached.data, query: q };
      renderSearchResults(cached.data, q);
      return;
    }

    meta.textContent = d.searching;
    try {
      const res = await fetch("/api/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ q, identifier: safeIdentifier, limit: 10 }),
      });
      if (!res.ok) {
        lastSearchPayload = null;
        container.innerHTML = "";
        meta.textContent = res.status === 503 || res.status === 429 ? d.busyError : d.searchFailed;
        return;
      }
      const data = await res.json();
      if (searchCache.size >= SEARCH_CACHE_MAX) {
        searchCache.delete(searchCache.keys().next().value);
      }
      searchCache.set(cacheKey, { data, ts: Date.now() });
      lastSearchPayload = { data, query: q };
      renderSearchResults(data, q);
    } catch {
      lastSearchPayload = null;
      container.innerHTML = "";
      meta.textContent = d.searchFailed;
    }
  }

  function renderSubscribeSuccess(data) {
    const d = t();
    const box = document.getElementById("subResult");
    const idNote = data.masked_identifier ? d.idNoteSaved(data.masked_identifier) : d.idNoteNone;

    if (data.immediate_matches && data.immediate_matches.length > 0 && data.status === "matched") {
      box.className = "result-panel";
      box.innerHTML = `
        <div class="found-group">
          <div class="found-banner">
            <span class="found-check" aria-hidden="true">✓</span>
            <div>
              <p class="found-banner-title">${esc(d.foundTitle)}</p>
              <p class="found-banner-sub">${esc(d.immediateMatchSub)}</p>
            </div>
          </div>
          <div class="found-cards-list">
            ${data.immediate_matches.map(buildMatchCardHtml).join("")}
          </div>
        </div>
      `;
      box.querySelectorAll(".js-watch-another").forEach((btn) => {
        btn.addEventListener("click", () => {
          lastSubscribeData = null;
          box.classList.add("hidden");
          document.getElementById("subName").value = "";
          document.getElementById("subName").focus();
        });
      });
      return;
    }

    let actionHtml = "";
    let subText = d.celebrateSubNoBot(data.name, idNote);
    const safeBotLink = safeHref(data.bot_deep_link);
    if (safeBotLink && currentBotHandle) {
      subText = d.celebrateSub(data.name, idNote);
      const linkCmd = `/link ${data.bot_link_token}`;
      actionHtml = `
        <ol class="activate-steps">
          <li>${esc(d.celebrateStep1(currentBotHandle))}</li>
          <li>${esc(d.celebrateStep2)}</li>
        </ol>
        <div class="activate-actions">
          <a class="btn btn-green btn-full" href="${esc(safeBotLink)}" target="_blank" rel="noopener noreferrer">${esc(d.openBotBtn(currentBotHandle))} ↗</a>
          <button type="button" class="btn btn-ghost btn-full" id="backToSearchBtn">${esc(d.backToSearchBtn)}</button>
        </div>
        <details class="manual-link-details">
          <summary>${esc(d.manualSummary)}</summary>
          <div class="manual-link-body">
            <span>${esc(d.manualSendText(linkCmd, currentBotHandle))}</span>
            <button type="button" class="btn btn-ghost btn-sm" id="copyLinkCmdBtn">${esc(d.copyBtn)}</button>
          </div>
        </details>
      `;
    } else {
      actionHtml = `
        <div class="activate-actions">
          <button type="button" class="btn btn-ghost btn-full" id="backToSearchBtn">${esc(d.backToSearchBtn)}</button>
        </div>
      `;
    }

    box.className = "result-panel";
    box.innerHTML = `
      <div class="celebrate-card">
        <img src="/static/img/mascot-celebrate.webp" alt="" class="celebrate-mascot" width="132" height="132" />
        <h2 class="celebrate-title">${esc(d.celebrateTitle)}</h2>
        <p class="celebrate-sub">${esc(subText)}</p>
        ${actionHtml}
        <a class="unsub-link" href="${esc(data.unsubscribe_url)}">${esc(d.unsubscribeLink)}</a>
      </div>
    `;

    const backBtn = document.getElementById("backToSearchBtn");
    if (backBtn) {
      backBtn.addEventListener("click", () => {
        setActiveTab("search");
        document.getElementById("searchName").focus();
      });
    }

    const copyBtn = document.getElementById("copyLinkCmdBtn");
    if (copyBtn && data.bot_link_token) {
      copyBtn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(`/link ${data.bot_link_token}`);
          copyBtn.textContent = t().copiedBtn;
        } catch {
          copyBtn.textContent = `/link ${data.bot_link_token}`;
        }
      });
    }
  }

  async function loadHealth() {
    try {
      const res = await fetch("/api/health");
      const data = await res.json();
      lastHealthData = data;
      healthLoaded = true;
      if (data.app_name) currentAppName = data.app_name;
      customCopy.heroSubtitleEn = (data.hero_subtitle_en || "").trim();
      customCopy.heroSubtitleMy = (data.hero_subtitle_my || "").trim();
      customCopy.idLabelEn = (data.id_label_en || "").trim();
      customCopy.idLabelMy = (data.id_label_my || "").trim();
      currentBotHandle = data.bot_handle || "";
      currentBotDeepLinkBase = data.bot_deep_link_base || "";
      if (!userChoseLocale && (data.app_locale === "my" || data.app_locale === "en")) {
        locale = data.app_locale;
      }
      applyLocaleStrings();
    } catch {
      lastHealthData = null;
      healthLoaded = true;
      applyLocaleStrings();
    }
  }

  // Wire UI events
  document.getElementById("langMy").addEventListener("click", () => setLocale("my", true));
  document.getElementById("langEn").addEventListener("click", () => setLocale("en", true));
  document.getElementById("tabSearch").addEventListener("click", () => setActiveTab("search"));
  document.getElementById("tabWatch").addEventListener("click", () => setActiveTab("watch"));

  document.getElementById("toggleSearchIdBtn").addEventListener("click", () => {
    searchIdOpen = !searchIdOpen;
    document.getElementById("searchIdWrap").classList.toggle("hidden", !searchIdOpen);
    document.getElementById("toggleSearchIdBtn").setAttribute("aria-expanded", String(searchIdOpen));
    document.getElementById("toggleSearchIdBtn").textContent = searchIdOpen
      ? t().searchIdToggleOpen
      : t().searchIdToggleClosed;
    if (searchIdOpen) document.getElementById("searchIdentifier").focus();
  });

  document.getElementById("togglePartialIdBtn").addEventListener("click", () => {
    partialIdOpen = !partialIdOpen;
    document.getElementById("partialIdWrap").classList.toggle("hidden", !partialIdOpen);
    document.getElementById("togglePartialIdBtn").setAttribute("aria-expanded", String(partialIdOpen));
    document.getElementById("togglePartialIdBtn").textContent = partialIdOpen
      ? t().partialIdToggleOpen
      : t().partialIdToggleClosed;
    if (partialIdOpen) document.getElementById("subIdPrefix").focus();
    updateIdPreview();
  });

  const prefixInput = document.getElementById("subIdPrefix");
  const suffixInput = document.getElementById("subIdSuffix");
  prefixInput.addEventListener("input", () => {
    const cleaned = prefixInput.value.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 4);
    prefixInput.value = cleaned;
    if (cleaned.length === 4) suffixInput.focus();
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
    if (e.key === "Backspace" && suffixInput.value === "") prefixInput.focus();
  });

  document.getElementById("searchForm").addEventListener("submit", runSearch);
  let searchDebounceTimer = null;
  function handleLiveSearch() {
    window.clearTimeout(searchDebounceTimer);
    searchDebounceTimer = window.setTimeout(() => {
      const q = document.getElementById("searchName").value.trim();
      const id = document.getElementById("searchIdentifier").value.trim();
      if (!q && !id) {
        lastSearchPayload = null;
        document.getElementById("searchMeta").textContent = t().searchIdle;
        document.getElementById("searchResults").innerHTML = "";
        return;
      }
      if (q.length >= 2 || id.length >= 4) {
        runSearch();
      }
    }, 400);
  }
  document.getElementById("searchName").addEventListener("input", handleLiveSearch);
  document.getElementById("searchIdentifier").addEventListener("input", handleLiveSearch);

  document.getElementById("subscribeForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const d = t();
    const btn = document.getElementById("subSubmitBtn");
    const btnLabel = document.getElementById("subSubmitLabel");
    const box = document.getElementById("subResult");
    box.className = "result-panel hidden";
    lastSubscribeData = null;

    let identifierValue = null;
    if (partialIdOpen) {
      const prefix = prefixInput.value.trim().toUpperCase();
      const suffix = suffixInput.value.trim();
      if (prefix || suffix) {
        if (!PREFIX_RE.test(prefix) || !SUFFIX_RE.test(suffix)) {
          box.className = "result-panel";
          box.innerHTML = `<div class="error-box">${esc(d.errPartialIncomplete)}</div>`;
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
    btnLabel.textContent = d.subSavingBtn;
    try {
      const res = await fetch("/api/subscriptions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        const msg =
          res.status === 503 || res.status === 429
            ? d.busyError
            : typeof data.detail === "string"
              ? data.detail
              : d.errGeneric;
        box.className = "result-panel";
        box.innerHTML = `<div class="error-box">${esc(msg)}</div>`;
        return;
      }

      lastSubscribeData = data;
      renderSubscribeSuccess(data);
      box.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch {
      box.className = "result-panel";
      box.innerHTML = `<div class="error-box">${esc(d.errNetwork)}</div>`;
    } finally {
      btn.disabled = false;
      btnLabel.textContent = t().subSubmitBtn;
    }
  });

  // Boot
  applyLocaleStrings();
  loadHealth();
  void currentBotDeepLinkBase;
  void activeTab;
})();
