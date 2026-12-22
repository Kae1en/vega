/* Subtle ambient particle field for public + auth pages.
   Local, dependency-free, CSP-safe; pauses when hidden and respects reduced motion. */
(function () {
  "use strict";
  const canvas = document.getElementById("particle-field");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const PALETTES = {
    light: {
      dot: [[79, 70, 229], [34, 211, 238]],
      line: "79, 70, 229",
      lineAlpha: 0.075,
      dotAlpha: 0.42,
    },
    dark: {
      dot: [[165, 180, 252], [34, 211, 238]],
      line: "129, 140, 248",
      lineAlpha: 0.12,
      dotAlpha: 0.62,
    },
    christmas: {
      dot: [[255, 255, 255], [217, 178, 90]],
      line: "184, 145, 47",
      lineAlpha: 0.11,
      dotAlpha: 0.6,
    },
  };

  let width = 0;
  let height = 0;
  let dpr = 1;
  let particles = [];
  let palette = PALETTES.light;
  let raf = 0;
  let last = 0;
  let running = false;

  function currentTheme() {
    const t = (document.documentElement.getAttribute("data-theme") || "").toLowerCase();
    return PALETTES[t] ? t : "light";
  }

  function refreshPalette() {
    palette = PALETTES[currentTheme()];
    canvas.dataset.theme = currentTheme();
  }

  function resize() {
    width = window.innerWidth;
    height = window.innerHeight;
    dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.max(1, Math.round(width * dpr));
    canvas.height = Math.max(1, Math.round(height * dpr));
    canvas.style.width = width + "px";
    canvas.style.height = height + "px";
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const target = Math.max(22, Math.min(64, Math.round((width * height) / 30000)));
    if (particles.length > target) {
      particles.length = target;
    }
    while (particles.length < target) {
      particles.push(makeParticle(true));
    }
    if (reduceMotion.matches) drawFrame(0, true);
  }

  function makeParticle(scatter) {
    const speed = 0.08 + Math.random() * 0.16;
    const angle = Math.random() * Math.PI * 2;
    return {
      x: Math.random() * width,
      y: scatter ? Math.random() * height : height + 6,
      vx: Math.cos(angle) * speed,
      vy: Math.sin(angle) * speed - 0.03,
      r: 0.7 + Math.random() * 1.3,
      tone: Math.random() < 0.72 ? 0 : 1,
      phase: Math.random() * Math.PI * 2,
      twinkle: 0.55 + Math.random() * 0.85,
    };
  }

  function wrap(p) {
    if (p.x < -12) p.x = width + 12;
    if (p.x > width + 12) p.x = -12;
    if (p.y < -12) p.y = height + 12;
    if (p.y > height + 12) p.y = -12;
  }

  function drawFrame(dt, still) {
    ctx.clearRect(0, 0, width, height);
    const n = particles.length;
    const t = still ? 0 : performance.now() * 0.001;

    for (let i = 0; i < n; i++) {
      const p = particles[i];
      if (!still) {
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        wrap(p);
      }
    }

    // Faint constellation lines between nearby particles.
    if (!still) {
      const maxDist = width < 640 ? 92 : 118;
      const maxDist2 = maxDist * maxDist;
      ctx.lineWidth = 0.6;
      for (let i = 0; i < n; i++) {
        const a = particles[i];
        for (let j = i + 1; j < n; j++) {
          const b = particles[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const d2 = dx * dx + dy * dy;
          if (d2 > maxDist2) continue;
          const alpha = (1 - Math.sqrt(d2) / maxDist) * palette.lineAlpha;
          ctx.strokeStyle = "rgba(" + palette.line + "," + alpha.toFixed(3) + ")";
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
        }
      }
    }

    for (let i = 0; i < n; i++) {
      const p = particles[i];
      const rgb = palette.dot[p.tone];
      const flicker = still ? 0.85 : 0.55 + 0.45 * Math.sin(t * p.twinkle + p.phase);
      const alpha = palette.dotAlpha * flicker;
      ctx.fillStyle = "rgba(" + rgb[0] + "," + rgb[1] + "," + rgb[2] + "," + alpha.toFixed(3) + ")";
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function loop(now) {
    if (!running) return;
    const dt = Math.min(48, last ? now - last : 16) / 16.6667;
    last = now;
    drawFrame(dt, false);
    raf = window.requestAnimationFrame(loop);
  }

  function start() {
    if (reduceMotion.matches) {
      stop();
      drawFrame(0, true);
      return;
    }
    if (running) return;
    running = true;
    last = 0;
    raf = window.requestAnimationFrame(loop);
  }

  function stop() {
    running = false;
    if (raf) window.cancelAnimationFrame(raf);
    raf = 0;
  }

  let resizeTimer = 0;
  window.addEventListener("resize", () => {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(resize, 140);
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stop();
    else start();
  });

  const mo = new MutationObserver(() => {
    refreshPalette();
    if (reduceMotion.matches) drawFrame(0, true);
  });
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  if (typeof reduceMotion.addEventListener === "function") {
    reduceMotion.addEventListener("change", start);
  }

  refreshPalette();
  resize();
  start();
})();
