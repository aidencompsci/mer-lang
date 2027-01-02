// ---------------- portable pyray host wrapper (WebGL / headless) ----------------
//
// The mer stdlib exposes a small portable subset of raylib (pyray).  In the
// browser this wrapper implements that subset on top of WebGL: rectangles and
// circles are white-ish triangles through one shader, text is rendered to an
// offscreen 2D canvas and uploaded as a texture.  In Node (no DOM) it runs in
// a headless mode with no-op drawing so games can be smoke-tested; set
// MER_HEADLESS_FRAMES to choose how many frames to simulate (default 3).

const __mer_pyray_state = {
  canvas: null,
  gl: null,
  width: 0,
  height: 0,
  headless: false,
  headlessFrames: 3,
  frame: 0,
  closeRequested: false,
  drawing: false,
  mouse: { x: 0, y: 0 },
  targetFps: 60,
  frameTime: 1 / 60,
  lastFrameTime: 0,
  fps: 0,
  fpsFrames: 0,
  fpsTime: 0,
  solidProgram: null,
  solidPos: null,
  solidRes: null,
  solidColor: null,
  solidBuffer: null,
  texProgram: null,
  texPos: null,
  texUv: null,
  texRes: null,
  texColor: null,
  texSampler: null,
  texBuffer: null,
  textCache: new Map(),
};

function __mer_pyray_now() {
  if (typeof performance !== "undefined" && performance.now) return performance.now();
  return Date.now();
}

function __mer_pyray_color(r, g, b, a) {
  return { r: r, g: g, b: b, a: a };
}

function __mer_pyray_new_Color(r, g, b, a) {
  return __mer_pyray_color(r, g, b, a);
}

function __mer_pyray_new_Vector2(x, y) {
  return { x: x, y: y };
}

function __mer_pyray_new_Rectangle(x, y, width, height) {
  return { x: x, y: y, width: width, height: height };
}

function __mer_pyray_compile(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(shader);
    gl.deleteShader(shader);
    throw new Error("pyray WebGL shader compile failed: " + log);
  }
  return shader;
}

function __mer_pyray_link(gl, vsSource, fsSource) {
  const vs = __mer_pyray_compile(gl, gl.VERTEX_SHADER, vsSource);
  const fs = __mer_pyray_compile(gl, gl.FRAGMENT_SHADER, fsSource);
  const prog = gl.createProgram();
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    const log = gl.getProgramInfoLog(prog);
    gl.deleteProgram(prog);
    throw new Error("pyray WebGL program link failed: " + log);
  }
  return prog;
}

function __mer_pyray_init_gl(state, gl) {
  const solidVs = `
    attribute vec2 a_pos;
    uniform vec2 u_res;
    void main() {
      float cx = (a_pos.x / u_res.x) * 2.0 - 1.0;
      float cy = 1.0 - (a_pos.y / u_res.y) * 2.0;
      gl_Position = vec4(cx, cy, 0.0, 1.0);
    }`;
  const solidFs = `
    precision mediump float;
    uniform vec4 u_color;
    void main() {
      gl_FragColor = u_color;
    }`;
  const texVs = `
    attribute vec2 a_pos;
    attribute vec2 a_uv;
    uniform vec2 u_res;
    varying vec2 v_uv;
    void main() {
      float cx = (a_pos.x / u_res.x) * 2.0 - 1.0;
      float cy = 1.0 - (a_pos.y / u_res.y) * 2.0;
      gl_Position = vec4(cx, cy, 0.0, 1.0);
      v_uv = a_uv;
    }`;
  const texFs = `
    precision mediump float;
    varying vec2 v_uv;
    uniform sampler2D u_tex;
    uniform vec4 u_color;
    void main() {
      float a = texture2D(u_tex, v_uv).a;
      gl_FragColor = vec4(u_color.rgb, u_color.a * a);
    }`;

  state.solidProgram = __mer_pyray_link(gl, solidVs, solidFs);
  state.solidPos = gl.getAttribLocation(state.solidProgram, "a_pos");
  state.solidRes = gl.getUniformLocation(state.solidProgram, "u_res");
  state.solidColor = gl.getUniformLocation(state.solidProgram, "u_color");
  state.solidBuffer = gl.createBuffer();

  state.texProgram = __mer_pyray_link(gl, texVs, texFs);
  state.texPos = gl.getAttribLocation(state.texProgram, "a_pos");
  state.texUv = gl.getAttribLocation(state.texProgram, "a_uv");
  state.texRes = gl.getUniformLocation(state.texProgram, "u_res");
  state.texColor = gl.getUniformLocation(state.texProgram, "u_color");
  state.texSampler = gl.getUniformLocation(state.texProgram, "u_tex");
  state.texBuffer = gl.createBuffer();

  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  gl.disable(gl.DEPTH_TEST);
}

