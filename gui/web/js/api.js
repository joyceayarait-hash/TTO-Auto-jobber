/* api.js — wraps window.pywebview.api with safe stubs for browser-only preview.
 * In real GUI: PyWebView injects window.pywebview.api with @expose() methods.
 * In Chrome-direct mockup mode: stubs return mock data so UI works standalone. */
(() => {
  const MOCK = !window.pywebview;

  const stub = {
    async runWorkflow() { window.bus?.emit("workflow:started"); return { ok: true }; },
    async confirmLogin() { window.bus?.emit("workflow:login-confirmed"); return { ok: true }; },
    async submitReview(decisions) {
      window.bus?.emit("workflow:review-submitted", decisions);
      return { ok: true };
    },
    async cancelWorkflow() { window.bus?.emit("workflow:cancelled"); return { ok: true }; },
    async openFile(path) { console.log("[mock] open file", path); return { ok: true }; },
    async openInExplorer(path) { console.log("[mock] reveal", path); return { ok: true }; },
    async fillTracking(path) {
      return { updated: 2, added: 3, skipped_no_id: 0, backup_path: "data/tracking-backups/x.bak.xlsx" };
    },
    async saveSettings(patch) { console.log("[mock] save settings", patch); return { ok: true }; },
    async checkUpdates() { return { current: "v0.4.0", latest: "v0.4.0", up_to_date: true }; },
  };

  window.api = MOCK ? stub : window.pywebview.api;
  window.IS_MOCK = MOCK;
})();
