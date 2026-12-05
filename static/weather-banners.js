(() => {
  "use strict";
i
  const SVG_NS = "http://www.w3.org/2000/svg";
  const THREE_URL = "https://cdnjs.cloudflare.com/ajax/libs/three.js/r134/three.min.js";
  const VANTA_CLOUDS_URL = "https://cdn.jsdelivr.net/npm/vanta@0.5.24/dist/vanta.clouds.min.js";
  const VANTA_FOG_URL = "https://cdn.jsdelivr.net/npm/vanta@0.5.24/dist/vanta.fog.min.js";
  const CDN_TIMEOUT_MS = 8000;
  const WEATHER_TYPES = new Map([
    ["chat-banner-banner-category-5-hurricane", "hurricane"],
    ["chat-banner-banner-supercell-thunderstorm", "storm"],
    ["chat-banner-banner-blizzard-whiteout", "blizzard"],
    ["chat-banner-banner-golden-hour-sunshine", "sunshine"],
    ["chat-banner-banner-midnight-drizzle", "drizzle"],
  ]);
  const hostSelector = [...WEATHER_TYPES.keys()]
    .map((className) => `.shop-banner-art.${className}, .presence-banner.${className}`)
    .join(", ");
  const instances = new Set();
  const visibleInstances = new Set();
  const instanceByElement = new WeakMap();
  const dependencyPromises = new Map();
  const cdnFailed = new Set();
  const resizeObserver = "ResizeObserver" in window
    ? new ResizeObserver((entries) => {
      entries.forEach((entry) => {
        const instance = instanceByElement.get(entry.target);
        if (instance) resizeInstance(instance);
      });
    })
    : null;
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let animationFrame = 0;
  let previousFrameTime = 0;

  function createSvgElement(name, attributes) {
    const element = document.createElementNS(SVG_NS, name);
    Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, value));
    return element;
  }

  function addCloudFilter() {
    const svg = createSvgElement("svg", {
      "aria-hidden": "true",
      focusable: "false",
      width: "0",
      height: "0",
      class: "weather-filter-definitions",
    });
    const filter = createSvgElement("filter", {
      id: "thinkbaby-weather-cloud-filter",
      x: "-18%",
      y: "-28%",
      width: "136%",
      height: "156%",
      "color-interpolation-filters": "sRGB",
    });
    const turbulence = createSvgElement("feTurbulence", {
      type: "fractalNoise",
      baseFrequency: "0.012 0.028",
      numOctaves: "3",
      seed: "17",
      result: "weather-noise",
    });
    const movement = createSvgElement("animate", {
      attributeName: "baseFrequency",
      dur: "24s",
      values: "0.009 0.022;0.015 0.034;0.009 0.022",
      repeatCount: "indefinite",
    });
    const displacement = createSvgElement("feDisplacementMap", {
      in: "SourceGraphic",
      in2: "weather-noise",
      scale: "24",
      xChannelSelector: "R",
      yChannelSelector: "G",
    });
    turbulence.append(movement);
    filter.append(turbulence, displacement);
    svg.append(filter);
    document.body.append(svg);
  }

  function motionAllowed() {
    return document.visibilityState !== "hidden"
      && !document.body.classList.contains("reduce-motion")
      && !reducedMotion.matches;
  }

  function loadScriptWithTimeout(url, timeoutMs = CDN_TIMEOUT_MS) {
    return new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.async = true;
      script.src = url;
      let settled = false;
      const cleanup = () => {
        if (!settled) {
          settled = true;
          script.onload = null;
          script.onerror = null;
          script.onabort = null;
          clearTimeout(timer);
          try { document.head.removeChild(script); } catch { /* ignore */ }
        }
      };
      const timer = setTimeout(() => {
        reject(new Error(`Timeout loading ${url}`));
        cleanup();
      }, timeoutMs);
      script.onload = () => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          resolve();
        }
      };
      script.onerror = () => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(new Error(`Failed to load ${url}`));
        }
      };
      script.onabort = () => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          reject(new Error(`Aborted loading ${url}`));
        }
      };
      document.head.append(script);
    });
  }

  function loadDependency(name, url, ready) {
    if (ready()) return Promise.resolve();
    if (cdnFailed.has(name)) return Promise.reject(new Error(`CDN previously failed for ${name}`));
    if (dependencyPromises.has(name)) return dependencyPromises.get(name);

    const promise = loadScriptWithTimeout(url).then(() => {
      if (ready()) return;
      throw new Error(`${name} loaded without its expected global.`);
    }).catch((error) => {
      cdnFailed.add(name);
      throw error;
    });
    dependencyPromises.set(name, promise);
    return promise;
  }

  async function loadThree() {
    await loadDependency("three", THREE_URL, () => Boolean(window.THREE));
  }

  async function loadVanta(type) {
    await loadThree();
    const isClouds = type === "storm" || type === "sunshine";
    const name = isClouds ? "vanta-clouds" : "vanta-fog";
    const url = isClouds ? VANTA_CLOUDS_URL : VANTA_FOG_URL;
    const effectName = isClouds ? "CLOUDS" : "FOG";
    await loadDependency(name, url, () => Boolean(window.VANTA && window.VANTA[effectName]));
  }

  function randomBetween(min, max) {
    return min + Math.random() * (max - min);
  }

  function particleCount(type, width, height) {
    const baseCounts = {
      hurricane: 58,
      storm: 42,
      blizzard: 120,
      sunshine: 28,
      drizzle: 120,
    };
    const scale = Math.min(1.4, Math.max(0.65, Math.sqrt((width * height) / 18000)));
    return Math.max(12, Math.round(baseCounts[type] * scale));
  }

  function createParticle(type, width, height) {
    const depth = Math.random();
    const particle = {
      x: Math.random() * width,
      y: Math.random() * height,
      depth,
      phase: Math.random() * Math.PI * 2,
      size: randomBetween(0.55, 1.25) + depth * 1.4,
      opacity: randomBetween(0.12, 0.36) + depth * 0.34,
    };

    if (type === "hurricane") {
      particle.kind = Math.random() < 0.34 ? "mist" : "squall";
      particle.angle = Math.random() * Math.PI * 2;
      particle.radius = randomBetween(Math.min(width, height) * 0.08, width * 0.54);
      particle.angularSpeed = randomBetween(0.22, 0.9) * (Math.random() < 0.5 ? -1 : 1);
      particle.size = randomBetween(8, 24) * (0.55 + depth);
      particle.length = randomBetween(8, 24) * (0.45 + depth);
    } else if (type === "sunshine") {
      particle.y = height * randomBetween(0.12, 0.82);
      particle.size = randomBetween(width * 0.08, width * 0.25);
      particle.speed = randomBetween(2, 9) * (0.5 + depth);
    } else {
      particle.speed = type === "blizzard"
        ? randomBetween(14, 54) * (0.45 + depth)
        : randomBetween(42, 155) * (0.45 + depth);
      particle.wind = randomBetween(-12, 10) + depth * 14;
      particle.length = type === "drizzle"
        ? randomBetween(3, 10) * (0.5 + depth)
        : randomBetween(5, 15) * (0.5 + depth);
    }

    return particle;
  }

  function resizeInstance(instance) {
    const bounds = instance.element.getBoundingClientRect();
    const width = Math.max(0, bounds.width);
    const height = Math.max(0, bounds.height);
    if (!width || !height) return;

    const pixelRatio = Math.min(window.devicePixelRatio || 1, 1.5);
    if (width === instance.width && height === instance.height && pixelRatio === instance.pixelRatio) return;

    instance.width = width;
    instance.height = height;
    instance.pixelRatio = pixelRatio;
    instance.canvas.width = Math.round(width * pixelRatio);
    instance.canvas.height = Math.round(height * pixelRatio);
    instance.context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    instance.particles = Array.from(
      { length: particleCount(instance.type, width, height) },
      () => createParticle(instance.type, width, height),
    );
    if (instance.gpu) resizeHurricane(instance);
  }

  function addAtmosphere(element, type) {
    if (element.classList.contains("profile-banner")) return;
    if (instanceByElement.has(element)) return;

    const clouds = document.createElement("span");
    clouds.className = "weather-cloud-layer";
    clouds.setAttribute("aria-hidden", "true");
    const canvas = document.createElement("canvas");
    canvas.className = "weather-banner-canvas";
    canvas.setAttribute("aria-hidden", "true");
    element.append(clouds, canvas);

    const context = canvas.getContext("2d", { alpha: true, desynchronized: true });
    if (!context) {
      console.error("Weather banner effects could not start: canvas 2D context is unavailable.");
      clouds.remove();
      canvas.remove();
      return;
    }

    const instance = {
      element,
      canvas,
      context,
      clouds,
      type,
      width: 0,
      height: 0,
      pixelRatio: 0,
      particles: [],
      elapsed: Math.random() * 20,
      visible: false,
      starting: false,
      failed: false,
      effect: null,
      gpu: null,
      nextLightning: performance.now() + randomBetween(900, 2200),
      lightningStarted: -Infinity,
      lightningSegments: [],
      lightningPoint: { x: 0, y: 0 },
    };
    instances.add(instance);
    instanceByElement.set(element, instance);
    resizeInstance(instance);
    if (resizeObserver) resizeObserver.observe(element);

    if (intersectionObserver) intersectionObserver.observe(element);
    else {
      instance.visible = true;
      visibleInstances.add(instance);
      activateEffect(instance);
    }
  }

  function findWeatherType(element) {
    return [...element.classList].map((name) => WEATHER_TYPES.get(name)).find(Boolean);
  }

  function scan(node) {
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    if (node.matches(hostSelector)) {
      const type = findWeatherType(node);
      if (type) addAtmosphere(node, type);
    }
    node.querySelectorAll(hostSelector).forEach((element) => {
      const type = findWeatherType(element);
      if (type) addAtmosphere(element, type);
    });
  }

  function setVantaCanvasStyle(instance) {
    const vantaCanvas = [...instance.element.querySelectorAll("canvas")]
      .find((canvas) => canvas !== instance.canvas && canvas !== instance.gpu?.renderer.domElement);
    if (!vantaCanvas) return;
    vantaCanvas.setAttribute("aria-hidden", "true");
    Object.assign(vantaCanvas.style, {
      position: "absolute",
      zIndex: "0",
      inset: "0",
      width: "100%",
      height: "100%",
      pointerEvents: "none",
    });
  }

  function createVantaEffect(instance) {
    const common = {
      el: instance.element,
      THREE: window.THREE,
      mouseControls: false,
      touchControls: false,
      gyroControls: false,
      minHeight: 0,
      minWidth: 0,
      scale: 1,
      scaleMobile: 1,
    };
    let effect;

    if (instance.type === "storm") {
      effect = window.VANTA.CLOUDS({
        ...common,
        skyColor: 0x070b14,
        cloudColor: 0x1e293b,
        sunColor: 0x8b5cf6,
        sunGlareColor: 0x4338ca,
        sunlightColor: 0x312e81,
        speed: 1.6,
      });
    } else if (instance.type === "sunshine") {
      effect = window.VANTA.CLOUDS({
        ...common,
        skyColor: 0x0284c7,
        cloudColor: 0xfef3c7,
        sunColor: 0xf59e0b,
        sunGlareColor: 0xfbbf24,
        sunlightColor: 0xfff1c1,
        speed: 0.7,
      });
    } else if (instance.type === "blizzard") {
      effect = window.VANTA.FOG({
        ...common,
        highlightColor: 0xe0f2fe,
        midtoneColor: 0x38bdf8,
        lowlightColor: 0x0f172a,
        baseColor: 0x1e3a8a,
        speed: 3.5,
      });
    } else {
      effect = window.VANTA.FOG({
        ...common,
        highlightColor: 0x312e81,
        midtoneColor: 0x0f172a,
        lowlightColor: 0x020617,
        baseColor: 0x090d16,
        speed: 1.5,
      });
    }

    instance.effect = effect;
    setVantaCanvasStyle(instance);
  }

  const hurricaneVertexShader = `
    varying vec2 vUv;
    void main() {
      vUv = uv;
      gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
    }
  `;

  const hurricaneFragmentShader = `
    precision highp float;
    uniform vec2 resolution;
    uniform float time;
    varying vec2 vUv;

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
    }

    float noise(vec2 p) {
      vec2 i = floor(p);
      vec2 f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
        mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x),
        f.y
      );
    }

    float fbm(vec2 p) {
      float value = 0.0;
      float amplitude = 0.52;
      for (int i = 0; i < 5; i++) {
        value += amplitude * noise(p);
        p = p * 2.03 + vec2(8.7, 3.1);
        amplitude *= 0.48;
      }
      return value;
    }

    void main() {
      vec2 p = vUv - 0.5;
      p.x *= resolution.x / max(resolution.y, 1.0);
      float radius = length(p);
      float angle = atan(p.y, p.x);
      float turbulence = fbm(p * 7.0 + vec2(time * 0.015, -time * 0.011));
      float spiral = angle + log(max(radius, 0.012)) * 4.8 + turbulence * 0.75 - time * 0.28;
      float bands = sin(spiral * 3.3 + fbm(p * 12.0 - time * 0.02) * 1.7);
      float cloud = smoothstep(-0.2, 0.72, bands + turbulence - radius * 0.32);
      float eyewall = exp(-pow((radius - 0.115) * 17.0, 2.0));
      float eye = 1.0 - smoothstep(0.075, 0.14, radius);
      float mist = fbm(p * 16.0 + vec2(time * 0.05, time * 0.025));

      vec3 deepSea = vec3(0.025, 0.055, 0.09);
      vec3 tealCloud = vec3(0.035, 0.34, 0.31);
      vec3 slateCloud = vec3(0.32, 0.39, 0.48);
      vec3 color = mix(deepSea, tealCloud, cloud * 0.88);
      color = mix(color, slateCloud, smoothstep(0.52, 0.9, cloud + mist * 0.35) * 0.72);
      color += vec3(0.24, 0.38, 0.43) * eyewall * (0.48 + mist * 0.4);
      color = mix(color, vec3(0.012, 0.025, 0.045), eye * 0.88);
      color += vec3(0.22, 0.32, 0.34) * mist * cloud * 0.18;
      gl_FragColor = vec4(color, 1.0);
    }
  `;

  function createHurricaneEffect(instance) {
    const THREE = window.THREE;
    const canvas = document.createElement("canvas");
    canvas.className = "weather-gpu-canvas";
    canvas.setAttribute("aria-hidden", "true");
    instance.element.insertBefore(canvas, instance.clouds);

    const renderer = new THREE.WebGLRenderer({
      canvas,
      alpha: false,
      antialias: false,
      powerPreference: "low-power",
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.setClearColor(0x07121b, 1);
    const uniforms = {
      time: { value: 0 },
      resolution: { value: new THREE.Vector2(instance.width, instance.height) },
    };
    const material = new THREE.ShaderMaterial({
      uniforms,
      vertexShader: hurricaneVertexShader,
      fragmentShader: hurricaneFragmentShader,
    });
    const geometry = new THREE.PlaneGeometry(2, 2);
    const scene = new THREE.Scene();
    scene.add(new THREE.Mesh(geometry, material));
    const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 2);
    camera.position.z = 1;
    instance.gpu = { canvas, renderer, uniforms, material, geometry, scene, camera };
    resizeHurricane(instance);
  }

  function resizeHurricane(instance) {
    if (!instance.gpu) return;
    instance.gpu.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    instance.gpu.renderer.setSize(instance.width, instance.height, false);
    instance.gpu.uniforms.resolution.value.set(instance.width, instance.height);
  }

  function destroyEffect(instance) {
    if (instance.effect) {
      instance.effect.destroy();
      instance.effect = null;
    }
    if (instance.gpu) {
      instance.gpu.geometry.dispose();
      instance.gpu.material.dispose();
      instance.gpu.renderer.dispose();
      instance.gpu.renderer.forceContextLoss();
      instance.gpu.canvas.remove();
      instance.gpu = null;
    }
    instance.element.querySelectorAll(".vanta-canvas").forEach((canvas) => canvas.remove());
  }

  function drawSoftCircle(context, x, y, radius, color, opacity) {
    const gradient = context.createRadialGradient(x, y, 0, x, y, radius);
    const centerAlpha = Math.round(opacity * 255).toString(16).padStart(2, "0");
    const midAlpha = Math.round(opacity * 0.35 * 255).toString(16).padStart(2, "0");
    gradient.addColorStop(0, `${color}${centerAlpha}`);
    gradient.addColorStop(0.55, `${color}${midAlpha}`);
    gradient.addColorStop(1, `${color}00`);
    context.fillStyle = gradient;
    context.fillRect(x - radius, y - radius, radius * 2, radius * 2);
  }

  function moveFallingParticle(particle, instance, delta, time, snow) {
    const gust = Math.sin(time * 1.7 + particle.phase) * (snow ? 22 : 4);
    particle.x += (particle.wind + gust) * delta;
    particle.y += particle.speed * delta;
    if (particle.y > instance.height + particle.length) {
      particle.y = -particle.length;
      particle.x = Math.random() * instance.width;
    }
    if (particle.x > instance.width + 12) particle.x = -12;
    if (particle.x < -12) particle.x = instance.width + 12;
  }

  function drawHurricane(instance, delta, time) {
    const { context, width, height } = instance;
    const centerX = width * 0.52;
    const centerY = height * 0.52;
    instance.particles.forEach((particle) => {
      particle.angle += particle.angularSpeed * delta;
      const radius = particle.radius + Math.sin(time * 2.1 + particle.phase) * 3;
      const x = centerX + Math.cos(particle.angle) * radius;
      const y = centerY + Math.sin(particle.angle) * radius * 0.48;
      if (particle.kind === "mist") {
        drawSoftCircle(context, x, y, particle.size, "#b8d5d3", particle.opacity * 0.45);
        return;
      }
      const tangentX = -Math.sin(particle.angle);
      const tangentY = Math.cos(particle.angle) * 0.48;
      const length = particle.length;
      context.beginPath();
      context.moveTo(x, y);
      context.quadraticCurveTo(
        x + tangentX * length * 0.45 + 4,
        y + tangentY * length * 0.45 + length * 0.35,
        x + tangentX * length,
        y + tangentY * length + length * 0.7,
      );
      context.strokeStyle = `rgba(204, 251, 241, ${particle.opacity * 0.42})`;
      context.lineWidth = particle.size * 0.09;
      context.stroke();
    });
  }

  function drawRain(context, particle, color) {
    context.beginPath();
    context.moveTo(particle.x, particle.y);
    context.lineTo(particle.x - particle.wind * 0.05, particle.y - particle.length);
    context.strokeStyle = `rgba(${color}, ${particle.opacity})`;
    context.lineWidth = particle.size * 0.42;
    context.stroke();
  }

  function drawBlizzard(instance, delta, time) {
    const { context, width, height } = instance;
    instance.particles.forEach((particle) => {
      moveFallingParticle(particle, instance, delta, time, true);
      drawSoftCircle(context, particle.x, particle.y, particle.size * 1.7, "#eaf5ff", particle.opacity * 0.58);
    });
    drawSoftCircle(context, width * 0.18, height * 0.5, width * 0.3, "#e0f2fe", 0.09);
    drawSoftCircle(context, width * 0.78, height * 0.55, width * 0.34, "#eff6ff", 0.08);
  }

  function drawStormRain(instance, delta, time) {
    instance.particles.forEach((particle) => {
      moveFallingParticle(particle, instance, delta, time, false);
      drawRain(instance.context, particle, "196, 181, 253");
    });
  }

  function drawDrizzle(instance, delta, time) {
    instance.particles.forEach((particle) => {
      moveFallingParticle(particle, instance, delta, time, false);
      drawRain(instance.context, particle, "191, 219, 254");
    });
    const { context, width, height } = instance;
    const shimmer = context.createLinearGradient(0, height * 0.68, 0, height);
    shimmer.addColorStop(0, "rgba(56, 189, 248, 0)");
    shimmer.addColorStop(1, `rgba(125, 211, 252, ${0.06 + Math.sin(time * 1.3) * 0.025})`);
    context.fillStyle = shimmer;
    context.fillRect(0, height * 0.68, width, height * 0.32);
    drawSoftCircle(context, width * 0.62, height * 0.98, width * 0.36, "#38bdf8", 0.12);
  }

  function drawSunlight(instance, time) {
    const { context, width, height } = instance;
    const x = width * 0.78;
    const y = height * 0.22;
    const radius = Math.max(width, height) * 0.6;
    context.save();
    context.globalCompositeOperation = "screen";
    if (typeof context.createConicGradient === "function") {
      context.beginPath();
      context.arc(x, y, radius, 0, Math.PI * 2);
      context.clip();
      context.filter = "blur(7px)";
      const rays = context.createConicGradient(time * 0.025, x, y);
      rays.addColorStop(0, "rgba(255, 242, 190, 0.22)");
      rays.addColorStop(0.08, "rgba(255, 242, 190, 0.02)");
      rays.addColorStop(0.16, "rgba(255, 242, 190, 0.18)");
      rays.addColorStop(0.25, "rgba(255, 242, 190, 0.01)");
      rays.addColorStop(0.34, "rgba(255, 242, 190, 0.2)");
      rays.addColorStop(0.43, "rgba(255, 242, 190, 0.01)");
      rays.addColorStop(0.52, "rgba(255, 242, 190, 0.16)");
      rays.addColorStop(0.62, "rgba(255, 242, 190, 0.01)");
      rays.addColorStop(0.72, "rgba(255, 242, 190, 0.2)");
      rays.addColorStop(0.82, "rgba(255, 242, 190, 0.01)");
      rays.addColorStop(0.92, "rgba(255, 242, 190, 0.14)");
      rays.addColorStop(1, "rgba(255, 242, 190, 0.22)");
      context.fillStyle = rays;
      context.fillRect(x - radius, y - radius, radius * 2, radius * 2);
      context.filter = "none";
    }
    drawSoftCircle(context, x, y, Math.max(width * 0.24, height * 1.3), "#fff0b5", 0.34);
    context.restore();
  }

  function drawSunshine(instance, delta, time) {
    const { context, width, height } = instance;
    context.globalCompositeOperation = "screen";
    instance.particles.forEach((particle) => {
      particle.x += particle.speed * delta;
      particle.y += Math.sin(time * 0.4 + particle.phase) * delta * 2;
      if (particle.x - particle.size > width) {
        particle.x = -particle.size;
        particle.y = height * randomBetween(0.12, 0.82);
      }
      drawSoftCircle(context, particle.x, particle.y, particle.size, "#fff8e3", particle.opacity * 0.18);
    });
    drawSunlight(instance, time);
    context.globalCompositeOperation = "source-over";
  }

  function fractalBranch(x1, y1, x2, y2, depth, displacement, segments, canFork) {
    if (depth <= 0) {
      segments.push([x1, y1, x2, y2]);
      return;
    }

    const midpointX = (x1 + x2) / 2 + randomBetween(-displacement, displacement);
    const midpointY = (y1 + y2) / 2 + randomBetween(-displacement * 0.3, displacement * 0.3);
    fractalBranch(x1, y1, midpointX, midpointY, depth - 1, displacement * 0.58, segments, canFork);
    if (canFork && depth <= 4 && Math.random() < 0.38) {
      const branchLength = randomBetween(8, 22) * (1 + depth * 0.18);
      fractalBranch(
        midpointX,
        midpointY,
        midpointX + randomBetween(-branchLength, branchLength),
        midpointY + branchLength,
        2,
        branchLength * 0.45,
        segments,
        false,
      );
    }
    fractalBranch(midpointX, midpointY, x2, y2, depth - 1, displacement * 0.58, segments, canFork);
  }

  function makeLightning(instance, now) {
    const startX = randomBetween(instance.width * 0.28, instance.width * 0.72);
    const endX = startX + randomBetween(-instance.width * 0.17, instance.width * 0.17);
    const segments = [];
    fractalBranch(startX, -2, endX, instance.height + 5, 6, instance.width * 0.12, segments, true);
    instance.lightningSegments = segments;
    instance.lightningPoint = { x: startX, y: instance.height * 0.42 };
    instance.lightningStarted = now;
    instance.nextLightning = now + randomBetween(2600, 5400);
  }

  function drawLightning(instance, now) {
    if (now >= instance.nextLightning) makeLightning(instance, now);
    const age = now - instance.lightningStarted;
    if (age < 0 || age > 1300) return;

    const glow = Math.max(0, 1 - age / 1300);
    const { context, width, height } = instance;
    context.save();
    context.globalCompositeOperation = "screen";
    const { x, y } = instance.lightningPoint;
    drawSoftCircle(context, x, y, width * (0.45 + glow * 0.18), "#a5a1ff", glow * 0.22);
    context.fillStyle = `rgba(203, 195, 255, ${glow * 0.07})`;
    context.fillRect(0, 0, width, height);

    if (age < 190) {
      context.beginPath();
      instance.lightningSegments.forEach(([x1, y1, x2, y2]) => {
        context.moveTo(x1, y1);
        context.lineTo(x2, y2);
      });
      context.lineCap = "round";
      context.lineJoin = "round";
      context.shadowColor = "#c4b5fd";
      context.shadowBlur = 12;
      context.strokeStyle = `rgba(167, 160, 255, ${glow * 0.9})`;
      context.lineWidth = 3.2;
      context.stroke();
      context.shadowBlur = 3;
      context.strokeStyle = `rgba(255, 255, 255, ${glow})`;
      context.lineWidth = 1.05;
      context.stroke();
    }
    context.restore();
  }

  function renderInstance(instance, delta, now) {
    if (!instance.width || !instance.height) return;
    const time = instance.elapsed;
    const { context, width, height } = instance;
    context.clearRect(0, 0, width, height);
    context.globalAlpha = 1;
    context.globalCompositeOperation = "source-over";
    context.filter = "none";

    if (instance.type === "hurricane") drawHurricane(instance, delta, time);
    if (instance.type === "storm") drawStormRain(instance, delta, time);
    if (instance.type === "blizzard") drawBlizzard(instance, delta, time);
    if (instance.type === "sunshine") drawSunshine(instance, delta, time);
    if (instance.type === "drizzle") drawDrizzle(instance, delta, time);
    if (instance.type === "storm") drawLightning(instance, now);

    if (instance.gpu) {
      instance.gpu.uniforms.time.value = time;
      instance.gpu.renderer.render(instance.gpu.scene, instance.gpu.camera);
    }
  }

  function renderFrame(now) {
    animationFrame = 0;
    if (!motionAllowed() || document.visibilityState === "hidden") return;
    const delta = previousFrameTime ? Math.min((now - previousFrameTime) / 1000, 0.05) : 0.016;
    previousFrameTime = now;
    instances.forEach((instance) => {
      if (!instance.element.isConnected) {
        disposeInstance(instance);
        return;
      }
      if (!visibleInstances.has(instance)) return;
      instance.elapsed += delta;
      renderInstance(instance, delta, now);
    });
    if (visibleInstances.size) animationFrame = requestAnimationFrame(renderFrame);
  }

  function requestRender() {
    if (!animationFrame && visibleInstances.size && motionAllowed() && document.visibilityState !== "hidden") {
      animationFrame = requestAnimationFrame(renderFrame);
    }
  }

  function activateEffect(instance) {
    if (!instance.visible || instance.starting || instance.effect || instance.gpu || instance.failed || !motionAllowed()) return;
    instance.starting = true;
    const effectPromise = instance.type === "hurricane"
      ? loadThree().then(() => {
        if (instance.visible && instance.element.isConnected && motionAllowed()) createHurricaneEffect(instance);
      })
      : loadVanta(instance.type).then(() => {
        if (instance.visible && instance.element.isConnected && motionAllowed()) createVantaEffect(instance);
      });

    effectPromise.catch((error) => {
      instance.failed = true;
      console.warn(`Weather renderer failed for ${instance.type}: ${error.message}. Banner will show static background.`);
    }).finally(() => {
      instance.starting = false;
      requestRender();
    });
  }

  function deactivateEffect(instance) {
    if (instance.effect || instance.gpu) destroyEffect(instance);
  }

  function disposeInstance(instance) {
    deactivateEffect(instance);
    instances.delete(instance);
    visibleInstances.delete(instance);
    instanceByElement.delete(instance.element);
    if (resizeObserver) resizeObserver.unobserve(instance.element);
    if (intersectionObserver) intersectionObserver.unobserve(instance.element);
  }

  function scanAndCleanup(node) {
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    if (node.isConnected) scan(node);
    node.querySelectorAll(hostSelector).forEach((element) => {
      if (element.isConnected) scan(element);
    });
    instances.forEach((instance) => {
      if (!instance.element.isConnected) disposeInstance(instance);
    });
  }

  const intersectionObserver = "IntersectionObserver" in window
    ? new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        const instance = instanceByElement.get(entry.target);
        if (!instance) return;
        instance.visible = entry.isIntersecting;
        if (entry.isIntersecting) {
          visibleInstances.add(instance);
          activateEffect(instance);
        } else {
          visibleInstances.delete(instance);
          deactivateEffect(instance);
        }
      });
      if (visibleInstances.size) requestRender();
      else if (animationFrame) {
        cancelAnimationFrame(animationFrame);
        animationFrame = 0;
      }
    }, { rootMargin: "0px" })
    : null;

  addCloudFilter();
  document.querySelectorAll(hostSelector).forEach((element) => {
    const type = findWeatherType(element);
    if (type) addAtmosphere(element, type);
  });

  const mutationObserver = new MutationObserver((records) => {
    records.forEach((record) => record.addedNodes.forEach(scanAndCleanup));
    records.forEach((record) => record.removedNodes.forEach(scanAndCleanup));
  });
  mutationObserver.observe(document.body, { childList: true, subtree: true });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      if (animationFrame) {
        cancelAnimationFrame(animationFrame);
        animationFrame = 0;
      }
      visibleInstances.forEach(deactivateEffect);
      return;
    }
    visibleInstances.forEach(activateEffect);
    requestRender();
  });

  const handleMotionChange = () => {
    if (!motionAllowed()) {
      if (animationFrame) {
        cancelAnimationFrame(animationFrame);
        animationFrame = 0;
      }
      visibleInstances.forEach(deactivateEffect);
      return;
    }
    visibleInstances.forEach(activateEffect);
    requestRender();
  };
  if (typeof reducedMotion.addEventListener === "function") {
    reducedMotion.addEventListener("change", handleMotionChange);
  } else {
    reducedMotion.addListener(handleMotionChange);
  }

  if (!resizeObserver) {
    window.addEventListener("resize", () => {
      instances.forEach(resizeInstance);
    }, { passive: true });
  }
})();