function __mer_pyray_init_window(width, height, title) {
  const state = __mer_pyray_state;
  state.width = width | 0;
  state.height = height | 0;
  state.frame = 0;
  state.closeRequested = false;
  state.fps = 0;
  state.fpsFrames = 0;
  state.fpsTime = 0;
  state.frameTime = 1 / 60;
  state.lastFrameTime = 0;
  state.textCache = new Map();

  const hasDom = typeof document !== "undefined" && typeof window !== "undefined";
  if (!hasDom) {
    state.headless = true;
    state.canvas = null;
    state.gl = null;
    state.mouse = { x: -1000, y: -1000 };
    let frames = 3;
    if (typeof process !== "undefined" && process.env && process.env.MER_HEADLESS_FRAMES) {
      const parsed = parseInt(process.env.MER_HEADLESS_FRAMES, 10);
      if (Number.isFinite(parsed) && parsed >= 0) frames = parsed;
    }
    state.headlessFrames = frames;
    return;
  }

  state.headless = false;
  if (title !== undefined && title !== null) {
    document.title = String(title);
  }
  const canvas = document.createElement("canvas");
  canvas.width = state.width;
  canvas.height = state.height;
  canvas.style.display = "block";
  canvas.style.background = "#000";
  document.body.appendChild(canvas);
  state.canvas = canvas;

  let gl = canvas.getContext("webgl", { antialias: true, alpha: false });
  if (!gl) gl = canvas.getContext("experimental-webgl", { antialias: true, alpha: false });
  if (!gl) {
    throw new Error("pyray WebGL wrapper: WebGL is not available");
  }
  state.gl = gl;
  state.mouse = { x: -1000, y: -1000 };
  __mer_pyray_init_gl(state, gl);

  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") state.closeRequested = true;
  });
  const updateMouse = (ev) => {
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    state.mouse = {
      x: ((ev.clientX - rect.left) * canvas.width) / rect.width,
      y: ((ev.clientY - rect.top) * canvas.height) / rect.height,
    };
  };
  window.addEventListener("mousemove", updateMouse);
  window.addEventListener("pointermove", updateMouse);
}

function __mer_pyray_set_target_fps(fps) {
  __mer_pyray_state.targetFps = fps;
}

function __mer_pyray_window_should_close() {
  const state = __mer_pyray_state;
  if (state.headless) return state.frame >= state.headlessFrames;
  return state.closeRequested;
}

function __mer_pyray_begin_drawing() {
  const state = __mer_pyray_state;
  state.drawing = true;
  if (state.gl) {
    state.gl.viewport(0, 0, state.width, state.height);
  }
}

function __mer_pyray_end_drawing() {
  const state = __mer_pyray_state;
  const now = __mer_pyray_now();
  if (state.lastFrameTime > 0) {
    state.frameTime = Math.max(0, (now - state.lastFrameTime) / 1000);
  } else {
    state.frameTime = 1 / 60;
  }
  state.lastFrameTime = now;
  state.frame++;
  if (state.gl) state.gl.flush();
  state.drawing = false;
}

function __mer_pyray_clear_background(color) {
  const state = __mer_pyray_state;
  const gl = state.gl;
  if (!gl) return;
  gl.clearColor(color.r / 255, color.g / 255, color.b / 255, color.a / 255);
  gl.clear(gl.COLOR_BUFFER_BIT);
}

function __mer_pyray_draw_solid(verts, color) {
  const state = __mer_pyray_state;
  const gl = state.gl;
  if (!gl) return;
  gl.useProgram(state.solidProgram);
  gl.uniform2f(state.solidRes, state.width, state.height);
  gl.uniform4f(state.solidColor, color.r / 255, color.g / 255, color.b / 255, color.a / 255);
  gl.bindBuffer(gl.ARRAY_BUFFER, state.solidBuffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.DYNAMIC_DRAW);
  gl.enableVertexAttribArray(state.solidPos);
  gl.vertexAttribPointer(state.solidPos, 2, gl.FLOAT, false, 0, 0);
  gl.drawArrays(gl.TRIANGLES, 0, verts.length / 2);
}

function __mer_pyray_draw_rectangle_v(pos, size, color) {
  if (!__mer_pyray_state.gl) return;
  const x = pos.x;
  const y = pos.y;
  const w = size.x;
  const h = size.y;
  __mer_pyray_draw_solid(
    [
      x, y, x + w, y, x, y + h,
      x + w, y, x + w, y + h, x, y + h,
    ],
    color,
  );
}

