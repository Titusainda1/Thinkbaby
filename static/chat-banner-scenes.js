(() => {
  const sceneFiles = {
    "chat-banner-christmas-presents": "christmas-presents.svg",
    "chat-banner-christmas-tree": "christmas-tree.svg",
    "chat-banner-banner-bikini-bubbles": "bikini-bubbles.svg",
    "chat-banner-banner-jellyfish-fields": "jellyfish-fields.svg",
    "chat-banner-banner-pineapple-gold": "golden-pineapple.svg",
    "chat-banner-banner-mountain-town": "quiet-mountain-town.svg",
    "chat-banner-banner-bus-stop": "winter-bus-stop.svg",
    "chat-banner-banner-orange-parka": "orange-parka.svg",
    "chat-banner-banner-christmas-aurora": "north-pole-aurora.svg",
    "chat-banner-banner-festive-lights": "festive-lights.svg",
    "chat-banner-banner-candy-cane": "peppermint-shimmer.svg",
    "chat-banner-banner-snow-day-cutouts": "snow-day-cutouts.svg",
    "chat-banner-banner-winter-bus-stop-friends": "winter-bus-stop-friends.svg",
    "chat-banner-banner-woodland-critter-christmas": "woodland-critter-christmas.svg",
    "chat-banner-banner-holiday-toy-train": "holiday-toy-train.svg",
    "chat-banner-banner-pastel-sky-parade": "pastel-sky-parade.svg"
  };
  const sceneMarkup = new Map();
  const instances = new Map();
  const failedScenes = new Set();
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let gsapReady = Boolean(window.gsap);

  function motionDisabled() {
    return reducedMotion.matches || document.body.classList.contains("reduce-motion");
  }

  function scopedScene(markup, prefix) {
    const parsed = new DOMParser().parseFromString(markup, "image/svg+xml");
    const scene = parsed.documentElement;
    if (scene.localName !== "svg" || parsed.querySelector("parsererror")) {
      throw new Error("Banner scene is not valid SVG.");
    }

    const ids = new Map();
    scene.querySelectorAll("[id]").forEach((node) => {
      const oldId = node.id;
      const newId = `${prefix}-${oldId}`;
      ids.set(oldId, newId);
      node.id = newId;
    });
    scene.querySelectorAll("*").forEach((node) => {
      Array.from(node.attributes).forEach((attribute) => {
        let value = attribute.value.replace(/url\(#([^)]+)\)/g, (match, id) =>
          ids.has(id) ? `url(#${ids.get(id)})` : match
        );
        if ((attribute.name === "href" || attribute.name === "xlink:href") && value.startsWith("#")) {
          value = `#${ids.get(value.slice(1)) || value.slice(1)}`;
        }
        node.setAttribute(attribute.name, value);
      });
    });

    const imported = document.importNode(scene, true);
    imported.classList.add("chat-banner-scene");
    imported.setAttribute("preserveAspectRatio", "xMidYMid slice");
    imported.setAttribute("aria-hidden", "true");
    imported.setAttribute("focusable", "false");
    return imported;
  }

  function makeTimeline(scene) {
    const timeline = window.gsap.timeline({
      paused: true,
      repeat: -1,
      yoyo: true,
      defaults: { ease: "sine.inOut" }
    });

    scene.querySelectorAll("[data-animate]").forEach((node, index) => {
      const motion = node.dataset.animate;
      const options = {
        float: { y: -7, duration: 2.4 },
        drift: { x: 8, y: -7, duration: 3.8 },
        wave: { skewX: -4, scaleY: 1.04, opacity: 0.65, y: -3, duration: 3.5 },
        shimmer: { opacity: 0.55, x: 8, duration: 1.8 },
        pulse: { scale: 1.13, opacity: 0.72, duration: 1.6 },
        twinkle: { scale: 0.6, opacity: 0.35, duration: 1.1 },
        glow: { scale: 1.16, opacity: 0.62, duration: 2 },
        bob: { y: -12, x: 4, duration: 2.8 },
        rise: { y: -32, x: 5, duration: 3.2 },
        spin: { rotation: 8, duration: 2.5 },
        wiggle: { rotation: 2.5, x: 1, duration: 1.8 },
        glide: { x: 18, duration: 1.6 },
        smoke: { y: -9, opacity: 0.25, duration: 2.5 },
        snow: { x: -7, y: 6, duration: 2.2 }
      }[motion];
      if (options) timeline.to(node, options, index ? (index % 6) * 0.18 : 0);
    });
    return timeline;
  }

  function updatePlayback() {
    const disabled = motionDisabled();
    instances.forEach(({ element, timeline, visible }) => {
      if (disabled || !visible) timeline.pause();
      else timeline.play();
    });
  }

  const visibilityObserver = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      const instance = instances.get(entry.target);
      if (instance) instance.visible = entry.isIntersecting;
    });
    updatePlayback();
  });

  async function addScene(element, className, fileName) {
    if (element.classList.contains("profile-banner")) return;
    if (instances.has(element) || failedScenes.has(element)) return;
    const markupPromise = sceneMarkup.get(fileName) || fetch(`/static/banners/${fileName}`, { cache: "no-store" })
      .then((response) => {
        if (!response.ok) throw new Error(`Could not load ${fileName}: HTTP ${response.status}`);
        return response.text();
      });
    sceneMarkup.set(fileName, markupPromise);
    let markup;
    try {
      markup = await markupPromise;
    } catch (error) {
      failedScenes.add(element);
      console.warn(`Animated banner scene could not load ${fileName}: ${error.message}. Banner will show static content.`);
      return;
    }
    if (!element.isConnected || instances.has(element) || failedScenes.has(element)) return;

    let scene;
    try {
      scene = scopedScene(markup, `scene-${className}-${instances.size}`);
    } catch (error) {
      failedScenes.add(element);
      console.warn(`Animated banner scene could not parse ${fileName}: ${error.message}. Banner will show static content.`);
      return;
    }
    element.replaceChildren(scene);
    element.classList.add("chat-banner-scene-loaded");
    const timeline = gsapReady ? makeTimeline(scene) : null;
    if (timeline) {
      instances.set(element, { timeline, visible: false });
      visibilityObserver.observe(element);
      updatePlayback();
    }
  }

  function scan(root) {
    Object.entries(sceneFiles).forEach(([className, fileName]) => {
      const elements = [];
      if (root instanceof Element && root.classList.contains(className)) elements.push(root);
      if (root.querySelectorAll) elements.push(...root.querySelectorAll(`.${className}`));
      elements.forEach((element) => {
        addScene(element, className, fileName).catch((error) => {
          console.warn(`Animated banner scene could not be initialized (${fileName}): ${error.message}`);
        });
      });
    });
  }

  function cleanupRemovedScenes() {
    instances.forEach((instance, element) => {
      if (!element.isConnected) {
        visibilityObserver.unobserve(element);
        instance.timeline.kill();
        instances.delete(element);
      }
    });
  }

  gsapReady = Boolean(window.gsap);
  if (!gsapReady) {
    console.warn("GSAP is unavailable; animated banner scenes will remain static.");
  }
  scan(document);
  new MutationObserver((mutations) => {
    mutations.forEach((mutation) => {
      mutation.addedNodes.forEach((node) => {
        if (node instanceof Element) scan(node);
      });
    });
    cleanupRemovedScenes();
  }).observe(document.body, { childList: true, subtree: true });

  reducedMotion.addEventListener("change", updatePlayback);
  new MutationObserver(updatePlayback).observe(document.body, {
    attributes: true,
    attributeFilter: ["class"]
  });
})();
