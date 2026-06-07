/* bus.js — tiny pub/sub for Py→JS push (Live Log entries, pipeline state). */
(() => {
  const handlers = new Map();
  window.bus = {
    on(event, fn) {
      if (!handlers.has(event)) handlers.set(event, new Set());
      handlers.get(event).add(fn);
      return () => handlers.get(event)?.delete(fn);
    },
    off(event, fn) { handlers.get(event)?.delete(fn); },
    emit(event, payload) {
      handlers.get(event)?.forEach((fn) => {
        try { fn(payload); } catch (err) { console.error("bus handler", event, err); }
      });
    },
  };
})();
