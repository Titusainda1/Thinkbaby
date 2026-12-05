import { Controller } from "@mercuryworkshop/scramjet-controller";
import LibcurlClient from "@mercuryworkshop/libcurl-transport";

const form = document.getElementById("browser-form");
const address = document.getElementById("game-url");
const frameElement = document.getElementById("game-frame");
const status = document.getElementById("browser-status");
const backButton = document.getElementById("browser-back");
const forwardButton = document.getElementById("browser-forward");
const reloadButton = document.getElementById("browser-reload");
const homeButton = document.getElementById("browser-home");
const recentSelect = document.getElementById("browser-recent");

const HOME_URL = "https://duckduckgo.com/";
const RECENT_KEY = "thinkbaby_browser_recent";
const RECENT_LIMIT = 15;

let frame = null;
let controllerInstance = null;
let initializationError = null;
let loadTimer = null;

const navHistory = [];
let navIndex = -1;

function setStatus(message, isError = false) {
  status.textContent = message;
  status.classList.toggle("error", isError);
  if (isError) {
    console.error("[Thinkbaby Browser]", message);
  }
}

function normalizeUrl(value) {
  const trimmed = value.trim();
  if (!trimmed) {
    throw new Error("Please enter a URL.");
  }
  const hasScheme = /^[a-z][a-z\d+.-]*:\/\//i.test(trimmed);
  const looksLikeHost =
    /^(?:localhost|(?:[\w-]+\.)+[a-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})(?::\d+)?(?:[/?#]|$)/i.test(
      trimmed,
    );
  const candidate = hasScheme
    ? trimmed
    : looksLikeHost
      ? `https://${trimmed}`
      : `https://duckduckgo.com/?q=${encodeURIComponent(trimmed)}`;
  let url;
  try {
    url = new URL(candidate);
  } catch {
    throw new Error("Enter a valid URL.");
  }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) {
    throw new Error("Enter a public HTTP or HTTPS URL without credentials.");
  }
  return url.href;
}

function readRecent() {
  try {
    const parsed = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function writeRecent(entries) {
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(entries.slice(0, RECENT_LIMIT)));
  } catch {
    /* storage unavailable */
  }
}

function addRecent(url) {
  const entries = readRecent().filter((entry) => entry.url !== url);
  entries.unshift({ url, title: new URL(url).hostname, ts: Date.now() });
  writeRecent(entries);
  renderRecent();
}

function renderRecent() {
  if (!recentSelect) return;
  const entries = readRecent();
  recentSelect.innerHTML = "";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = entries.length
    ? "Recent pages…"
    : "No recent pages yet";
  recentSelect.append(placeholder);
  for (const entry of entries) {
    const option = document.createElement("option");
    option.value = entry.url;
    option.textContent = entry.title || entry.url;
    recentSelect.append(option);
  }
  recentSelect.disabled = entries.length === 0;
}

function updateNavButtons() {
  if (backButton) backButton.disabled = navIndex <= 0;
  if (forwardButton) forwardButton.disabled = navIndex >= navHistory.length - 1;
}

function recordNav(url, { replace = false } = {}) {
  if (!url) return;
  if (replace && navIndex >= 0) {
    navHistory[navIndex] = url;
  } else if (navHistory[navIndex] !== url) {
    navHistory.splice(navIndex + 1);
    navHistory.push(url);
    navIndex = navHistory.length - 1;
  }
  updateNavButtons();
}

function currentFrameUrl() {
  try {
    return frameElement.contentWindow?.location?.href || null;
  } catch {
    return null;
  }
}

function navigate(url) {
  if (!frame) {
    setStatus("The browser is still starting up. Please wait a moment and try again.", true);
    return;
  }
  try {
    frame.go(url);
    address.value = url;
    recordNav(url);
    setStatus(`Opening ${new URL(url).hostname}…`);
    clearTimeout(loadTimer);
    loadTimer = setTimeout(() => {
      setStatus("Still loading… the site may be slow or blocking embedding.", true);
    }, 12000);
  } catch (error) {
    setStatus(error.message || "Enter a valid URL.", true);
  }
}

