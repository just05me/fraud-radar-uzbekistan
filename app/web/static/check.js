/* Public check page = Telegram mini app. No SDK: initData and theme come from the launch URL hash. */
(() => {
  "use strict";
  const T = JSON.parse(document.getElementById("i18n").textContent);
  const $ = (s) => document.querySelector(s);
  const form = $("#check"), text = $("#text"), file = $("#file"), fname = $("#fname"), go = $("#go"), out = $("#result");

  // ---- Telegram Web App (works without telegram-web-app.js)
  const hash = new URLSearchParams(location.hash.slice(1));
  let initData = hash.get("tgWebAppData") || sessionStorage.getItem("fr_init") || "";
  if (hash.get("tgWebAppData")) sessionStorage.setItem("fr_init", initData);
  const inTelegram = !!initData;
  const postEvent = (type, data = {}) => {
    try {
      if (window.TelegramWebviewProxy) window.TelegramWebviewProxy.postEvent(type, JSON.stringify(data));
      else if (window.external && "notify" in window.external) window.external.notify(JSON.stringify({ eventType: type, eventData: data }));
      else if (window.parent !== window) window.parent.postMessage(JSON.stringify({ eventType: type, eventData: data }), "*");
    } catch { /* not inside Telegram */ }
  };
  if (inTelegram) {
    try {
      const theme = JSON.parse(hash.get("tgWebAppThemeParams") || "null");
      if (theme) {
        const r = document.documentElement.style;
        if (theme.secondary_bg_color) r.setProperty("--bg", theme.secondary_bg_color);
        if (theme.bg_color) { r.setProperty("--surface", theme.bg_color); r.setProperty("--chrome", theme.secondary_bg_color || theme.bg_color); }
        if (theme.text_color) r.setProperty("--text", theme.text_color);
        if (theme.hint_color) r.setProperty("--text-2", theme.hint_color);
        if (theme.link_color) r.setProperty("--accent", theme.link_color);
        if (theme.button_color) r.setProperty("--accent-fill", theme.button_color);
      }
    } catch { /* keep our palette */ }
    postEvent("web_app_ready");
    postEvent("web_app_expand");
  }
  // multimodal feedback, fired on the same frame as the result appears; only for the verdict itself
  const haptic = (level) => {
    if (!inTelegram) return;
    const map = { C: "error", B: "warning", A: "success" };
    if (map[level]) postEvent("web_app_trigger_haptic_feedback", { type: "notification", notification_type: map[level] });
  };

  // ---- helpers
  const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
  const busy = (on) => {
    go.disabled = on;
    go.replaceChildren(on ? el("span", "spinner") : el("span", "label", T.check));
    if (on) go.append(el("span", "label", T.checking));
  };
  file.addEventListener("change", () => { fname.textContent = file.files[0]?.name || T.file_hint; });
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) form.requestSubmit(); });

  const post = async (url, data) => {
    const fd = new FormData();
    Object.entries(data).forEach(([k, v]) => fd.append(k, v));
    const r = await fetch(url, { method: "POST", body: fd, credentials: "same-origin" });
    return r.json().catch(() => ({}));
  };

  // ---- check
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!text.value.trim() && !file.files.length) { text.focus(); return; }
    const fd = new FormData(form);
    fd.append("lang", T.lang);
    fd.append("init_data", initData);
    if (!file.files.length) fd.delete("file");
    busy(true);
    let res;
    try {
      const r = await fetch("/api/check", { method: "POST", body: fd, credentials: "same-origin" });
      res = await r.json();
      if (r.status === 429) res = { status: "failed", level: "N", message: T.rate };
    } catch {
      res = { status: "failed", level: "N", message: T.error };
    }
    busy(false);
    render(res);
  });

  function render(r) {
    const level = r.status === "failed" ? "N" : r.level || "N";
    const card = el("article", `result lv-${level} materialize`);
    const head = el("div", "result-head");
    head.append(el("div", "result-badge", level === "N" ? "?" : level));
    const titles = el("div");
    titles.append(el("div", "result-title", r.status === "failed" ? T.error.split(".")[0] : r.title || ""));
    if (r.scheme_name) titles.append(el("div", "result-sub", r.scheme_name));
    head.append(titles);
    card.append(head);

    const body = el("div", "result-body");
    if (r.message) body.append(el("div", "result-msg", r.message));
    if (r.campaign) body.append(el("div", "camp-hint", r.campaign));
    if (r.reasons?.length) {
      const box = el("div");
      if (level !== "A") box.append(el("div", "t-label", T.why_label));
      const ul = el("ul", "reasons");
      r.reasons.forEach((x) => ul.append(el("li", null, x)));
      box.append(ul);
      body.append(box);
    }
    if (r.apk) {
      const a = el("div", "apk-box");
      a.append(el("b", null, "APK " + (r.apk.package || "")));
      if (r.apk.dangerous?.length) a.append(el("span", "mono", T.apk_perms + ": " + r.apk.dangerous.join(", ")));
      body.append(a);
    }
    if (r.advice) {
      const todo = el("div", "todo");
      if (level !== "A") todo.append(el("b", null, T.todo_label));
      todo.append(document.createTextNode(r.advice));
      body.append(todo);
    }
    if (r.extracted) {
      const d = el("details");
      d.append(el("summary", "t-cap", T.extracted));
      d.append(el("div", "extracted", r.extracted));
      body.append(d);
    }
    if (r.status !== "failed" && level !== "N") body.append(el("p", "note", T.level_note));
    const again = el("button", "btn", T.again);
    again.type = "button";
    again.addEventListener("click", () => { form.reset(); fname.textContent = T.file_hint; out.replaceChildren(); text.focus(); scrollTo({ top: 0, behavior: "smooth" }); });
    body.append(again);
    card.append(body);

    if (r.status !== "failed" && ["A", "B", "C"].includes(level) && !localStorage.getItem("fr_profile")) card.append(profile());
    out.replaceChildren(card);
    haptic(level);
    card.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  }

  // ---- optional profile, then subscription (Telegram only)
  function select(name, label, options) {
    const s = el("select", "select");
    s.name = name;
    s.setAttribute("aria-label", label);
    s.append(new Option(label, ""));
    options.forEach(([v, l]) => s.append(new Option(l, v)));
    return s;
  }
  function profile() {
    const box = el("div", "profile");
    box.append(el("div", "t-cap", T.profile_intro));
    const row = el("div", "row");
    const age = select("age_group", T.ask_age, T.ages), gender = select("gender", T.ask_gender, T.genders), region = select("region", T.ask_region, T.regions);
    row.append(age, gender, region);
    const btns = el("div", "btn-row");
    const save = el("button", "btn btn-primary", T.save), skip = el("button", "btn btn-plain", T.skip);
    save.type = skip.type = "button";
    btns.append(save, skip);
    box.append(row, btns);
    const done = async (send) => {
      localStorage.setItem("fr_profile", "1");
      if (send) await post("/api/profile", { init_data: initData, lang: T.lang, age_group: age.value, gender: gender.value, region: region.value });
      box.replaceChildren(el("div", "t-cap", send ? T.thanks : ""));
      offerSubscription(box);
    };
    save.addEventListener("click", () => done(true));
    skip.addEventListener("click", () => done(false));
    return box;
  }
  function offerSubscription(box) {
    if (!inTelegram) {
      box.append(el("div", "t-cap", T.sub_web));
      if (T.bot_url) { const a = el("a", "btn", T.bot); a.href = T.bot_url; a.rel = "noopener"; box.append(a); }
      return;
    }
    box.append(el("div", null, T.sub_offer));
    const btns = el("div", "btn-row");
    const yes = el("button", "btn btn-primary", T.yes), no = el("button", "btn", T.no);
    yes.type = no.type = "button";
    btns.append(yes, no);
    box.append(btns);
    yes.addEventListener("click", async () => {
      const r = await post("/api/subscribe", { init_data: initData, lang: T.lang, on: "1" });
      box.replaceChildren(el("div", "t-cap", r.ok ? T.subscribed : T.error));
    });
    no.addEventListener("click", () => box.replaceChildren(el("div", "t-cap", T.not_subscribed)));
  }
})();
