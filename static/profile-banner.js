/*
 * Thinkbaby ProfileBanner — shared, reusable animated banner renderer.
 * One lightweight 2D canvas per banner (never WebGL), 2.5D depth projection,
 * ResizeObserver sizing, requestAnimationFrame with offscreen pausing, and
 * optional CSS 3D tilt on hover. All 21 shop banner themes are defined below.
 *
 * Usage:  new ProfileBanner(element, "banner-bikini-bubbles", { interactive })
 *   or declaratively: <span data-banner="banner-bikini-bubbles"></span>
 *   then call initProfileBanners(document) (auto-runs + observes the DOM).
 */
(function () {
  "use strict";

  var THEMES = {
    "north-pole-aurora": { bg: ["#04121f", "#0a2a3a"], glow: "#34d399", mode: "ribbons", count: 46, speed: 1.0, accent: "#a78bfa" },
    "festive-lights": { bg: ["#0a0714", "#1a0f2a"], glow: "#fbbf24", mode: "bokeh", count: 40, speed: 0.6, accent: "#f87171" },
    "peppermint-shimmer": { bg: ["#3a0a12", "#7f1d1d"], glow: "#fecaca", mode: "sparkle", count: 44, speed: 1.1, accent: "#ef4444" },
    "category-5-hurricane": { bg: ["#04121b", "#0b2b33"], glow: "#22d3ee", mode: "spiral", count: 60, speed: 1.6, accent: "#a5f3fc", lightning: true },
    "supercell-thunderstorm": { bg: ["#05060f", "#141a2e"], glow: "#818cf8", mode: "rain", count: 70, speed: 2.2, accent: "#c7d2fe", lightning: true },
    "blizzard-whiteout": { bg: ["#0b1a2e", "#1e3a5f"], glow: "#e0f2fe", mode: "snow", count: 90, speed: 2.4, accent: "#eff6ff", fog: true },
    "golden-hour-sunshine": { bg: ["#3a1d2a", "#7c3a1d"], glow: "#fbbf24", mode: "rays", count: 34, speed: 0.5, accent: "#fde68a" },
    "midnight-drizzle": { bg: ["#050510", "#101a3a"], glow: "#38bdf8", mode: "rain", count: 60, speed: 1.8, accent: "#7dd3fc", ripples: true },
    "christmas-presents": { bg: ["#1a0f0a", "#3a1d12"], glow: "#f59e0b", mode: "embers", count: 40, speed: 1.0, accent: "#ef4444" },
    "christmas-tree": { bg: ["#04140c", "#0a2a1a"], glow: "#22c55e", mode: "snow", count: 50, speed: 0.9, accent: "#f87171", ornaments: true },
    "bikini-bubbles": { bg: ["#0a3a4a", "#0e7490"], glow: "#67e8f9", mode: "bubbles", count: 46, speed: 1.0, accent: "#a5f3fc" },
    "jellyfish-fields": { bg: ["#0a0a2a", "#1e1b4b"], glow: "#e879f9", mode: "jelly", count: 30, speed: 0.7, accent: "#f0abfc" },
    "golden-pineapple": { bg: ["#0a3a4a", "#0e7490"], glow: "#fde047", mode: "bubbles", count: 40, speed: 0.9, accent: "#fef08a", rays: true },
    "quiet-mountain-town": { bg: ["#0a1428", "#1e293b"], glow: "#93c5fd", mode: "snow", count: 54, speed: 0.8, accent: "#bfdbfe", mountains: true },
    "winter-bus-stop": { bg: ["#0a1020", "#1f2937"], glow: "#fbbf24", mode: "snow", count: 50, speed: 1.0, accent: "#fde68a", lamp: true },
    "orange-parka": { bg: ["#0a1a2e", "#1e3a8a"], glow: "#fb923c", mode: "crystals", count: 40, speed: 0.7, accent: "#fed7aa" },
    "snow-day-cutouts": { bg: ["#bfe0ff", "#f2f9ff"], glow: "#ffffff", mode: "snow", count: 46, speed: 0.9, accent: "#dbeafe", hills: true, dark: false },
    "winter-bus-stop-friends": { bg: ["#0a1020", "#1f2937"], glow: "#fbbf24", mode: "snow", count: 54, speed: 1.0, accent: "#fde68a", lamp: true },
    "woodland-critter-christmas": { bg: ["#04140c", "#0a2a1a"], glow: "#f59e0b", mode: "fireflies", count: 44, speed: 0.8, accent: "#fca5a5" },
    "holiday-toy-train": { bg: ["#0a0a1f", "#1a1a3a"], glow: "#f87171", mode: "snow", count: 56, speed: 1.1, accent: "#fca5a5", train: true },
    "pastel-sky-parade": { bg: ["#fbcfe8", "#bfdbfe"], glow: "#ffffff", mode: "balloons", count: 26, speed: 0.6, accent: "#f9a8d4", dark: false }
  };

  function rand(a, b) { return a + Math.random() * (b - a); }
  function hexToRgb(hex) {
    var h = hex.replace("#", "");
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    return { r: parseInt(h.slice(0, 2), 16), g: parseInt(h.slice(2, 4), 16), b: parseInt(h.slice(4, 6), 16) };
  }
  function rgba(hex, a) { var c = hexToRgb(hex); return "rgba(" + c.r + "," + c.g + "," + c.b + "," + a + ")"; }

  function ProfileBanner(container, variant, options) {
    options = options || {};
    this.container = container;
    this.theme = THEMES[variant] || THEMES["bikini-bubbles"];
    this.interactive = options.interactive !== false;
    this.reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.canvas = document.createElement("canvas");
    this.canvas.className = "profile-banner-canvas";
    this.canvas.setAttribute("aria-hidden", "true");
    this.ctx = this.canvas.getContext("2d");
    container.appendChild(this.canvas);
    this.particles = [];
    this.w = 0; this.h = 0; this.dpr = 1;
    this.t = 0; this.last = 0; this.raf = 0; this.visible = true;
    this.px = 0; this.py = 0; this.tx = 0; this.ty = 0;
    this.lightning = 0; this.nextLightning = rand(1, 4);
    this._onMove = this.onMove.bind(this);
    this._onLeave = this.onLeave.bind(this);
    if (this.interactive) {
      container.addEventListener("mousemove", this._onMove);
      container.addEventListener("mouseleave", this._onLeave);
    }
    this.ro = "ResizeObserver" in window ? new ResizeObserver(this.resize.bind(this)) : null;
    if (this.ro) this.ro.observe(container);
    else window.addEventListener("resize", this.resize.bind(this));
    this.io = "IntersectionObserver" in window ? new IntersectionObserver(this.onVisibility.bind(this)) : null;
    if (this.io) this.io.observe(container);
    this.resize();
    this.seed();
    this.draw(0);
    if (!this.reduced) this.loop(0);
  }

  ProfileBanner.prototype.onMove = function (e) {
    var r = this.container.getBoundingClientRect();
    this.tx = ((e.clientX - r.left) / r.width - 0.5) * 2;
    this.ty = ((e.clientY - r.top) / r.height - 0.5) * 2;
    if (this.interactive) {
      this.container.style.transform = "perspective(600px) rotateX(" + (-this.ty * 3).toFixed(2) + "deg) rotateY(" + (this.tx * 3).toFixed(2) + "deg)";
    }
  };
  ProfileBanner.prototype.onLeave = function () {
    this.tx = 0; this.ty = 0;
    this.container.style.transform = "";
  };
  ProfileBanner.prototype.onVisibility = function (entries) {
    this.visible = entries[0].isIntersecting;
    if (this.visible && !this.reduced && !this.raf) this.loop(0);
  };
  ProfileBanner.prototype.resize = function () {
    var r = this.container.getBoundingClientRect();
    if (!r.width || !r.height) return;
    this.dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.w = r.width; this.h = r.height;
    this.canvas.width = Math.round(r.width * this.dpr);
    this.canvas.height = Math.round(r.height * this.dpr);
    this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    if (this.reduced) this.draw(0);
  };
  ProfileBanner.prototype.seed = function () {
    var count = Math.round(this.theme.count * Math.min(1.6, Math.max(0.6, (this.w * this.h) / 16000)));
    this.particles = [];
    for (var i = 0; i < count; i++) this.particles.push(this.makeParticle(true));
  };
  ProfileBanner.prototype.makeParticle = function (anywhere) {
    var z = Math.random();
    return {
      x: Math.random() * this.w,
      y: anywhere ? Math.random() * this.h : -10,
      z: z,
      r: rand(0.6, 1.4) + z * 2.2,
      sp: rand(0.4, 1.4) * this.theme.speed,
      ph: Math.random() * Math.PI * 2,
      drift: rand(-1, 1)
    };
  };
  ProfileBanner.prototype.loop = function (now) {
    this.raf = 0;
    if (!this.visible || this.reduced) return;
    var dt = this.last ? Math.min((now - this.last) / 1000, 0.05) : 0.016;
    this.last = now;
    this.t += dt;
    this.px += (this.tx - this.px) * 0.08;
    this.py += (this.ty - this.py) * 0.08;
    this.draw(dt);
    this.raf = requestAnimationFrame(this.loop.bind(this));
  };

  ProfileBanner.prototype.draw = function (dt) {
    var ctx = this.ctx, w = this.w, h = this.h, th = this.theme;
    if (!w || !h) return;
    var g = ctx.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, th.bg[0]); g.addColorStop(1, th.bg[1]);
    ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);

    if (th.mountains) this.drawMountains(ctx, w, h);
    if (th.hills) this.drawHills(ctx, w, h);
    if (th.lamp) this.drawLamp(ctx, w, h);
    if (th.train) this.drawTrain(ctx, w, h);
    if (th.rays || th.mode === "rays") this.drawRays(ctx, w, h);

    var i, p, x, y, s;
    for (i = 0; i < this.particles.length; i++) {
      p = this.particles[i];
      p.y += p.sp * (th.mode === "rain" ? 60 : th.mode === "bubbles" ? -22 : 14) * dt;
      p.x += p.drift * 8 * dt + this.px * p.z * 10 * dt;
      if (p.y > h + 8) { p.y = -8; p.x = Math.random() * w; }
      if (p.y < -12 && th.mode === "bubbles") { p.y = h + 8; p.x = Math.random() * w; }
      if (p.x > w + 8) p.x = -8; if (p.x < -8) p.x = w + 8;
      x = p.x + this.px * p.z * 16;
      y = p.y + this.py * p.z * 12;
      s = p.r * (0.5 + p.z);
      this.drawParticle(ctx, p, x, y, s, th);
    }

    if (th.ornaments) this.drawOrnaments(ctx, w, h);
    if (th.ripples) this.drawRipples(ctx, w, h);
    if (th.lightning) this.drawLightning(ctx, w, h, dt);
    if (th.fog) { ctx.fillStyle = rgba(th.glow, 0.06); ctx.fillRect(0, 0, w, h); }
  };

  ProfileBanner.prototype.drawParticle = function (ctx, p, x, y, s, th) {
    var a = 0.25 + p.z * 0.6;
    switch (th.mode) {
      case "rain":
        ctx.strokeStyle = rgba(th.accent, a * 0.7); ctx.lineWidth = s * 0.6;
        ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x - 2, y - s * 6); ctx.stroke();
        break;
      case "bubbles":
        ctx.strokeStyle = rgba(th.accent, a * 0.8); ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(x, y, s * 1.6, 0, Math.PI * 2); ctx.stroke();
        ctx.fillStyle = rgba("#ffffff", a * 0.25); ctx.beginPath(); ctx.arc(x - s * 0.5, y - s * 0.5, s * 0.5, 0, Math.PI * 2); ctx.fill();
        break;
      case "bokeh":
      case "embers":
      case "fireflies":
        var gg = ctx.createRadialGradient(x, y, 0, x, y, s * 3);
        gg.addColorStop(0, rgba(th.glow, a)); gg.addColorStop(1, rgba(th.glow, 0));
        ctx.fillStyle = gg; ctx.beginPath(); ctx.arc(x, y, s * 3, 0, Math.PI * 2); ctx.fill();
        break;
      case "jelly":
        ctx.fillStyle = rgba(th.glow, a * 0.5);
        ctx.beginPath(); ctx.ellipse(x, y, s * 2.2, s * 1.6, 0, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = rgba(th.accent, a * 0.5); ctx.lineWidth = 1;
        for (var k = -1; k <= 1; k++) { ctx.beginPath(); ctx.moveTo(x + k * s, y); ctx.lineTo(x + k * s + Math.sin(this.t + p.ph) * 3, y + s * 4); ctx.stroke(); }
        break;
      case "balloons":
        ctx.fillStyle = rgba(th.accent, a * 0.85);
        ctx.beginPath(); ctx.ellipse(x, y, s * 2, s * 2.6, 0, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = rgba("#ffffff", a * 0.4); ctx.beginPath(); ctx.moveTo(x, y + s * 2.6); ctx.lineTo(x, y + s * 4); ctx.stroke();
        break;
      case "crystals":
        ctx.strokeStyle = rgba(th.accent, a); ctx.lineWidth = 1;
        for (var c = 0; c < 3; c++) { var an = (Math.PI / 3) * c; ctx.beginPath(); ctx.moveTo(x - Math.cos(an) * s * 2, y - Math.sin(an) * s * 2); ctx.lineTo(x + Math.cos(an) * s * 2, y + Math.sin(an) * s * 2); ctx.stroke(); }
        break;
      case "sparkle":
        ctx.fillStyle = rgba("#ffffff", a);
        ctx.fillRect(x, y, s, s);
        break;
      case "ribbons":
        ctx.strokeStyle = rgba(p.z > 0.5 ? th.glow : th.accent, a * 0.5);
        ctx.lineWidth = s * 2;
        ctx.beginPath();
        for (var rx = 0; rx <= this.w; rx += 12) { var ry = y + Math.sin(rx * 0.02 + this.t + p.ph) * 10; if (rx === 0) ctx.moveTo(rx, ry); else ctx.lineTo(rx, ry); }
        ctx.stroke();
        break;
      default: /* snow */
        ctx.fillStyle = rgba(th.dark === false ? "#ffffff" : th.accent, a);
        ctx.beginPath(); ctx.arc(x, y, s, 0, Math.PI * 2); ctx.fill();
    }
  };

  ProfileBanner.prototype.drawRays = function (ctx, w, h) {
    ctx.save(); ctx.globalCompositeOperation = "screen";
    var cx = w * 0.78, cy = h * 0.2, r = Math.max(w, h) * 0.9;
    var rg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
    rg.addColorStop(0, rgba(this.theme.glow, 0.35)); rg.addColorStop(1, rgba(this.theme.glow, 0));
    ctx.fillStyle = rg; ctx.fillRect(0, 0, w, h); ctx.restore();
  };
  ProfileBanner.prototype.drawMountains = function (ctx, w, h) {
    ctx.fillStyle = "rgba(255,255,255,0.08)";
    ctx.beginPath(); ctx.moveTo(0, h); ctx.lineTo(w * 0.25, h * 0.45); ctx.lineTo(w * 0.5, h); ctx.closePath(); ctx.fill();
    ctx.beginPath(); ctx.moveTo(w * 0.4, h); ctx.lineTo(w * 0.7, h * 0.35); ctx.lineTo(w, h); ctx.closePath(); ctx.fill();
  };
  ProfileBanner.prototype.drawHills = function (ctx, w, h) {
    ctx.fillStyle = "rgba(255,255,255,0.55)";
    ctx.beginPath(); ctx.moveTo(0, h); ctx.quadraticCurveTo(w * 0.3, h * 0.7, w * 0.6, h); ctx.quadraticCurveTo(w * 0.85, h * 0.8, w, h); ctx.closePath(); ctx.fill();
  };
  ProfileBanner.prototype.drawLamp = function (ctx, w, h) {
    var lx = w * 0.72, ly = h * 0.3;
    var lg = ctx.createRadialGradient(lx, ly, 0, lx, ly, h * 0.8);
    lg.addColorStop(0, rgba(this.theme.glow, 0.5)); lg.addColorStop(1, rgba(this.theme.glow, 0));
    ctx.fillStyle = lg; ctx.beginPath(); ctx.arc(lx, ly, h * 0.8, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "rgba(0,0,0,0.5)"; ctx.fillRect(lx - 1.5, ly, 3, h - ly);
  };
  ProfileBanner.prototype.drawTrain = function (ctx, w, h) {
    var ty = h * 0.62;
    ctx.fillStyle = "rgba(10,10,20,0.85)";
    for (var i = 0; i < 3; i++) { var bx = (w * 0.1) + i * w * 0.22; ctx.fillRect(bx, ty, w * 0.16, h * 0.16); ctx.fillRect(bx + w * 0.02, ty - h * 0.05, w * 0.05, h * 0.05); }
    ctx.fillStyle = rgba(this.theme.glow, 0.8);
    for (var j = 0; j < 3; j++) { var wx = (w * 0.1) + j * w * 0.22 + w * 0.03; ctx.fillRect(wx, ty + h * 0.03, w * 0.03, h * 0.04); }
  };
  ProfileBanner.prototype.drawOrnaments = function (ctx, w, h) {
    for (var i = 0; i < 6; i++) { var x = (i + 0.5) * (w / 6), y = h * (0.2 + (i % 3) * 0.18); var gg = ctx.createRadialGradient(x, y, 0, x, y, 8); gg.addColorStop(0, rgba(this.theme.accent, 0.9)); gg.addColorStop(1, rgba(this.theme.accent, 0)); ctx.fillStyle = gg; ctx.beginPath(); ctx.arc(x, y, 8, 0, Math.PI * 2); ctx.fill(); }
  };
  ProfileBanner.prototype.drawRipples = function (ctx, w, h) {
    ctx.strokeStyle = rgba(this.theme.accent, 0.25); ctx.lineWidth = 1;
    for (var i = 0; i < 4; i++) { var rx = (i + 0.5) * (w / 4), ry = h * 0.92; ctx.beginPath(); ctx.ellipse(rx, ry, 10 + ((this.t * 20 + i * 10) % 30), 3, 0, 0, Math.PI * 2); ctx.stroke(); }
  };
  ProfileBanner.prototype.drawLightning = function (ctx, w, h, dt) {
    this.nextLightning -= dt;
    if (this.nextLightning <= 0) { this.lightning = 1; this.nextLightning = rand(2.5, 6); }
    if (this.lightning > 0) {
      this.lightning -= dt * 2.5;
      ctx.fillStyle = rgba("#e0e7ff", Math.max(0, this.lightning) * 0.18);
      ctx.fillRect(0, 0, w, h);
      if (this.lightning > 0.6) {
        ctx.strokeStyle = rgba("#ffffff", 0.9); ctx.lineWidth = 2;
        ctx.beginPath(); var bx = w * 0.5;
        for (var y = 0; y < h; y += 12) { bx += rand(-6, 6); ctx.lineTo(bx, y); }
        ctx.stroke();
      }
    }
  };

  ProfileBanner.prototype.destroy = function () {
    if (this.raf) cancelAnimationFrame(this.raf);
    if (this.ro) this.ro.disconnect();
    if (this.io) this.io.disconnect();
    this.container.removeEventListener("mousemove", this._onMove);
    this.container.removeEventListener("mouseleave", this._onLeave);
    if (this.canvas && this.canvas.parentNode) this.canvas.parentNode.removeChild(this.canvas);
  };

  function initProfileBanners(root) {
    root = root || document;
    var nodes = root.querySelectorAll ? root.querySelectorAll("[data-banner]") : [];
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (el.__profileBanner) continue;
      if (el.dataset.banner.indexOf("flag-") === 0) continue;
      el.__profileBanner = new ProfileBanner(el, el.dataset.banner, { interactive: el.dataset.interactive !== "false" });
    }
  }

  window.ProfileBanner = ProfileBanner;
  window.initProfileBanners = initProfileBanners;

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { initProfileBanners(document); });
  else initProfileBanners(document);

  var mo = new MutationObserver(function (mutations) {
    for (var i = 0; i < mutations.length; i++) {
      var m = mutations[i];
      for (var j = 0; j < m.addedNodes.length; j++) if (m.addedNodes[j].nodeType === 1) initProfileBanners(m.addedNodes[j]);
      for (var k = 0; k < m.removedNodes.length; k++) {
        var n = m.removedNodes[k];
        if (n.nodeType === 1 && n.__profileBanner) { n.__profileBanner.destroy(); n.__profileBanner = null; }
      }
    }
  });
  mo.observe(document.body, { childList: true, subtree: true });
})();