async function getServiceWorker() {
  if (!("serviceWorker" in navigator)) {
    throw new Error("This browser does not support service workers.");
  }
  try {
    const registration = await navigator.serviceWorker.register(
      "/browser-games/sw.js",
      { scope: "/browser-games/" },
    );
    await navigator.serviceWorker.ready;
    const worker = navigator.serviceWorker.controller || registration.active;
    if (!worker) {
      await new Promise((resolve) => {
        const timeout = setTimeout(() => resolve(), 2000);
        navigator.serviceWorker.addEventListener("controllerchange", () => {
          clearTimeout(timeout);
          resolve();
        }, { once: true });
      });
      const updatedWorker = navigator.serviceWorker.controller || registration.active;
      if (!updatedWorker) {
        throw new Error("The browser service worker is not ready yet. Reload the page and retry.");
      }
      return updatedWorker;
    }
    return worker;
  } catch (error) {
    throw new Error(`Service worker registration failed: ${error.message}`);
  }
}

function handleFrameLoad() {
  clearTimeout(loadTimer);
  const loaded = currentFrameUrl();
  if (!loaded || loaded === "about:blank") {
    setStatus("Ready. Enter an approved website URL above.");
    return;
  }
  address.value = loaded;
  if (navHistory[navIndex] !== loaded) {
    recordNav(loaded);
  }
  addRecent(loaded);
  let host = loaded;
  try {
    host = new URL(loaded).hostname;
  } catch {
    /* keep raw */
  }
  setStatus(`Loaded ${host}`);
}

async function initialize() {
  try {
    if (!window.THINKBABY_WISP_URL) {
      throw new Error("Wisp endpoint is not configured. Please contact an administrator.");
    }
    const worker = await getServiceWorker();
    controllerInstance = new Controller({
      serviceworker: worker,
      transport: new LibcurlClient({ wisp: window.THINKBABY_WISP_URL }),
      config: {
        prefix: "/browser-games/~/sj/",
        scramjetPath: "/static/scramjet/scramjet.js",
        wasmPath: "/static/scramjet/scramjet.wasm",
        injectPath: "/static/scramjet/controller/controller.inject.js",
      },
    });
    await controllerInstance.wait();
    frame = controllerInstance.createFrame(frameElement);
    frameElement.addEventListener("load", handleFrameLoad);
    updateNavButtons();
    setStatus("Ready. Enter an approved website URL above.");
  } catch (error) {
    initializationError = error;
    setStatus(error.message || "The browser could not be started. Please reload and try again.", true);
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (initializationError) {
    setStatus(`Browser initialization failed: ${initializationError.message}. Reload the page to retry.`, true);
    return;
  }
  let url;
  try {
    url = normalizeUrl(address.value);
  } catch (error) {
    setStatus(error.message || "Enter a valid URL.", true);
    return;
  }
  navigate(url);
});

backButton?.addEventListener("click", () => {
  if (!frame) return;
  try {
    frame.back();
  } catch {
    /* ignore */
  }
  if (navIndex > 0) {
    navIndex -= 1;
    address.value = navHistory[navIndex] || "";
    updateNavButtons();
  }
});

forwardButton?.addEventListener("click", () => {
  if (!frame) return;
  try {
    frame.forward();
  } catch {
    /* ignore */
  }
  if (navIndex < navHistory.length - 1) {
    navIndex += 1;
    address.value = navHistory[navIndex] || "";
    updateNavButtons();
  }
});

reloadButton?.addEventListener("click", () => {
  if (!frame) return;
  try {
    frame.reload();
    setStatus("Reloading…");
  } catch {
    /* ignore */
  }
});

homeButton?.addEventListener("click", () => navigate(HOME_URL));

recentSelect?.addEventListener("change", () => {
  if (recentSelect.value) navigate(recentSelect.value);
});

document.addEventListener("visibilitychange", () => {
  if (!frame && document.visibilityState === "visible") {
    initialize();
  }
});

renderRecent();
initialize();