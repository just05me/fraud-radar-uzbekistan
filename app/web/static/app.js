/* Fraud Radar panel: HTMX CSRF, scroll edge, toasts, row links, charts, graph. No build step. */
(() => {
  "use strict";
  const csrf = document.querySelector('meta[name="csrf"]')?.content || "";
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

  document.addEventListener("htmx:configRequest", (e) => { if (csrf) e.detail.headers["X-CSRF-Token"] = csrf; });

  // floating chrome: show the scroll-edge fade only while content runs under it
  const onScroll = () => document.body.classList.toggle("scrolled", window.scrollY > 4);
  addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  // ---------------- theme: auto (system or Telegram) / light / dark, remembered on this device
  const root = document.documentElement;
  const store = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
                  set: (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* private mode */ } } };
  try { // inside Telegram, «auto» follows the Telegram theme instead of the system one
    const tp = JSON.parse(new URLSearchParams(location.hash.slice(1)).get("tgWebAppThemeParams") || "null");
    const hex = (tp?.bg_color || "").replace("#", "");
    if (hex.length === 6) {
      const [r, g, b] = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
      sessionStorage.setItem("fr_tg_theme", 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.5 ? "dark" : "light");
    }
  } catch { /* not in Telegram */ }
  const applyTheme = () => {
    const t = store.get("fr_theme") || sessionStorage.getItem("fr_tg_theme");
    if (t === "light" || t === "dark") root.dataset.theme = t; else delete root.dataset.theme;
    const cur = store.get("fr_theme") || "auto";
    document.querySelectorAll("[data-theme-set]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.themeSet === cur)));
  };
  applyTheme();
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-theme-set]");
    if (!b) return;
    store.set("fr_theme", b.dataset.themeSet === "auto" ? null : b.dataset.themeSet);
    applyTheme();
  });

  // ---------------- sidebar: hide / show on desktop and tablet, remembered
  document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-sidebar]")) return;
    const off = root.classList.toggle("sb-off");
    store.set("fr_sb", off ? "0" : null);
  });

  // toast: enters from the bottom and leaves the same way
  const toastEl = document.getElementById("toast");
  let toastTimer;
  const toast = (msg) => {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2600);
  };
  window.frToast = toast;

  const params = new URLSearchParams(location.search);
  const n = params.get("n");
  const OK = {
    verdict: "Вердикт сохранён", merge: "Кампании объединены", split: "Сигнал отделён от кампании",
    draft: "Черновик предупреждения в очереди", sent: `Предупреждение отправлено: ${n || 0} получателей`,
    rejected: "Предупреждение отклонено", recalled: `Отозвано, исправление ушло ${n || 0} получателям`,
  };
  const ERR = { merge: "Не удалось объединить: проверьте номер кампании", split: "Не удалось отделить сигнал" };
  const ok = params.get("ok"), err = params.get("err");
  if (ok || err) {
    setTimeout(() => toast(ok ? OK[ok] || "Готово" : ERR[err] || "Ошибка"), 120);
    ["ok", "err", "n"].forEach((k) => params.delete(k));
    history.replaceState(null, "", location.pathname + (params.toString() ? "?" + params : ""));
  }

  // whole table row opens the campaign; links and buttons inside keep their own behaviour
  document.addEventListener("click", (e) => {
    const copy = e.target.closest("[data-copy]");
    if (copy) {
      navigator.clipboard?.writeText(copy.dataset.copy).then(() => toast("Скопировано"));
      return;
    }
    const tr = e.target.closest("tr[data-href]");
    if (!tr || e.target.closest("a, button, input, select, textarea, form")) return;
    if (e.metaKey || e.ctrlKey) window.open(tr.dataset.href, "_blank");
    else location.href = tr.dataset.href;
  });

  // keep filter state in the address bar so a refresh or a shared link shows the same list
  document.addEventListener("htmx:afterRequest", (e) => {
    const form = e.detail.elt?.closest?.("form[data-sync-url]");
    if (!form) return;
    const p = new URLSearchParams(new FormData(form));
    for (const [k, v] of [...p]) if (!v || (k === "sort" && v === "last") || (k === "status" && v === "live")) p.delete(k);
    history.replaceState(null, "", form.dataset.syncUrl + (p.toString() ? "?" + p : ""));
  });

  // ---------------- charts
  const alpha = (hex, a) => {
    const h = hex.replace("#", "");
    if (h.length !== 6) return hex;
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
    return `rgba(${r},${g},${b},${a})`;
  };
  const chartBase = () => ({
    responsive: true, maintainAspectRatio: false, animation: reduce ? false : { duration: 450, easing: "easeOutQuart" },
    plugins: { legend: { labels: { color: css("--text-2"), boxWidth: 10, boxHeight: 10, usePointStyle: true, font: { size: 12 } } },
               tooltip: { backgroundColor: css("--surface"), titleColor: css("--text"), bodyColor: css("--text"), borderColor: css("--sep"), borderWidth: 1, padding: 10, cornerRadius: 8 } },
    scales: {
      x: { grid: { display: false }, ticks: { color: css("--text-2"), font: { size: 11 }, maxRotation: 0, autoSkipPadding: 12 }, border: { color: css("--sep") } },
      y: { beginAtZero: true, grid: { color: css("--sep") }, ticks: { color: css("--text-2"), font: { size: 11 }, precision: 0 }, border: { display: false } },
    },
  });
  const readJSON = (id) => { try { return JSON.parse(document.getElementById(id)?.textContent || "null"); } catch { return null; } };

  const daily = document.getElementById("daily");
  if (daily && window.Chart) {
    const d = readJSON("daily-data") || { labels: [], all: [], c: [] };
    const labels = d.labels.map((s) => s.slice(8, 10) + "." + s.slice(5, 7));
    const rest = d.all.map((v, i) => Math.max(0, v - (d.c[i] || 0)));
    const base = chartBase();
    const simple = daily.dataset.simple === "1";
    base.scales.x.stacked = true; base.scales.y.stacked = true;
    base.plugins.legend.display = !simple;
    new Chart(daily, {
      type: "bar",
      data: { labels, datasets: simple
        ? [{ label: "", data: d.all, backgroundColor: css("--accent"), borderRadius: 4, maxBarThickness: 28 }]
        : [{ label: d.label_c || "Уровень C", data: d.c, backgroundColor: css("--C"), borderRadius: 4, maxBarThickness: 28 },
           { label: d.label_rest || "Остальные", data: rest, backgroundColor: alpha(css("--accent") || "#0A84FF", 0.35), borderRadius: 4, maxBarThickness: 28 }] },
      options: base,
    });
  }

  const siat = document.getElementById("siat");
  if (siat && window.Chart) {
    const d = readJSON("siat-data") || { labels: [], values: [] };
    const base = chartBase();
    base.plugins.legend.display = false;
    new Chart(siat, {
      type: "bar",
      data: { labels: d.labels, datasets: [{ label: d.label || "Зарегистрировано мошенничеств", data: d.values, backgroundColor: css("--accent"), borderRadius: 6, maxBarThickness: 56 }] },
      options: base,
    });
  }

  // ---------------- graph of signals and shared indicators
  const graphEl = document.getElementById("graph");
  const graphBox = graphEl?.closest("details");
  const drawGraph = () => {
    if (!graphEl || !window.cytoscape || graphEl.dataset.drawn) return;
    graphEl.dataset.drawn = "1";
    fetch(graphEl.dataset.src, { credentials: "same-origin" }).then((r) => r.json()).then(({ elements }) => {
      if (!elements.length) { graphEl.innerHTML = '<div class="empty">Нет данных для графа</div>'; return; }
      const lv = { A: css("--A"), B: css("--B"), C: css("--C"), N: css("--N") };
      const kind = { domain: "#5E5CE6", url: "#5E5CE6", phone: "#FF9F0A", card: "#FF375F", handle: "#0A84FF", apk_hash: "#BF5AF2" };
      const cy = cytoscape({
        container: graphEl, elements, wheelSensitivity: 0.2, minZoom: 0.3, maxZoom: 3,
        style: [
          { selector: "node[kind = 'signal']", style: { width: 12, height: 12, "background-color": (n) => lv[n.data("level")] || lv.N, "border-width": 0, label: "" } },
          { selector: "node[kind != 'signal']", style: {
            shape: "round-rectangle", width: "label", height: 22, padding: "6px", "background-color": (n) => kind[n.data("kind")] || "#8E8E93",
            label: "data(label)", color: "#fff", "font-size": 10, "font-weight": 600, "text-valign": "center", "text-halign": "center",
            "font-family": "-apple-system, BlinkMacSystemFont, Inter, system-ui, sans-serif" } },
          { selector: "edge", style: { width: 1, "line-color": css("--sep"), "curve-style": "haystack", opacity: 0.9 } },
          { selector: "node:selected", style: { "border-width": 2, "border-color": css("--text") } },
        ],
        layout: { name: "cose", animate: !reduce, animationDuration: 600, nodeRepulsion: 9000, idealEdgeLength: 60, padding: 16 },
      });
      cy.on("tap", "node[kind = 'signal']", (e) => toast(`Сигнал ${e.target.data("label")} · уровень ${e.target.data("level")}`));
      cy.on("tap", "node[kind != 'signal']", (e) => toast(e.target.data("label")));
    }).catch(() => { graphEl.innerHTML = '<div class="empty">Граф не загрузился</div>'; });
  };
  // the graph is secondary: it loads only when its section is opened
  if (graphBox) graphBox.addEventListener("toggle", () => { if (graphBox.open) drawGraph(); });
  else if (graphEl) addEventListener("load", drawGraph);
})();
