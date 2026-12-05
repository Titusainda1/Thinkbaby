/* ============================================================
   Thinkbaby — Unified Animated Banner System
   ============================================================
   15 richly detailed animated banners across 3 categories.
   Uses GSAP, tsParticles, HTML5 Canvas 2D, and SVG turbulence filters.
   Banners are initialized only when visible (IntersectionObserver)
   and paused when off-screen to keep CPU usage minimal.

   Every banner renders inside a .presence-banner or .shop-banner-art
   container at position: absolute; inset: 0; z-index: 0 so it never
   overlaps avatar, username, role badge, or online status dot.
   ============================================================ */

(() => {
  "use strict";

  const HAS_GSAP = typeof window.gsap !== "undefined";
  const HAS_TS_PARTICLES = typeof window.tsParticles !== "undefined";

  const motionDisabled =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion)").matches;
  const reduceMotionClass = document.body.classList.contains("reduce-motion");

  function isReducedMotion() {
    return motionDisabled || reduceMotionClass;
  }

  const rand = (min, max) => min + Math.random() * (max - min);
  const randInt = (min, max) => Math.floor(rand(min, max + 1));

  const SVG_FILTER_ID = "thinkbaby-turbulence";
  let filterInstalled = false;

  function installTurbulenceFilter() {
    if (filterInstalled) return;
    filterInstalled = true;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    svg.style.width = "0";
    svg.style.height = "0";
    svg.style.position = "absolute";

    const filter = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "filter"
    );
    filter.setAttribute("id", SVG_FILTER_ID);
    filter.setAttribute("x", "-20%");
    filter.setAttribute("y", "-20%");
    filter.setAttribute("width", "140%");
    filter.setAttribute("height", "140%");
    filter.setAttribute("color-interpolation-filters", "sRGB");

    const turbulence = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "feTurbulence"
    );
    turbulence.setAttribute("type", "fractalNoise");
    turbulence.setAttribute("baseFrequency", "0.015 0.015");
    turbulence.setAttribute("numOctaves", "4");
    turbulence.setAttribute("result", "noise");

    const animateFreq = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "animate"
    );
    animateFreq.setAttribute("attributeName", "baseFrequency");
    animateFreq.setAttribute("dur", "20s");
    animateFreq.setAttribute("values", "0.01 0.01;0.02 0.02;0.01 0.01");
    animateFreq.setAttribute("repeatCount", "indefinite");

    const displacement = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "feDisplacementMap"
    );
    displacement.setAttribute("in", "SourceGraphic");
    displacement.setAttribute("in2", "noise");
    displacement.setAttribute("scale", "12");
    displacement.setAttribute("xChannelSelector", "R");
    displacement.setAttribute("yChannelSelector", "G");

    turbulence.appendChild(animateFreq);
    filter.appendChild(turbulence);
    filter.appendChild(displacement);
    svg.appendChild(filter);
    document.body.appendChild(svg);
  }

  function applyTurbulence(element) {
    installTurbulenceFilter();
    element.style.filter = `url(#${SVG_FILTER_ID})`;
  }

  const bannerRegistry = new Map();

