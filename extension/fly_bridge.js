(() => {
  if (window.__MYXA_BRIDGE_LOADED__) return;
  window.__MYXA_BRIDGE_LOADED__ = true;

  const WS_URL = "ws://127.0.0.1:8765";
  const TICK_MS = 50; // 20 Hz closed-loop

  let ws = null;
  let connected = false;
  let enabled = false;
  let collapsed = false;
  let waitingReply = false;

  // Cached discovered global keys on slither.com / slither.io
  let cachedSnakeKey = null;
  let cachedSnakesKey = null;
  let cachedFoodsKey = null;

  let lastSense = {
    food_left: 0, food_right: 0,
    threat_left: 0, threat_right: 0,
    food_richness: 0, threat_close: 0,
  };

  // Life tracking
  let lifeCount = 0;
  let wasAlive = false;
  let lifeStartMs = 0;
  let peakLen = 0;
  const recentLives = [];

  // Active spike particles with smooth decay for crisp visualization on top of grey brain
  const activeSpikes = []; // { x, y, kind, life }

  // Oscilloscope buffers
  const HIST_LEN = 110;
  const histFood = new Array(HIST_LEN).fill(0);
  const histSteer = new Array(HIST_LEN).fill(0.5);
  const histThreat = new Array(HIST_LEN).fill(0);

  // ============================================================================
  // Load Real Grey Drosophila Brain Image
  // ============================================================================
  const brainImg = new Image();
  let brainImgReady = false;
  brainImg.onload = () => { brainImgReady = true; };
  if (window.__FLY_BRAIN_IMG__) {
    brainImg.src = window.__FLY_BRAIN_IMG__;
  }

  // ============================================================================
  // Minimalist Scientific Instrument UI (No neon slop)
  // ============================================================================
  const style = document.createElement("style");
  style.textContent = `
    #fly-hud {
      position: fixed; top: 10px; right: 10px; z-index: 999999;
      width: 320px; max-height: calc(100vh - 20px); overflow-y: auto;
      background: rgba(15, 17, 21, 0.94);
      border: 1px solid #262a33;
      border-radius: 6px;
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
      color: #d4d8e0;
      font-family: 'Inter', -apple-system, 'Segoe UI', sans-serif;
      font-size: 11px;
      user-select: none;
      backdrop-filter: blur(8px);
    }
    #fly-hud::-webkit-scrollbar { width: 4px; }
    #fly-hud::-webkit-scrollbar-thumb { background: #2d3340; border-radius: 2px; }
    .fh-mono { font-family: 'JetBrains Mono', 'Consolas', monospace; font-variant-numeric: tabular-nums; }
    .fh-top {
      display: flex; justify-content: space-between; align-items: center;
      padding: 8px 10px; border-bottom: 1px solid #22262f;
    }
    .fh-brand {
      display: flex; align-items: center; gap: 7px;
      font-weight: 600; font-size: 11.5px; letter-spacing: 0.6px; color: #f3f4f6;
    }
    .fh-dot {
      width: 7px; height: 7px; border-radius: 50%; background: #ef4444;
    }
    .fh-dot.on { background: #22c55e; }
    .fh-actions { display: flex; align-items: center; gap: 6px; }
    .fh-btn-sm {
      background: #1b1f27; border: 1px solid #2d3340; color: #9ca3af;
      border-radius: 4px; padding: 2px 7px; font-size: 10px; cursor: pointer;
    }
    .fh-btn-sm:hover { color: #f3f4f6; border-color: #4b5563; }
    .fh-stats {
      display: grid; grid-template-columns: repeat(4, 1fr);
      border-bottom: 1px solid #22262f; background: #12151a;
    }
    .fh-stat { padding: 5px 8px; border-right: 1px solid #1e222a; }
    .fh-stat:last-child { border-right: none; }
    .fh-k { font-size: 9px; color: #6b7280; text-transform: uppercase; letter-spacing: 0.5px; }
    .fh-v { font-size: 11.5px; font-weight: 600; color: #e5e7eb; margin-top: 1px; }
    .fh-ctrl { padding: 8px 10px; border-bottom: 1px solid #22262f; }
    .fh-toggle {
      width: 100%; padding: 6px 10px; border-radius: 4px;
      border: 1px solid #303642; background: #1a1e26; color: #d1d5db;
      font-size: 11px; font-weight: 600; letter-spacing: 0.4px;
      cursor: pointer; transition: background 0.12s, border-color 0.12s;
    }
    .fh-toggle:hover { background: #222731; }
    .fh-toggle.active {
      background: #e5e7eb; color: #0f1115; border-color: #e5e7eb;
    }
    .fh-brain-sec {
      padding: 8px 10px; border-bottom: 1px solid #22262f;
    }
    .fh-sec-hdr {
      display: flex; justify-content: space-between; align-items: center;
      font-size: 9.5px; color: #6b7280; letter-spacing: 0.5px; margin-bottom: 6px;
      text-transform: uppercase;
    }
    .fh-brain-frame {
      position: relative; background: #111317; border: 1px solid #22262f;
      border-radius: 4px; overflow: hidden;
    }
    .fh-circuits {
      padding: 8px 10px; border-bottom: 1px solid #22262f;
      display: flex; flex-direction: column; gap: 5px;
    }
    .fh-row {
      display: grid; grid-template-columns: 10px 84px 1fr 34px;
      gap: 7px; align-items: center; font-size: 10.5px;
    }
    .fh-swatch { width: 6px; height: 6px; border-radius: 50%; }
    .fh-cname { color: #9ca3af; }
    .fh-track { height: 4px; background: #1d212a; border-radius: 2px; overflow: hidden; }
    .fh-fill { height: 100%; width: 0%; border-radius: 2px; transition: width 0.06s linear; }
    .fh-cval { text-align: right; color: #d1d5db; font-size: 10px; }
    .fh-scope-sec { padding: 8px 10px; border-bottom: 1px solid #22262f; }
    .fh-lives { padding: 7px 10px; }
    .fh-tbl { width: 100%; border-collapse: collapse; font-size: 10px; }
    .fh-tbl th { color: #6b7280; text-align: left; font-weight: 500; padding-bottom: 3px; }
    .fh-tbl td { color: #d1d5db; padding: 1.5px 0; }
    #fly-tab {
      position: fixed; top: 10px; right: 10px; z-index: 999999; display: none;
      padding: 6px 10px; border-radius: 5px;
      background: rgba(15, 17, 21, 0.94); border: 1px solid #2d3340;
      color: #e5e7eb; font-family: 'Inter', sans-serif; font-size: 11px; font-weight: 600;
      cursor: pointer;
    }
  `;
  document.head.appendChild(style);

  const tab = document.createElement("button");
  tab.id = "fly-tab";
  tab.textContent = "DROSOPHILA · 783";
  document.body.appendChild(tab);

  const hud = document.createElement("div");
  hud.id = "fly-hud";
  hud.innerHTML = `
    <div class="fh-top">
      <div class="fh-brand">
        <span id="fh-dot" class="fh-dot"></span>
        <span>DROSOPHILA · 783</span>
      </div>
      <div class="fh-actions">
        <span id="fh-state" class="fh-mono" style="font-size:10px;color:#6b7280;">OFFLINE</span>
        <button id="fh-min" class="fh-btn-sm" title="Hide">_</button>
      </div>
    </div>

    <div class="fh-stats">
      <div class="fh-stat"><div class="fh-k">Life</div><div id="fh-life" class="fh-v fh-mono">#0</div></div>
      <div class="fh-stat"><div class="fh-k">Len</div><div id="fh-len" class="fh-v fh-mono">0</div></div>
      <div class="fh-stat"><div class="fh-k">Rate</div><div id="fh-rate" class="fh-v fh-mono">0 kHz</div></div>
      <div class="fh-stat"><div class="fh-k">Tick</div><div id="fh-ms" class="fh-v fh-mono">0ms</div></div>
    </div>

    <div class="fh-ctrl">
      <button id="fh-toggle" class="fh-toggle fh-mono">AUTOPILOT: OFF [F8]</button>
    </div>

    <div class="fh-brain-sec">
      <div class="fh-sec-hdr">
        <span>FlyWire Connectome (138,639)</span>
        <span id="fh-steer" class="fh-mono" style="color:#9ca3af;">0.00 rad</span>
      </div>
      <div class="fh-brain-frame">
        <canvas id="fh-brain-cv" width="298" height="310" style="display:block;width:100%;height:310px;"></canvas>
      </div>
    </div>

    <div class="fh-circuits">
      <div class="fh-row">
        <span class="fh-swatch" style="background:#f59e0b;"></span>
        <span class="fh-cname">Sugar GRN</span>
        <div class="fh-track"><div id="fh-b-sugar" class="fh-fill" style="background:#f59e0b;"></div></div>
        <span id="fh-v-sugar" class="fh-cval fh-mono">0</span>
      </div>
      <div class="fh-row">
        <span class="fh-swatch" style="background:#38bdf8;"></span>
        <span class="fh-cname">DNa01/02 L</span>
        <div class="fh-track"><div id="fh-b-dnal" class="fh-fill" style="background:#38bdf8;"></div></div>
        <span id="fh-v-dnal" class="fh-cval fh-mono">0</span>
      </div>
      <div class="fh-row">
        <span class="fh-swatch" style="background:#fb923c;"></span>
        <span class="fh-cname">DNa01/02 R</span>
        <div class="fh-track"><div id="fh-b-dnar" class="fh-fill" style="background:#fb923c;"></div></div>
        <span id="fh-v-dnar" class="fh-cval fh-mono">0</span>
      </div>
      <div class="fh-row">
        <span class="fh-swatch" style="background:#ef4444;"></span>
        <span class="fh-cname">MDN Escape</span>
        <div class="fh-track"><div id="fh-b-mdn" class="fh-fill" style="background:#ef4444;"></div></div>
        <span id="fh-v-mdn" class="fh-cval fh-mono">0</span>
      </div>
      <div class="fh-row">
        <span class="fh-swatch" style="background:#94a3b8;"></span>
        <span class="fh-cname">P9 Walk</span>
        <div class="fh-track"><div id="fh-b-p9" class="fh-fill" style="background:#94a3b8;"></div></div>
        <span id="fh-v-p9" class="fh-cval fh-mono">0</span>
      </div>
    </div>

    <div class="fh-scope-sec">
      <div class="fh-sec-hdr">
        <span>Sensory / Motor Trace</span>
        <span id="fh-boost" class="fh-mono" style="color:#6b7280;">BOOST OFF</span>
      </div>
      <canvas id="fh-scope-cv" width="298" height="46" style="display:block;width:100%;height:46px;background:#111317;border:1px solid #22262f;border-radius:3px;"></canvas>
    </div>

    <div class="fh-lives">
      <div class="fh-sec-hdr" style="margin-bottom:4px;"><span>Recent Runs</span><span id="fh-age" class="fh-mono">0.0s</span></div>
      <table class="fh-tbl fh-mono">
        <thead><tr><th>#</th><th>Time</th><th>Peak Len</th></tr></thead>
        <tbody id="fh-lives-body"><tr><td colspan="3" style="color:#6b7280;">waiting for game...</td></tr></tbody>
      </table>
    </div>
  `;
  document.body.appendChild(hud);

  const elDot = document.getElementById("fh-dot");
  const elState = document.getElementById("fh-state");
  const elLife = document.getElementById("fh-life");
  const elLen = document.getElementById("fh-len");
  const elRate = document.getElementById("fh-rate");
  const elMs = document.getElementById("fh-ms");
  const elSteer = document.getElementById("fh-steer");
  const elBoost = document.getElementById("fh-boost");
  const elAge = document.getElementById("fh-age");
  const elLivesBody = document.getElementById("fh-lives-body");
  const elToggle = document.getElementById("fh-toggle");
  const elMin = document.getElementById("fh-min");

  const brainCtx = document.getElementById("fh-brain-cv").getContext("2d");
  const scopeCtx = document.getElementById("fh-scope-cv").getContext("2d");

  const setBar = (id, pct, txt) => {
    document.getElementById("fh-b-" + id).style.width = `${Math.max(0, Math.min(100, pct))}%`;
    document.getElementById("fh-v-" + id).textContent = txt;
  };

  function updateToggleUI() {
    if (enabled) {
      elToggle.textContent = "AUTOPILOT: ACTIVE [F8]";
      elToggle.classList.add("active");
    } else {
      elToggle.textContent = "AUTOPILOT: OFF [F8]";
      elToggle.classList.remove("active");
      if (typeof window.setAcceleration === "function") {
        try { window.setAcceleration(0); } catch (_) {}
      }
    }
  }

  elToggle.addEventListener("click", () => { enabled = !enabled; updateToggleUI(); });
  window.addEventListener("keydown", (e) => {
    if (e.key === "F8") { enabled = !enabled; updateToggleUI(); }
  });
  elMin.addEventListener("click", () => {
    collapsed = true; hud.style.display = "none"; tab.style.display = "block";
  });
  tab.addEventListener("click", () => {
    collapsed = false; hud.style.display = "block"; tab.style.display = "none";
  });

  // ============================================================================
  // Robust Auto-Discovery for slither.com/io & slither.io Globals
  // ============================================================================
  function isSnakeObj(v) {
    return (
      v && typeof v === "object" &&
      typeof v.xx === "number" && typeof v.yy === "number" &&
      typeof v.ang === "number" && Array.isArray(v.pts)
    );
  }

  function getPlayerSnake() {
    if (isSnakeObj(window.slither)) return window.slither;
    if (isSnakeObj(window.snake)) return window.snake;
    if (cachedSnakeKey && isSnakeObj(window[cachedSnakeKey])) return window[cachedSnakeKey];

    // Scan window globals if renamed
    const keys = Object.keys(window);
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (k.length > 14) continue;
      try {
        const v = window[k];
        if (isSnakeObj(v)) {
          cachedSnakeKey = k;
          return v;
        }
      } catch (_) {}
    }
    return null;
  }

  function getAllSnakes() {
    if (Array.isArray(window.slithers) && window.slithers.length) return window.slithers;
    if (Array.isArray(window.snakes) && window.snakes.length) return window.snakes;
    if (cachedSnakesKey && Array.isArray(window[cachedSnakesKey])) return window[cachedSnakesKey];

    const keys = Object.keys(window);
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (k.length > 14) continue;
      try {
        const v = window[k];
        if (Array.isArray(v) && v.length > 0 && isSnakeObj(v[0])) {
          cachedSnakesKey = k;
          return v;
        }
      } catch (_) {}
    }
    return [];
  }

  function getFoods() {
    if (Array.isArray(window.foods) && window.foods.length) return window.foods;
    if (cachedFoodsKey && Array.isArray(window[cachedFoodsKey])) return window[cachedFoodsKey];

    const keys = Object.keys(window);
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (k.length > 14) continue;
      try {
        const v = window[k];
        if (Array.isArray(v) && v.length > 10 && v[0] && typeof v[0].xx === "number" && typeof v[0].sz === "number") {
          cachedFoodsKey = k;
          return v;
        }
      } catch (_) {}
    }
    return [];
  }

  function getSnakeLength(me) {
    try {
      if (window.fpsls && window.fmlts && typeof me.sct === "number") {
        const len = Math.floor(15 * (window.fpsls[me.sct] + (me.fam || 0) / window.fmlts[me.sct] - 1) - 5);
        if (Number.isFinite(len) && len > 0) return len;
      }
    } catch (_) {}
    if (typeof me.sct === "number") return Math.max(10, Math.floor(me.sct * 10));
    return 10;
  }

  // ============================================================================
  // Real Grey Brain + Live Firing Neurons Renderer (60 FPS smooth decay)
  // ============================================================================
  const SPIKE_COLORS = [
    [226, 232, 240], // 0: general connectome (crisp white-silver)
    [245, 158, 11],  // 1: Sugar GRN (amber)
    [56, 189, 248],  // 2: DNa01/02 Left (ice blue)
    [251, 146, 60],  // 3: DNa01/02 Right (coral orange)
    [239, 68, 68],   // 4: MDN Escape (red)
  ];

  function renderBrainFrame() {
    if (!collapsed) {
      const w = 298, h = 310;
      brainCtx.fillStyle = "#111317";
      brainCtx.fillRect(0, 0, w, h);

      if (brainImgReady) {
        // Draw real grey Drosophila brain centered and crisp
        const imgAspect = brainImg.width / brainImg.height;
        const boxAspect = w / h;
        let dw = w, dh = h, dx = 0, dy = 0;
        if (imgAspect > boxAspect) {
          dh = w / imgAspect;
          dy = (h - dh) / 2;
        } else {
          dw = h * imgAspect;
          dx = (w - dw) / 2;
        }
        brainCtx.globalAlpha = 0.88;
        brainCtx.drawImage(brainImg, dx, dy, dw, dh);
        brainCtx.globalAlpha = 1.0;

        // Draw active firing neurons directly on top of the grey anatomy
        for (let i = activeSpikes.length - 1; i >= 0; i--) {
          const sp = activeSpikes[i];
          sp.life -= 0.065;
          if (sp.life <= 0) {
            activeSpikes.splice(i, 1);
            continue;
          }
          const px = dx + sp.x * dw;
          const py = dy + sp.y * dh;
          const [r, g, b] = SPIKE_COLORS[sp.kind] || SPIKE_COLORS[0];
          const a = Math.min(1, sp.life);
          const rad = sp.kind === 0 ? 1.6 : 2.5;

          // Soft halo
          brainCtx.fillStyle = `rgba(${r},${g},${b},${a * 0.28})`;
          brainCtx.beginPath();
          brainCtx.arc(px, py, rad * 2.6, 0, Math.PI * 2);
          brainCtx.fill();

          // Bright neuron soma core
          brainCtx.fillStyle = `rgba(${r},${g},${b},${a * 0.95})`;
          brainCtx.beginPath();
          brainCtx.arc(px, py, rad, 0, Math.PI * 2);
          brainCtx.fill();
        }
      }
    }
    requestAnimationFrame(renderBrainFrame);
  }
  requestAnimationFrame(renderBrainFrame);

  function renderScope() {
    const w = 298, h = 46;
    scopeCtx.fillStyle = "#111317";
    scopeCtx.fillRect(0, 0, w, h);

    scopeCtx.strokeStyle = "#1e222b";
    scopeCtx.lineWidth = 1;
    scopeCtx.beginPath();
    scopeCtx.moveTo(0, h / 2); scopeCtx.lineTo(w, h / 2);
    scopeCtx.stroke();

    const draw = (arr, color) => {
      scopeCtx.strokeStyle = color;
      scopeCtx.lineWidth = 1.3;
      scopeCtx.beginPath();
      for (let i = 0; i < arr.length; i++) {
        const x = (i / (arr.length - 1)) * w;
        const y = h - 4 - Math.max(0, Math.min(1, arr[i])) * (h - 8);
        if (i === 0) scopeCtx.moveTo(x, y);
        else scopeCtx.lineTo(x, y);
      }
      scopeCtx.stroke();
    };
    draw(histFood, "#f59e0b");
    draw(histSteer, "#38bdf8");
    draw(histThreat, "#ef4444");
  }

  function isSnakeAlive(me) {
    if (!me) return false;
    if (window.playing === false) return false;
    if (typeof me.dead_amt === "number" && me.dead_amt > 0) return false;
    return true;
  }

  function updateLivesLog(me) {
    const alive = isSnakeAlive(me);
    if (alive) {
      const len = getSnakeLength(me);
      if (!wasAlive) {
        lifeCount += 1;
        lifeStartMs = Date.now();
        peakLen = len;
        elLife.textContent = `#${lifeCount}`;
      }
      if (len > peakLen) peakLen = len;
      elAge.textContent = `${((Date.now() - lifeStartMs) / 1000).toFixed(1)}s`;
      elLen.textContent = `${len}`;
    } else if (wasAlive) {
      const dur = ((Date.now() - lifeStartMs) / 1000).toFixed(1);
      const finalLen = me ? getSnakeLength(me) : peakLen;
      recentLives.unshift({ id: lifeCount, dur: `${dur}s`, len: peakLen });
      if (recentLives.length > 4) recentLives.pop();
      elLivesBody.innerHTML = recentLives
        .map((l) => `<tr><td>#${l.id}</td><td>${l.dur}</td><td>${l.len}</td></tr>`)
        .join("");
      if (connected && ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "death", final_len: finalLen }));
      }
    }
    wasAlive = alive;
  }

  // ============================================================================
  // WebSocket Bridge
  // ============================================================================
  function connectWS() {
    try { ws = new WebSocket(WS_URL); } catch (_) { setTimeout(connectWS, 2000); return; }

    ws.onopen = () => {
      connected = true;
      waitingReply = false;
      elDot.classList.add("on");
      elState.textContent = "LIVE";
      elState.style.color = "#22c55e";
    };

    ws.onmessage = (ev) => {
      waitingReply = false;
      try {
        const data = JSON.parse(ev.data);
        if (data.type === "motor") {
          applyMotorCommand(data);
          updateTelemetryUI(data);
        }
      } catch (_) {}
    };

    ws.onclose = () => {
      connected = false;
      waitingReply = false;
      elDot.classList.remove("on");
      elState.textContent = "OFFLINE";
      elState.style.color = "#ef4444";
      setTimeout(connectWS, 1500);
    };

    ws.onerror = () => { try { ws.close(); } catch (_) {} };
  }
  connectWS();

  // ============================================================================
  // Sensory Extraction & Motor Execution
  // ============================================================================
  function wrapAngle(a) {
    while (a > Math.PI) a -= 2 * Math.PI;
    while (a < -Math.PI) a += 2 * Math.PI;
    return a;
  }

  function extractSensoryState(me) {
    if (!me) return null;
    const hx = me.xx, hy = me.yy, ang = me.ang;

    let foodLeft = 0, foodRight = 0, foodRich = 0;
    const foods = getFoods();
    for (let i = 0; i < foods.length; i++) {
      const f = foods[i];
      if (!f || f.eaten) continue;
      const dx = f.xx - hx, dy = f.yy - hy;
      const d2 = dx * dx + dy * dy;
      if (d2 > 580 * 580 || d2 < 1) continue;
      const d = Math.sqrt(d2);
      const rel = wrapAngle(Math.atan2(dy, dx) - ang);
      if (Math.abs(rel) > 2.2) continue;
      const sz = f.sz || 1;
      // Square size so big dead-snake loot orbs strongly attract the fly
      const weight = (sz * sz * 22.0) / (d + 45.0);
      foodRich += weight * 0.15;
      if (rel < 0) foodLeft += weight * Math.min(1.0, Math.abs(rel) * 1.4 + 0.2);
      else foodRight += weight * Math.min(1.0, Math.abs(rel) * 1.4 + 0.2);
    }

    let threatLeft = 0, threatRight = 0, threatClose = 0;
    const snakes = getAllSnakes();
    for (let i = 0; i < snakes.length; i++) {
      const s = snakes[i];
      if (!s || s === me || (me.id !== undefined && s.id === me.id)) continue;
      const checkPoint = (px, py, isHead) => {
        const dx = px - hx, dy = py - hy;
        const d2 = dx * dx + dy * dy;
        const maxR = isHead ? 580 : 440;
        if (d2 > maxR * maxR || d2 < 1) return;
        const d = Math.sqrt(d2);
        const rel = wrapAngle(Math.atan2(dy, dx) - ang);
        if (Math.abs(rel) > 1.95) return;
        const urgency = (isHead ? 2.1 : 1.1) * Math.pow((maxR - d) / maxR, 1.85);
        if (d < 190 && Math.abs(rel) < 1.1) {
          threatClose = Math.max(threatClose, (190 - d) / 190);
        }
        if (rel < 0) threatLeft += urgency;
        else threatRight += urgency;
      };
      // Check enemy head + predicted position ~0.4s ahead along its heading
      checkPoint(s.xx, s.yy, true);
      if (typeof s.ang === "number") {
        checkPoint(s.xx + Math.cos(s.ang) * 95, s.yy + Math.sin(s.ang) * 95, true);
      }
      const pts = s.pts || [];
      for (let j = 0; j < pts.length; j += 2) {
        const p = pts[j];
        if (!p || p.dying) continue;
        checkPoint(p.xx, p.yy, false);
      }
    }

    const grd = window.grd || 21600;
    const cx = hx - grd, cy = hy - grd;
    const distWall = grd - Math.hypot(cx, cy);
    if (distWall < 950) {
      const rel = wrapAngle(Math.atan2(cy, cx) - ang);
      const wallUrgency = Math.pow((950 - Math.max(0, distWall)) / 950, 1.7) * 3.2;
      if (rel < 0) threatLeft += wallUrgency;
      else threatRight += wallUrgency;
      if (distWall < 280) threatClose = Math.max(threatClose, 0.8);
    }

    const clamp01 = (v) => Math.max(0, Math.min(1, v));
    // Normalize food smoothly without slamming both sides to 1.00
    const foodNorm = Math.max(12.0, foodLeft + foodRight);
    return {
      food_left: clamp01(foodLeft / foodNorm * 1.6),
      food_right: clamp01(foodRight / foodNorm * 1.6),
      threat_left: clamp01(threatLeft / 1.5),
      threat_right: clamp01(threatRight / 1.5),
      food_richness: clamp01(foodRich / 6.0),
      threat_close: clamp01(threatClose),
    };
  }

  function applyMotorCommand(motor) {
    if (!enabled) return;
    const me = getPlayerSnake();
    if (!me) return;

    const targetAng = me.ang + motor.turn_rad;
    const radius = 260;
    const xm = Math.cos(targetAng) * radius;
    const ym = Math.sin(targetAng) * radius;

    window.xm = xm;
    window.ym = ym;
    window.dispatchEvent(new MouseEvent("mousemove", {
      bubbles: true,
      clientX: window.innerWidth / 2 + xm,
      clientY: window.innerHeight / 2 + ym,
    }));

    if (typeof window.setAcceleration === "function") {
      try { window.setAcceleration(motor.boost ? 1 : 0); } catch (_) {}
    }
  }

  function updateTelemetryUI(motor) {
    const t = motor.telemetry;
    if (!t) return;

    // Push real firing neurons to the 60fps grey-brain overlay
    if (Array.isArray(motor.dots)) {
      for (let i = 0; i < motor.dots.length; i++) {
        const [x, y, kind] = motor.dots[i];
        activeSpikes.push({ x, y, kind, life: 1.0 });
      }
      if (activeSpikes.length > 450) {
        activeSpikes.splice(0, activeSpikes.length - 450);
      }
    }

    if (collapsed) return;

    elRate.textContent = `${t.total_khz} kHz`;
    elMs.textContent = `${t.sim_ms}ms`;
    elSteer.textContent = `${motor.turn_rad >= 0 ? "+" : ""}${motor.turn_rad.toFixed(2)} rad`;

    setBar("sugar", (t.sugar_spikes / 25) * 100, `${t.sugar_spikes}`);
    setBar("dnal", (t.ema_left / 30) * 100, `${t.dna_left}`);
    setBar("dnar", (t.ema_right / 30) * 100, `${t.dna_right}`);
    setBar("mdn", (t.ema_escape / 22) * 100, `${t.mdn_escape}`);
    setBar("p9", (t.p9_spikes / 6) * 100, `${t.p9_spikes}`);

    elBoost.textContent = motor.boost ? "BOOST ON" : "BOOST OFF";
    elBoost.style.color = motor.boost ? "#ef4444" : "#6b7280";

    histFood.push(lastSense.food_richness); histFood.shift();
    histSteer.push(0.5 + (motor.turn_rad / 2.5)); histSteer.shift();
    histThreat.push(Math.max(lastSense.threat_left, lastSense.threat_right)); histThreat.shift();
    renderScope();
  }

  // Main 20 Hz loop
  setInterval(() => {
    const me = getPlayerSnake();
    const alive = isSnakeAlive(me);
    updateLivesLog(me);

    if (!alive || !connected || waitingReply || !ws || ws.readyState !== WebSocket.OPEN) return;
    const sense = extractSensoryState(me);
    if (!sense) return;

    lastSense = sense;
    waitingReply = true;
    ws.send(JSON.stringify({
      type: "sense",
      alive: true,
      autopilot: enabled,
      len: getSnakeLength(me),
      ...sense,
    }));
  }, TICK_MS);
})();
