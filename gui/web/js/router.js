/* ============================================================
 * router.js — page slot loader + settings takeover layer
 * Pages are HTML partials in pages/, fetched and injected.
 * Settings is special: rendered into #takeover-slot, covers center.
 * ============================================================ */
(() => {
  const PAGES = ["home", "review", "history", "pool", "tracking"];
  const slot = () => document.getElementById("page-slot");
  const takeover = () => document.getElementById("takeover-slot");

  async function loadPartial(name) {
    const res = await fetch(`pages/${name}.html`, { cache: "no-cache" });
    if (!res.ok) throw new Error(`pages/${name}.html → ${res.status}`);
    return res.text();
  }

  /* run inline <script> tags in injected HTML — innerHTML alone won't execute them. */
  function executeScripts(container) {
    container.querySelectorAll("script").forEach(old => {
      const fresh = document.createElement("script");
      if (old.src) fresh.src = old.src;
      else fresh.textContent = old.textContent;
      old.parentNode.replaceChild(fresh, old);
    });
  }

  async function load(name) {
    const page = PAGES.includes(name) ? name : "home";
    closeSettings();  // any page nav cancels settings takeover
    try {
      const html = await loadPartial(page);
      slot().innerHTML = html;
      executeScripts(slot());
      window.bus?.emit("route:changed", { page });
    } catch (err) {
      slot().innerHTML = `
        <div class="empty-state">
          <i class="ph ph-warning"></i>
          <div>页面加载失败</div>
          <div class="t-caption">${err.message}</div>
        </div>`;
    }
  }

  async function openSettings() {
    try {
      const html = await loadPartial("settings");
      const wrapper = document.createElement("div");
      wrapper.className = "takeover";
      wrapper.innerHTML = html;
      takeover().innerHTML = "";
      takeover().appendChild(wrapper);
      executeScripts(wrapper);
    } catch (err) {
      console.error("settings load failed:", err);
    }
  }

  function closeSettings() {
    takeover().innerHTML = "";
  }

  window.router = { load, openSettings, closeSettings };
})();