bannerRegistry.set("sb-krusty-krab-warmth", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const dust = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      dust.length = 0;
      for (let i = 0; i < 24; i++) {
        dust.push({ x: rand(0, width), y: rand(0, height), speed: rand(0.3, 1), opacity: rand(0.05, 0.15), phase: rand(0, Math.PI * 2), size: rand(1, 3) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      const flicker = 0.7 + 0.3 * Math.sin(t * 8);
      ctx.save(); ctx.globalCompositeOperation = "screen";
      const grad = ctx.createRadialGradient(width * 0.7, height * 0.3, 0, width * 0.7, height * 0.3, width * 0.5);
      grad.addColorStop(0, `rgba(255, 183, 77, ${0.25 * flicker})`); grad.addColorStop(1, "rgba(255, 183, 77, 0)");
      ctx.fillStyle = grad; ctx.fillRect(0, 0, width, height); ctx.restore();
      ctx.save(); ctx.globalCompositeOperation = "screen";
      dust.forEach((d) => {
        const dy = (t * d.speed * 10 + d.y) % height;
        const opacity = d.opacity * (0.5 + 0.5 * Math.sin(t * 3 + d.phase));
        ctx.fillStyle = `#ffeaa7${Math.round(opacity * 255).toString(16).padStart(2, "0")}`;
        ctx.beginPath(); ctx.arc(d.x, dy, d.size, 0, Math.PI * 2); ctx.fill();
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});

bannerRegistry.set("sb-rock-bottom-abyss", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const plankton = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      plankton.length = 0;
      for (let i = 0; i < 20; i++) {
        plankton.push({ x: rand(0, width), y: rand(0, height), speed: rand(0.2, 0.8), opacity: rand(0.1, 0.3), phase: rand(0, Math.PI * 2), color: rand(0, 1) > 0.5 ? "#38bdf8" : "#818cf8", size: rand(1, 3) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save();
      const fogGrad = ctx.createLinearGradient(0, 0, 0, height);
      fogGrad.addColorStop(0, "rgba(2, 4, 10, 0)"); fogGrad.addColorStop(0.7, "rgba(2, 4, 10, 0.35)"); fogGrad.addColorStop(1, "rgba(2, 4, 10, 0.7)");
      ctx.fillStyle = fogGrad; ctx.fillRect(0, 0, width, height); ctx.restore();
      ctx.save(); ctx.globalCompositeOperation = "screen";
      plankton.forEach((p) => {
        const dx = Math.sin(t * p.speed + p.phase) * 15;
        const dy = Math.cos(t * p.speed * 0.7 + p.phase) * 8;
        const xx = p.x + dx; const yy = (p.y + dy) % height;
        const opacity = p.opacity * (0.6 + 0.4 * Math.sin(t * 2 + p.phase));
        ctx.fillStyle = `${p.color}${Math.round(opacity * 255).toString(16).padStart(2, "0")}`;
        ctx.beginPath(); ctx.arc(xx, yy, p.size, 0, Math.PI * 2); ctx.fill();
        ctx.shadowColor = p.color; ctx.shadowBlur = 10;
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});



bannerRegistry.set("sp-quiet-mountain-town", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const snow = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      snow.length = 0;
      for (let i = 0; i < 15; i++) {
        snow.push({ x: rand(0, width), y: rand(0, height), speed: rand(0.5, 1.5), size: rand(1, 2.5), phase: rand(0, Math.PI * 2) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save(); ctx.fillStyle = "rgba(255, 255, 255, 0.5)";
      snow.forEach((s) => {
        const dy = (t * s.speed * 15 + s.y) % height;
        const sway = Math.sin(t + s.phase) * 10;
        ctx.beginPath(); ctx.arc(s.x + sway, dy, s.size, 0, Math.PI * 2); ctx.fill();
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});

bannerRegistry.set("sp-bus-stop-blizzard", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const snow = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      snow.length = 0;
      for (let i = 0; i < 40; i++) {
        snow.push({ x: rand(0, width), y: rand(0, height), speed: rand(20, 60), wind: rand(-15, 5), size: rand(1, 3), phase: rand(0, Math.PI * 2) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save(); ctx.globalCompositeOperation = "screen";
      const lightGrad = ctx.createRadialGradient(width * 0.8, height * 0.25, 0, width * 0.8, height * 0.25, width * 0.4);
      lightGrad.addColorStop(0, "rgba(255, 220, 160, 0.3)"); lightGrad.addColorStop(1, "rgba(255, 220, 160, 0)");
      ctx.fillStyle = lightGrad; ctx.fillRect(0, 0, width, height); ctx.restore();
      ctx.save(); ctx.fillStyle = "#ffffff";
      snow.forEach((s) => {
        s.x += s.wind * 0.05; s.y += s.speed * 0.05;
        if (s.y > height + 10) { s.y = -10; s.x = rand(0, width); }
        if (s.x > width + 10) s.x = -10; if (s.x < -10) s.x = width + 10;
        const sway = Math.sin(t * 3 + s.phase) * 4;
        ctx.beginPath(); ctx.arc(s.x + sway, s.y, s.size, 0, Math.PI * 2); ctx.fill();
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});


bannerRegistry.set("sp-starks-pond-night", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const stars = [];
    const fireflies = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      stars.length = 0;
      for (let i = 0; i < 30; i++) {
        stars.push({ x: rand(0, width), y: rand(0, height * 0.7), size: rand(0.5, 1.5), twinkleSpeed: rand(1, 4), phase: rand(0, Math.PI * 2) });
      }
      fireflies.length = 0;
      for (let i = 0; i < 8; i++) {
        fireflies.push({ x: rand(0, width), y: rand(height * 0.6, height * 0.95), vx: rand(-0.5, 0.5), vy: rand(-0.3, 0.3), phase: rand(0, Math.PI * 2) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save(); ctx.fillStyle = "#ffffff";
      stars.forEach((s) => {
        const alpha = 0.3 + 0.7 * Math.sin(t * s.twinkleSpeed + s.phase);
        ctx.globalAlpha = alpha; ctx.beginPath(); ctx.arc(s.x, s.y, s.size, 0, Math.PI * 2); ctx.fill();
      }); ctx.restore();
      ctx.save(); ctx.globalCompositeOperation = "screen";
      const moonGrad = ctx.createRadialGradient(width * 0.75, height * 0.25, 0, width * 0.75, height * 0.25, width * 0.15);
      moonGrad.addColorStop(0, "rgba(255, 255, 240, 0.6)"); moonGrad.addColorStop(1, "rgba(255, 255, 240, 0)");
      ctx.fillStyle = moonGrad; ctx.beginPath(); ctx.arc(width * 0.75, height * 0.25, width * 0.15, 0, Math.PI * 2); ctx.fill(); ctx.restore();
      ctx.save(); ctx.globalCompositeOperation = "screen"; ctx.fillStyle = "#bef264";
      fireflies.forEach((f) => {
        f.x += f.vx; f.y += f.vy;
        if (f.x < 0 || f.x > width) f.vx *= -1; if (f.y < height * 0.5 || f.y > height) f.vy *= -1;
        const alpha = 0.4 + 0.6 * Math.sin(t * 4 + f.phase);
        ctx.globalAlpha = alpha; ctx.beginPath(); ctx.arc(f.x, f.y, 2, 0, Math.PI * 2); ctx.fill();
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});

bannerRegistry.set("sp-town-autumn-dusk", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const leaves = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      leaves.length = 0;
      for (let i = 0; i < 16; i++) {
        leaves.push({ x: rand(0, width), y: rand(-height, 0), speed: rand(1, 3), rotation: rand(0, 360), rotSpeed: rand(-2, 2), sway: rand(0, Math.PI * 2), color: rand(0, 1) > 0.5 ? "#f97316" : "#ef4444", size: rand(3, 7) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);

bannerRegistry.set("sp-cozy-cabin-hearth", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const embers = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      embers.length = 0;
      for (let i = 0; i < 30; i++) {
        embers.push({ x: rand(width * 0.3, width * 0.7), y: rand(height * 0.6, height * 0.95), speed: rand(0.5, 2), size: rand(1, 4), opacity: rand(0.3, 0.9), phase: rand(0, Math.PI * 2) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      const flicker = 0.6 + 0.4 * Math.sin(t * 12);
      ctx.save(); ctx.globalCompositeOperation = "screen";
      const fireGrad = ctx.createRadialGradient(width * 0.5, height * 0.8, 0, width * 0.5, height * 0.8, width * 0.6);
      fireGrad.addColorStop(0, `rgba(255, 140, 0, ${0.2 * flicker})`); fireGrad.addColorStop(1, "rgba(255, 140, 0, 0)");
      ctx.fillStyle = fireGrad; ctx.fillRect(0, 0, width, height); ctx.restore();
      ctx.save(); ctx.globalCompositeOperation = "screen";
      embers.forEach((e) => {
        const dy = (t * e.speed * 30 + e.y) % (height + 60) - 30;
        const flickerAlpha = e.opacity * (0.7 + 0.3 * Math.sin(t * 8 + e.phase));
        ctx.fillStyle = `#ff6b00${Math.round(flickerAlpha * 255).toString(16).padStart(2, "0")}`;
        ctx.beginPath(); ctx.arc(e.x, dy, e.size, 0, Math.PI * 2); ctx.fill();
        ctx.shadowColor = "#ff6b00"; ctx.shadowBlur = 12;
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});

      ctx.save();
      leaves.forEach((l) => {
        const dy = (t * l.speed * 20 + l.y) % (height + 60) - 30;
        const swirl = Math.sin(t * 2 + l.sway) * 20;
        const xx = l.x + swirl;
        if (dy < -20 || dy > height + 20) return;
        ctx.save(); ctx.translate(xx, dy);
        ctx.rotate((t * l.rotSpeed + l.rotation) * (Math.PI / 180));
        ctx.fillStyle = l.color; ctx.globalAlpha = 0.8;
        ctx.beginPath(); ctx.ellipse(0, 0, l.size * 0.6, l.size, 0, 0, Math.PI * 2); ctx.fill(); ctx.restore();
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});


bannerRegistry.set("weather-thunderstorm-lightning", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const rain = [];
    let nextLightning = 0;
    let lightningStart = -Infinity;
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      rain.length = 0;
      for (let i = 0; i < 30; i++) {
        rain.push({ x: rand(0, width), y: rand(0, height), speed: rand(12, 24), length: rand(8, 16), opacity: rand(0.15, 0.35) });
      }
      nextLightning = performance.now() + rand(2000, 5000);
    }
    function draw(time, now) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save(); ctx.strokeStyle = "rgba(167, 160, 255, 0.3)"; ctx.lineWidth = 1.5; ctx.globalCompositeOperation = "screen";
      rain.forEach((r) => {
        r.y += r.speed * 0.05;
        if (r.y > height + r.length) { r.y = -r.length; r.x = rand(0, width); }
        const wx = Math.sin(t * 2 + r.x * 0.01) * 4;
        ctx.beginPath(); ctx.moveTo(r.x + wx, r.y); ctx.lineTo(r.x + wx - 2, r.y - r.length); ctx.stroke();
      }); ctx.restore();
      if (now >= nextLightning) { lightningStart = now; nextLightning = now + rand(4000, 8000); }
      const age = now - lightningStart;
      if (age > 0 && age < 600) {
        const glow = Math.max(0, 1 - age / 600);
        ctx.save(); ctx.globalCompositeOperation = "screen";
        ctx.fillStyle = `rgba(255, 255, 255, ${glow * 0.15})`; ctx.fillRect(0, 0, width, height); ctx.restore();
      }
      raf = requestAnimationFrame((tm) => draw(tm, performance.now()));
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame((tm) => draw(tm, performance.now()));
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});


bannerRegistry.set("weather-golden-hour-sunshower", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const rain = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      rain.length = 0;
      for (let i = 0; i < 24; i++) {
        rain.push({ x: rand(0, width), y: rand(0, height), speed: rand(6, 12), length: rand(6, 12), opacity: rand(0.1, 0.25) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save(); ctx.globalCompositeOperation = "screen";
      const rayGrad = ctx.createLinearGradient(width * 0.8, 0, width * 0.2, height);
      rayGrad.addColorStop(0, `rgba(255, 242, 190, ${0.15 + 0.1 * Math.sin(t)})`); rayGrad.addColorStop(0.5, "rgba(255, 242, 190, 0)"); rayGrad.addColorStop(1, `rgba(255, 242, 190, ${0.15 + 0.1 * Math.sin(t + 2)})`);
      ctx.fillStyle = rayGrad; ctx.fillRect(0, 0, width, height); ctx.restore();
      ctx.save(); ctx.strokeStyle = "rgba(255, 215, 0, 0.4)"; ctx.lineWidth = 1.2; ctx.globalCompositeOperation = "screen";
      rain.forEach((r) => {
        r.y += r.speed * 0.05;
        if (r.y > height + r.length) { r.y = -r.length; r.x = rand(0, width); }
        const wx = Math.sin(t * 1.5 + r.x * 0.01) * 3;
        ctx.beginPath(); ctx.moveTo(r.x + wx, r.y); ctx.lineTo(r.x + wx - 1, r.y - r.length); ctx.stroke();
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});

bannerRegistry.set("weather-heavy-alpine-blizzard", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const snow = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      snow.length = 0;
      for (let i = 0; i < 50; i++) {
        snow.push({ x: rand(0, width), y: rand(0, height), depth: rand(0, 1), speed: rand(10, 40), size: rand(1, 4), wind: rand(-10, 10), phase: rand(0, Math.PI * 2) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save(); const mistGrad = ctx.createLinearGradient(0, 0, 0, height);
      mistGrad.addColorStop(0, "rgba(240, 248, 255, 0)"); mistGrad.addColorStop(0.6, "rgba(240, 248, 255, 0.15)"); mistGrad.addColorStop(1, "rgba(240, 248, 255, 0.3)");
      ctx.fillStyle = mistGrad; ctx.fillRect(0, 0, width, height); ctx.restore();
      ctx.save(); ctx.fillStyle = "#ffffff";
      snow.forEach((s) => {
        const gust = Math.sin(t * 2 + s.phase) * s.wind * 0.1;
        s.x += gust * 0.05; s.y += s.speed * (0.5 + s.depth) * 0.05;
        if (s.y > height + 10) { s.y = -10; s.x = rand(0, width); }
        if (s.x > width + 10) s.x = -10; if (s.x < -10) s.x = width + 10;
        const alpha = 0.4 + 0.6 * s.depth;
        ctx.globalAlpha = alpha; ctx.beginPath(); ctx.arc(s.x, s.y, s.size, 0, Math.PI * 2); ctx.fill();
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});


bannerRegistry.set("weather-aurora-borealis-night", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const stars = [];
    let auroraOffset = 0;
    const auroraWaves = [
      { amp: 40, freq: 0.02, speed: 0.5, phase: 0, color: "#34d399" },
      { amp: 30, freq: 0.03, speed: 0.7, phase: Math.PI, color: "#818cf8" },
    ];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      stars.length = 0;
      for (let i = 0; i < 40; i++) {
        stars.push({ x: rand(0, width), y: rand(0, height * 0.8), size: rand(0.5, 1.5), twinkle: rand(1, 4), phase: rand(0, Math.PI * 2) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save(); ctx.fillStyle = "#ffffff";
      stars.forEach((s) => {
        const alpha = 0.4 + 0.6 * Math.sin(t * s.twinkle + s.phase);
        ctx.globalAlpha = alpha; ctx.beginPath(); ctx.arc(s.x, s.y, s.size, 0, Math.PI * 2); ctx.fill();
      }); ctx.restore();
      ctx.save(); ctx.globalCompositeOperation = "screen";
      auroraOffset += 0.3;
      auroraWaves.forEach((w) => {
        ctx.beginPath(); ctx.moveTo(0, height);
        for (let x = 0; x <= width; x += 4) {
          const y = height * 0.5 + Math.sin(x * w.freq + t * w.speed + w.phase) * w.amp + Math.sin((x + auroraOffset) * 0.01) * 10;
          ctx.lineTo(x, y);
        }
        ctx.lineTo(width, height); ctx.closePath();
        const grad = ctx.createLinearGradient(0, height * 0.4, 0, height);
        grad.addColorStop(0, `${w.color}11`); grad.addColorStop(1, `${w.color}00`);
        ctx.fillStyle = grad; ctx.fill(); ctx.shadowColor = w.color; ctx.shadowBlur = 25;
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});


bannerRegistry.set("weather-misty-rainy-neon-city", {
  init(element) {
    applyTurbulence(element);
    const canvas = document.createElement("canvas");
    canvas.className = "banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.zIndex = "0";
    canvas.style.pointerEvents = "none";
    element.appendChild(canvas);
    const ctx = canvas.getContext("2d", { alpha: true, desynchronized: true });
    let width = 0, height = 0, raf = 0, start = 0;
    const rain = [];
    const lights = [];
    function resize() {
      const b = element.getBoundingClientRect();
      width = Math.max(1, b.width); height = Math.max(1, b.height);
      canvas.width = Math.round(width * (window.devicePixelRatio || 1));
      canvas.height = Math.round(height * (window.devicePixelRatio || 1));
      canvas.style.width = width + "px"; canvas.style.height = height + "px";
      const dpr = window.devicePixelRatio || 1;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      rain.length = 0;
      for (let i = 0; i < 28; i++) {
        rain.push({ x: rand(0, width), y: rand(0, height), speed: rand(14, 28), length: rand(10, 18), opacity: rand(0.2, 0.4) });
      }
      lights.length = 0;
      for (let i = 0; i < 10; i++) {
        lights.push({ x: rand(0, width), y: rand(height * 0.2, height * 0.8), color: rand(0, 1) > 0.5 ? "#38bdf8" : "#f472b6", size: rand(20, 60), intensity: rand(0.3, 0.8), phase: rand(0, Math.PI * 2) });
      }
    }
    function draw(time) {
      if (!start) start = time;
      const t = (time - start) * 0.001;
      ctx.clearRect(0, 0, width, height);
      ctx.save(); ctx.globalCompositeOperation = "screen";
      lights.forEach((l) => {
        const pulse = 0.7 + 0.3 * Math.sin(t * 2 + l.phase);
        const grad = ctx.createRadialGradient(l.x, l.y, 0, l.x, l.y, l.size);
        grad.addColorStop(0, `${l.color}${Math.round(l.intensity * pulse * 255).toString(16).padStart(2, "0")}`); grad.addColorStop(1, `${l.color}00`);
        ctx.fillStyle = grad; ctx.beginPath(); ctx.arc(l.x, l.y, l.size, 0, Math.PI * 2); ctx.fill();
      }); ctx.restore();
      ctx.save(); ctx.strokeStyle = "rgba(167, 160, 255, 0.35)"; ctx.lineWidth = 1.4; ctx.globalCompositeOperation = "screen";
      rain.forEach((r) => {
        r.y += r.speed * 0.05;
        if (r.y > height + r.length) { r.y = -r.length; r.x = rand(0, width); }
        const wx = Math.sin(t * 2 + r.x * 0.01) * 5;
        ctx.beginPath(); ctx.moveTo(r.x + wx, r.y); ctx.lineTo(r.x + wx - 2, r.y - r.length); ctx.stroke();
      }); ctx.restore();
      raf = requestAnimationFrame(draw);
    }
    resize(); window.addEventListener("resize", resize, { passive: true });
    raf = requestAnimationFrame(draw);
    return { destroy() { cancelAnimationFrame(raf); window.removeEventListener("resize", resize); canvas.remove(); } };
  },
  destroy(el) { const c = el.querySelector(".banner-canvas"); if (c) c.remove(); },
});


const instances = new WeakMap();
let visibleCount = 0;
let renderFrame = 0;

function requestRender() {
  if (!renderFrame && visibleCount > 0 && !isReducedMotion()) {
    renderFrame = requestAnimationFrame(() => {});
  }
}

function activate(el) {
  const styleKey = el.dataset.banner || "";
  if (!styleKey || !bannerRegistry.has(styleKey)) return;
  if (instances.get(el)) return;
  const def = bannerRegistry.get(styleKey);
  const instance = def.init(el);
  instances.set(el, { destroy: instance.destroy, visible: true, started: true });
  visibleCount++;
  requestRender();
}

function deactivate(el) {
  const inst = instances.get(el);
  if (!inst) return;
  inst.destroy();
  instances.delete(el);
  visibleCount = Math.max(0, visibleCount - 1);
}

const observer = new IntersectionObserver((entries) => {
  entries.forEach((entry) => {
    if (entry.isIntersecting) {
      activate(entry.target);
    } else {
      deactivate(entry.target);
    }
  });
}, { rootMargin: "50px" });

function scan(node) {
  if (node.nodeType !== Node.ELEMENT_NODE) return;
  const sel = ".presence-banner, .shop-banner-art";
  if (node.matches && node.matches(sel)) observer.observe(node);
  if (node.querySelectorAll) {
    node.querySelectorAll(sel).forEach((el) => observer.observe(el));
  }
}

scan(document);

const mutationObserver = new MutationObserver((mutations) => {
  mutations.forEach((mutation) => {
    mutation.addedNodes.forEach((node) => scan(node));
  });
});
mutationObserver.observe(document.body, { childList: true, subtree: true });

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") {
    visibleCount = 0;
  }
});

if (window.matchMedia) {
  window.matchMedia("(prefers-reduced-motion)").addEventListener("change", () => {
    motionDisabled = true;
    if (isReducedMotion()) {
      visibleCount = 0;
      instances.forEach((inst, el) => { inst.destroy(); instances.delete(el); });
    } else {
      motionDisabled = false;
    }
  });
}

})();