/* ============================================================
 * router.js — v3 stage-centric
 *   loadStage(stage)     → inject pages/<file> into #stage-slot
 *   openTakeover(name)   → settings / history / pool over the center
 *   closeTakeover()
 * ============================================================ */
(() => {
  const STAGE_FILES = {
    scrape:  "stage-scrape.html",
    review:  "review.html",
    process: "stage-process.html",
    invite:  "stage-invite.html",
    fill:    "fill.html",
  };
  const TAKEOVER_FILES = {
    settings: "settings.html",
    history:  "history.html",
    pool:     "pool.html",
  };

  const stageSlot = () => document.getElementById("stage-slot");
  const takeover  = () => document.getElementById("takeover-slot");

  async function fetchPartial(file) {
    const res = await fetch(`pages/${file}`, { cache: "no-cache" });
    if (!res.ok) throw new Error(`pages/${file} → ${res.status}`);
    return res.text();
  }

  /* innerHTML alone does NOT run <script>; clone-replace each node. */
  function executeScripts(container) {
    container.querySelectorAll("script").forEach((old) => {
      const fresh = document.createElement("script");
      if (old.src) fresh.src = old.src;
      else fresh.textContent = old.textContent;
      old.parentNode.replaceChild(fresh, old);
    });
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let stageLoadSeq = 0;   // guards against out-of-order async swaps

  async function loadStage(stage, force = false) {
    const file = STAGE_FILES[stage] || STAGE_FILES.scrape;
    closeTakeover();

    // same panel already mounted and no fresh data → just sync highlight,
    // don't reload (keeps the UI calm instead of re-animating for nothing)
    if (!force &&
        stage === window.appState?.currentStage &&
        stageSlot().childElementCount > 0) {
      window.setCurrentStep?.(stage);
      return;
    }

    const seq = ++stageLoadSeq;
    try {
      // exit animation on outgoing content, then swap (cross-fade feel)
      if (stageSlot().childElementCount > 0) {
        stageSlot().classList.add("stage-leaving");
        await sleep(140);
      }
      const html = await fetchPartial(file);
      if (seq !== stageLoadSeq) return;   // a newer navigation superseded us
      stageSlot().classList.remove("stage-leaving");
      stageSlot().innerHTML = html;
      executeScripts(stageSlot());
      window.setCurrentStep?.(stage);
      window.bus?.emit("stage:changed", { stage });
    } catch (err) {
      stageSlot().classList.remove("stage-leaving");
      stageSlot().innerHTML = `
        <div class="empty-state">
          <i class="ph ph-warning"></i>
          <div>面板加载失败</div>
          <div class="t-caption">${err.message}</div>
        </div>`;
    }
  }

  async function openTakeover(name) {
    const file = TAKEOVER_FILES[name];
    if (!file) return;
    try {
      const html = await fetchPartial(file);
      const wrapper = document.createElement("div");
      wrapper.className = "takeover";
      wrapper.dataset.takeover = name;
      wrapper.innerHTML = html;
      takeover().innerHTML = "";
      takeover().appendChild(wrapper);
      // ensure a close button exists (settings ships its own; history/pool may not)
      if (!wrapper.querySelector(".takeover-close")) {
        const btn = document.createElement("button");
        btn.className = "btn-icon takeover-close";
        btn.dataset.tooltip = "关闭";
        btn.innerHTML = '<i class="ph ph-x"></i>';
        btn.addEventListener("click", closeTakeover);
        wrapper.appendChild(btn);
      }
      executeScripts(wrapper);
    } catch (err) {
      console.error(`takeover ${name} load failed:`, err);
    }
  }

  function closeTakeover() {
    const slot = takeover();
    const wrapper = slot.firstElementChild;
    if (!wrapper) return;
    // play exit animation, then remove
    wrapper.classList.add("takeover-leave");
    setTimeout(() => {
      // only clear if nothing new was opened meanwhile
      if (slot.firstElementChild === wrapper) slot.innerHTML = "";
    }, 180);
  }

  window.router = {
    loadStage,
    openTakeover,
    closeTakeover,
    // back-compat aliases (settings.html calls closeSettings)
    openSettings: () => openTakeover("settings"),
    closeSettings: closeTakeover,
    load: loadStage,
  };
})();