function __mer_pyray_draw_circle(cx, cy, radius, color) {
  if (!__mer_pyray_state.gl) return;
  const segments = 40;
  const verts = [];
  for (let i = 0; i < segments; i++) {
    const a0 = (i / segments) * Math.PI * 2;
    const a1 = ((i + 1) / segments) * Math.PI * 2;
    verts.push(cx, cy);
    verts.push(cx + Math.cos(a0) * radius, cy + Math.sin(a0) * radius);
    verts.push(cx + Math.cos(a1) * radius, cy + Math.sin(a1) * radius);
  }
  __mer_pyray_draw_solid(verts, color);
}

function __mer_pyray_text_texture(text, fontSize) {
  const state = __mer_pyray_state;
  const gl = state.gl;
  const key = String(text) + "\u0000" + String(fontSize);
  const cached = state.textCache.get(key);
  if (cached !== undefined) return cached;

  const offscreen = document.createElement("canvas");
  let ctx = offscreen.getContext("2d");
  const font = Math.max(1, fontSize | 0) + "px monospace";
  ctx.font = font;
  const metrics = ctx.measureText(String(text));
  offscreen.width = Math.max(1, Math.ceil(metrics.width) + 2);
  offscreen.height = Math.max(1, Math.ceil(fontSize * 1.25) + 2);
  ctx = offscreen.getContext("2d");
  ctx.font = font;
  ctx.textBaseline = "top";
  ctx.fillStyle = "#ffffff";
  ctx.fillText(String(text), 1, 1);

  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, offscreen);

  const entry = { tex: tex, w: offscreen.width, h: offscreen.height };
  if (state.textCache.size > 256) {
    for (const old of state.textCache.values()) gl.deleteTexture(old.tex);
    state.textCache.clear();
  }
  state.textCache.set(key, entry);
  return entry;
}

function __mer_pyray_draw_text(text, x, y, fontSize, color) {
  const state = __mer_pyray_state;
  const gl = state.gl;
  if (!gl) return;
  const t = __mer_pyray_text_texture(text, fontSize);
  const x0 = x;
  const y0 = y;
  const x1 = x + t.w;
  const y1 = y + t.h;
  const verts = new Float32Array([
    x0, y0, 0, 0,
    x1, y0, 1, 0,
    x0, y1, 0, 1,
    x1, y0, 1, 0,
    x1, y1, 1, 1,
    x0, y1, 0, 1,
  ]);
  gl.useProgram(state.texProgram);
  gl.uniform2f(state.texRes, state.width, state.height);
  gl.uniform4f(state.texColor, color.r / 255, color.g / 255, color.b / 255, color.a / 255);
  gl.activeTexture(gl.TEXTURE0);
  gl.bindTexture(gl.TEXTURE_2D, t.tex);
  gl.uniform1i(state.texSampler, 0);
  gl.bindBuffer(gl.ARRAY_BUFFER, state.texBuffer);
  gl.bufferData(gl.ARRAY_BUFFER, verts, gl.DYNAMIC_DRAW);
  gl.enableVertexAttribArray(state.texPos);
  gl.enableVertexAttribArray(state.texUv);
  gl.vertexAttribPointer(state.texPos, 2, gl.FLOAT, false, 16, 0);
  gl.vertexAttribPointer(state.texUv, 2, gl.FLOAT, false, 16, 8);
  gl.drawArrays(gl.TRIANGLES, 0, 6);
}

function __mer_pyray_draw_fps(x, y) {
  const state = __mer_pyray_state;
  state.fpsFrames++;
  state.fpsTime += state.frameTime;
  if (state.fpsTime >= 0.5) {
    state.fps = Math.round(state.fpsFrames / state.fpsTime);
    state.fpsFrames = 0;
    state.fpsTime = 0;
  }
  __mer_pyray_draw_text(String(state.fps) + " FPS", x, y, 20, { r: 0, g: 228, b: 48, a: 255 });
}

function __mer_pyray_get_screen_width() {
  return __mer_pyray_state.width;
}

function __mer_pyray_get_screen_height() {
  return __mer_pyray_state.height;
}

function __mer_pyray_get_frame_time() {
  return __mer_pyray_state.frameTime;
}

function __mer_pyray_get_mouse_position() {
  const m = __mer_pyray_state.mouse;
  return { x: m.x, y: m.y };
}

function __mer_pyray_check_collision_point_rec(point, rec) {
  return (
    point.x >= rec.x &&
    point.x < rec.x + rec.width &&
    point.y >= rec.y &&
    point.y < rec.y + rec.height
  );
}

function __mer_pyray_close_window() {
  const state = __mer_pyray_state;
  state.closeRequested = true;
  if (state.gl) {
    state.gl.flush();
  }
}

function __mer_pyray_yield() {
  const state = __mer_pyray_state;
  if (state.headless) {
    return new Promise((resolve) => setTimeout(resolve, 0));
  }
  if (typeof requestAnimationFrame === "function") {
    return new Promise((resolve) => requestAnimationFrame(() => resolve()));
  }
  return new Promise((resolve) => setTimeout(resolve, 16));
}
