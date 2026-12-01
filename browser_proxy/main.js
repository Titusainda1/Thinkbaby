import { Controller } from "@mercuryworkshop/scramjet-controller";
import LibcurlClient from "@mercuryworkshop/libcurl-transport";

const form = document.getElementById("browser-form");
const address = document.getElementById("game-url");
const frameElement = document.getElementById("game-frame");
const status = document.getElementById("browser-status");
const backButton = document.getElementById("browser-back");
const forwardButton = document.getElementById("browser-forward");
const reloadButton = document.getElementById("browser-reload");
let frame = null;

function setStatus(message, isError = false) {
  status.textContent = message;
  status.classList.toggle("error", isError);
}

function normalizeUrl(value) {
  const trimmed = value.trim();
  const candidate = /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`;
  const url = new URL(candidate);
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) {
    throw new Error("Enter a public HTTP or HTTPS game-site URL without credentials.");
  }
  return url.href;
}

async function getServiceWorker() {
  if (!("serviceWorker" in navigator)) {
    throw new Error("This browser does not support service workers.");
  }
  const registration = await navigator.serviceWorker.register(
    "/browser-games/sw.js",
    { scope: "/browser-games/" },
  );
  await navigator.serviceWorker.ready;
  const worker = navigator.serviceWorker.controller || registration.active;
  if (!worker) throw new Error("The browser game worker is not ready yet. Reload and retry.");
  return worker;
}

async function initialize() {
  try {
    const controller = new Controller({
      serviceworker: await getServiceWorker(),
      transport: new LibcurlClient({ wisp: window.THINKBABY_WISP_URL }),
      config: {
        prefix: "/browser-games/~/sj/",
        scramjetPath: "/static/scramjet/scramjet.js",
        wasmPath: "/static/scramjet/scramjet.wasm",
        injectPath: "/static/scramjet/controller/controller.inject.js",
      },
    });
    await controller.wait();
    frame = controller.createFrame(frameElement);
    backButton.disabled = false;
    forwardButton.disabled = false;
    reloadButton.disabled = false;
    setStatus("Ready. Enter a game-site URL above.");
  } catch (error) {
    setStatus(error.message || "The browser games service could not be started.", true);
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!frame) {
    setStatus("The browser games service is not ready yet.", true);
    return;
  }
  try {
    const url = normalizeUrl(address.value);
    frame.go(url);
    setStatus(`Opening ${new URL(url).hostname}…`);
  } catch (error) {
    setStatus(error.message || "Enter a valid game-site URL.", true);
  }
});

backButton.addEventListener("click", () => frame?.back());
forwardButton.addEventListener("click", () => frame?.forward());
reloadButton.addEventListener("click", () => frame?.reload());

initialize();
