/* Check screen = Telegram mini app. The answer replaces the form; one tap brings the form back. */
(() => {
  "use strict";
  const T = JSON.parse(document.getElementById("i18n").textContent);
  const $ = (s) => document.querySelector(s);
  const ask = $("#ask"), form = $("#check"), text = $("#text"), file = $("#file"), fname = $("#fname"), go = $("#go"), out = $("#result");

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
  if (inTelegram) { postEvent("web_app_ready"); postEvent("web_app_expand"); }
  // haptic on the same frame as the verdict, only for the verdict itself
  const haptic = (level) => {
    if (!inTelegram) return;
    const map = { C: "error", B: "warning", A: "success" };
    if (map[level]) postEvent("web_app_trigger_haptic_feedback", { type: "notification", notification_type: map[level] });
  };

  // ---- helpers
  const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
  const SVG = {
    A: '<path d="m5 12.5 4.5 4.5L19 7.5"/>', B: '<path d="M12 6.5v7M12 17.5h.01"/>', C: '<path d="M7 7l10 10M17 7 7 17"/>',
    N: '<path d="M9.2 9.3a2.9 2.9 0 1 1 3.9 2.7c-.7.3-1.1.9-1.1 1.6v.6M12 17.5h.01"/>',
    people: '<circle cx="9" cy="8" r="3.4"/><path d="M2.8 20a6.2 6.2 0 0 1 12.4 0"/><path d="M16 4.7a3.4 3.4 0 0 1 0 6.6M18 14.2a6.2 6.2 0 0 1 3.2 5.8"/>',
  };
  const svg = (name) => {
    const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", "2"); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
    s.setAttribute("aria-hidden", "true"); s.innerHTML = SVG[name]; // static markup, never user data
    return s;
  };
  const busy = (on) => {
    go.disabled = on;
    go.replaceChildren(on ? el("span", "spinner") : el("span", "label", T.check));
    if (on) go.append(el("span", "label", T.checking));
  };
  file.addEventListener("change", () => { fname.textContent = file.files[0]?.name || ""; });
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) form.requestSubmit(); });
  const post = async (url, data) => {
    const fd = new FormData();
    Object.entries(data).forEach(([k, v]) => fd.append(k, v));
    const r = await fetch(url, { method: "POST", body: fd, credentials: "same-origin" });
    return r.json().catch(() => ({}));
  };
  const showForm = () => {
    form.reset(); fname.textContent = "";
    out.replaceChildren(); ask.hidden = false;
    scrollTo({ top: 0 }); text.focus();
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
    const card = el("article", `result lv-${level} appear`);
    const top = el("div", "result-head");
    const ic = el("div", "result-icon"); ic.append(svg(level));
    top.append(ic, el("div", "result-title", r.status === "failed" ? T.error.split(".")[0] : r.status_label || r.verdict || r.title || ""));
    if (r.category_label) top.append(el("div", "result-sub", `${T.category_label}: ${r.category_label}`));
    else if (r.scheme_name) top.append(el("div", "result-sub", r.scheme_name));
    if (r.reported) { const rp = el("span", "reported"); rp.append(svg("people"), document.createTextNode(T.reported.replace("{n}", r.reported))); top.append(rp); }
    card.append(top);

    const body = el("div", "result-body");
    if (r.message) body.append(el("div", "result-msg", r.message));

    if (r.status !== "failed") {
      const signs = r.detected_signs?.length ? r.detected_signs : (level !== "A" ? (r.reasons || []) : []);
      if (signs.length) {
        body.append(el("div", "t-label", T.detected_label));
        const ul = el("ul", "reasons");
        signs.forEach((x) => ul.append(el("li", null, x)));
        body.append(ul);
      }
      if (r.indicators?.length) {
        body.append(el("div", "t-label", T.indicators_label));
        const ul = el("ul", "reasons");
        r.indicators.forEach((ind) => ul.append(el("li", null, `${ind.label}: ${ind.value}`)));
        body.append(ul);
      }
      const simText = r.similar_count > 0 ? `${r.similar_count}` : T.none_label;
      body.append(el("div", "t-cap", `${T.similar_label}: ${simText}`));
      const campText = r.campaign_info?.text || T.none_label;
      body.append(el("div", "t-cap", `${T.campaigns_label}: ${campText}`));

      const recs = r.recommendations?.length ? r.recommendations : (r.advice ? [r.advice] : []);
      if (recs.length) {
        body.append(el("div", "t-label", T.recs_label));
        const ul = el("ul", "reasons");
        recs.forEach((x) => ul.append(el("li", null, x)));
        body.append(ul);
      }
      if (r.disclaimer) body.append(el("div", "t-cap", r.disclaimer));
    }

    if (r.apk) {
      const a = el("div", "apk-box");
      a.append(el("b", null, "APK " + (r.apk.package || "")));
      if (r.apk.dangerous?.length) a.append(el("span", "mono", T.apk_perms + ": " + r.apk.dangerous.join(", ")));
      body.append(a);
    }
    if (r.extracted) {
      const d = el("details", "inline");
      d.append(el("summary", null, T.extracted), el("div", "extracted", r.extracted));
      body.append(d);
    }

    const actions = el("div", "row");
    if (r.scheme_id) {
      const more = el("a", "btn btn-primary", T.more_scheme);
      more.href = `/schemes/${r.scheme_id}`;
      actions.append(more);
    }
    const rep = el("button", "btn", T.report_btn);
    rep.type = "button";
    rep.addEventListener("click", () => {
      rep.disabled = true;
      actions.after(el("div", "t-cap", T.report_done));
    });
    actions.append(rep);
    const again = el("button", "btn btn-lg", T.again);
    again.type = "button";
    again.addEventListener("click", showForm);
    actions.append(again);
    body.append(actions);
    card.append(body);

    if (r.status !== "failed" && ["A", "B", "C"].includes(level) && !localStorage.getItem("fr_profile")) card.append(profile());
    ask.hidden = true;
    out.replaceChildren(card);
    haptic(level);
    scrollTo({ top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }

  // ---- optional profile (once, one line), then subscription (Telegram only)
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
    box.append(el("div", "t-label", T.profile));
    const row = el("div", "row");
    const age = select("age_group", T.ask_age, T.ages), gender = select("gender", T.ask_gender, T.genders), region = select("region", T.ask_region, T.regions);
    const save = el("button", "btn btn-primary", T.save), skip = el("button", "btn btn-plain", T.skip);
    save.type = skip.type = "button";
    row.append(age, gender, region, save, skip);
    box.append(row);
    const done = async (send) => {
      localStorage.setItem("fr_profile", "1");
      if (send) await post("/api/profile", { init_data: initData, lang: T.lang, age_group: age.value, gender: gender.value, region: region.value });
      box.replaceChildren();
      if (send) box.append(el("div", "t-cap", T.thanks));
      offerSubscription(box);
    };
    save.addEventListener("click", () => done(true));
    skip.addEventListener("click", () => done(false));
    return box;
  }
  function offerSubscription(box) {
    if (!inTelegram) {
      if (T.bot_url) { const a = el("a", "btn", T.bot); a.href = T.bot_url; a.rel = "noopener"; box.append(a); }
      else if (!box.childElementCount) box.remove();
      return;
    }
    const row = el("div", "row");
    const yes = el("button", "btn btn-primary", T.yes), no = el("button", "btn", T.no);
    yes.type = no.type = "button";
    row.append(el("span", "t-cap", T.sub_offer), yes, no);
    box.append(row);
    yes.addEventListener("click", async () => {
      const r = await post("/api/subscribe", { init_data: initData, lang: T.lang, on: "1" });
      box.replaceChildren(el("div", "t-cap", r.ok ? T.subscribed : T.error));
    });
    no.addEventListener("click", () => box.remove());
  }
})();
