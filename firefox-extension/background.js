// Vraagt elke 2 seconden aan de studyblock-service of je geblokkeerd bent,
// en blokkeert dan meteen: nieuwe pagina's én tabbladen die al openstaan.
const API = "http://127.0.0.1:8765/state";
const BLOCKED = browser.runtime.getURL("blocked.html");
let state = { locked: false, sites: [] };

function isBlockedUrl(url) {
  try {
    const host = new URL(url).hostname;
    return state.sites.some((s) => host === s || host.endsWith("." + s));
  } catch (e) {
    return false;
  }
}

browser.webRequest.onBeforeRequest.addListener(
  (d) => {
    if (!state.locked || !isBlockedUrl(d.url)) return {};
    if (d.type === "main_frame") {
      return { redirectUrl: BLOCKED + "?u=" + encodeURIComponent(d.url) };
    }
    return { cancel: true }; // ingesloten video's, API-calls, ...
  },
  { urls: ["<all_urls>"] },
  ["blocking"]
);

async function blockOpenTabs() {
  for (const t of await browser.tabs.query({})) {
    if (t.url && isBlockedUrl(t.url)) {
      browser.tabs.update(t.id, { url: BLOCKED + "?u=" + encodeURIComponent(t.url) });
    }
  }
}

async function restoreTabs() {
  for (const t of await browser.tabs.query({})) {
    if (t.url && t.url.startsWith(BLOCKED)) {
      const u = new URL(t.url).searchParams.get("u");
      if (u && /^https?:/.test(u)) browser.tabs.update(t.id, { url: u });
    }
  }
}

async function poll() {
  try {
    const r = await fetch(API, { cache: "no-store" });
    const s = await r.json();
    const was = state.locked;
    state = { locked: !!s.locked, sites: Array.isArray(s.sites) ? s.sites : [] };
    await browser.storage.local.set({ state });
    if (state.locked && !was) await blockOpenTabs();
    if (!state.locked && was) await restoreTabs();
  } catch (e) {
    // service tijdelijk onbereikbaar: laatst bekende toestand blijft gelden
  }
}

(async () => {
  const saved = await browser.storage.local.get("state");
  if (saved.state) state = saved.state;
  if (state.locked) await blockOpenTabs();
  await poll();
  setInterval(poll, 2000);
})();
