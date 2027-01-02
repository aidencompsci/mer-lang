// ---------------- mer runtime (generated) ----------------
const __mer_out = (typeof process !== "undefined" && process.stdout)
  ? (s) => process.stdout.write(s)
  : (s) => console.log(s.endsWith("\n") ? s.slice(0, -1) : s);

function __mer_makeErr(e) { return { __merErr: true, error: e }; }
function __mer_isErr(v) { return v !== null && typeof v === "object" && v.__merErr === true; }

function __mer_truthy(v) {
  if (v === undefined || v === null) return false;
  const t = typeof v;
  if (t === "boolean") return v;
  if (t === "number") return v !== 0;
  if (t === "bigint") return v !== 0n;
  if (t === "string") return v.length !== 0;
  if (Array.isArray(v)) return v.length !== 0;
  if (v instanceof Map || v instanceof Set) return v.size !== 0;
  return true;
}

function __mer_floatRepr(v) {
  if (Number.isNaN(v)) return "NaN";
  if (v === Infinity) return "inf";
  if (v === -Infinity) return "-inf";
  if (Object.is(v, -0)) return "-0.0";
  {
    const s = String(v);
    if (Number.isInteger(v) && !s.includes("e")) return s + ".0";
    return s;
  }
}

function __mer_quote(s) {
  const bs = String.fromCharCode(92);
  const sq = String.fromCharCode(39);
  let out = sq;
  for (const ch of s) {
    if (ch === bs) out += bs + bs;
    else if (ch === sq) out += bs + sq;
    else if (ch === "\n") out += bs + "n";
    else if (ch === "\r") out += bs + "r";
    else if (ch === "\t") out += bs + "t";
    else out += ch;
  }
  return out + sq;
}

function __mer_repr(v) {
  if (v === undefined || v === null) return "None";
  const t = typeof v;
  if (t === "boolean") return v ? "True" : "False";
  if (t === "bigint") return v.toString();
  if (t === "number") return __mer_floatRepr(v);
  if (t === "string") return __mer_quote(v);
  if (t === "function") return "<fn>";
  if (__mer_isErr(v)) return "err(" + __mer_repr(v.error) + ")";
  if (Array.isArray(v)) return "[" + v.map(__mer_repr).join(", ") + "]";
  if (v instanceof Map) {
    const parts = [];
    for (const [k, val] of v.entries()) parts.push(__mer_repr(k) + ": " + __mer_repr(val));
    return "{" + parts.join(", ") + "}";
  }
  if (v instanceof Set) {
    if (v.size === 0) return "set()";
    const parts = [];
    for (const val of v.values()) parts.push(__mer_repr(val));
    return "{" + parts.join(", ") + "}";
  }
  if (v instanceof __MerTag) {
    const parts = Object.keys(v.fields).map((k) => k + "=" + __mer_repr(v.fields[k]));
    return v.variantName + "(" + parts.join(", ") + ")";
  }
  if (typeof v.__mer_repr === "function") return v.__mer_repr();
  return String(v);
}

function __mer_top(v) {
  if (v === undefined || v === null) return "None";
  if (typeof v === "string") return v;
  if (__mer_isErr(v)) return "err(" + __mer_repr(v.error) + ")";
  return __mer_repr(v);
}

function __mer_print(...args) {
  __mer_out(args.map(__mer_top).join(" ") + "\n");
}

function __mer_intNames(d) {
  return d === "i8" || d === "i16" || d === "i32" || d === "i64" ||
         d === "u8" || d === "u16" || d === "u32" || d === "u64";
}
function __mer_floatNames(d) { return d === "f32" || d === "f64"; }

function __mer_fmt_any(v, top) {
  if (v === undefined || v === null) return "None";
  const t = typeof v;
  if (t === "boolean") return v ? "True" : "False";
  if (t === "bigint") return v.toString();
  if (t === "number") return Number.isInteger(v) ? String(v) : __mer_floatRepr(v);
  if (t === "string") return top ? v : __mer_quote(v);
  if (t === "function") return "<fn>";
  if (__mer_isErr(v)) return "err(" + __mer_fmt_any(v.error, false) + ")";
  if (Array.isArray(v)) {
    const parts = [];
    for (const x of v) parts.push(__mer_fmt_any(x, false));
    return "[" + parts.join(", ") + "]";
  }
  if (v instanceof Map) {
    const parts = [];
    for (const [k, val] of v.entries()) parts.push(__mer_fmt_any(k, false) + ": " + __mer_fmt_any(val, false));
    return "{" + parts.join(", ") + "}";
  }
  if (v instanceof Set) {
    if (v.size === 0) return "set()";
    const parts = [];
    for (const val of v.values()) parts.push(__mer_fmt_any(val, false));
    return "{" + parts.join(", ") + "}";
  }
  if (v instanceof __MerTag) {
    const parts = Object.keys(v.fields).map((k) => k + "=" + __mer_fmt_any(v.fields[k], false));
    return v.variantName + "(" + parts.join(", ") + ")";
  }
  if (typeof v.__mer_repr === "function") return v.__mer_repr();
  return String(v);
}

function __mer_fmt(v, d, top) {
  if (d === "any") return __mer_fmt_any(v, top);
  if (d === "unit") return "None";
  if (typeof d === "string") {
    if (d === "bool") return v ? "True" : "False";
    if (d === "string") return top ? v : __mer_quote(v);
    if (__mer_intNames(d)) {
      if (v === undefined || v === null) return "None";
      return typeof v === "bigint" ? v.toString() : String(v);
    }
    if (__mer_floatNames(d)) {
      if (v === undefined || v === null) return "None";
      return __mer_floatRepr(v);
    }
    return __mer_fmt_any(v, top);
  }
  if (Array.isArray(d)) {
    const kind = d[0];
    if (kind === "list" || kind === "tuple") {
      if (v === undefined || v === null) return "None";
      if (kind === "list") {
        const ed = d[1];
        const parts = [];
        for (const x of v) parts.push(__mer_fmt(x, ed, false));
        return "[" + parts.join(", ") + "]";
      }
      const eds = d[1];
      const parts = [];
      for (let i = 0; i < v.length; i++) parts.push(__mer_fmt(v[i], eds[i] || "any", false));
      return "(" + parts.join(", ") + ")";
    }
    if (kind === "set") {
      if (v.size === 0) return "set()";
      const ed = d[1];
      const parts = [];
      for (const x of v.values()) parts.push(__mer_fmt(x, ed, false));
      return "{" + parts.join(", ") + "}";
    }
    if (kind === "map") {
      const kd = d[1], vd = d[2];
      const parts = [];
      for (const [k, val] of v.entries()) parts.push(__mer_fmt(k, kd, false) + ": " + __mer_fmt(val, vd, false));
      return "{" + parts.join(", ") + "}";
    }
    if (kind === "maybe") {
      if (v === undefined || v === null) return "None";
      if (__mer_isErr(v)) return "err(" + __mer_fmt(v.error, d[2] || "any", false) + ")";
      return __mer_fmt(v, d[1], top);
    }
    if (kind === "struct") {
      if (typeof v.__mer_repr === "function") return v.__mer_repr();
      return __mer_fmt_any(v, top);
    }
    if (kind === "tag") return __mer_fmt_any(v, top);
  }
  return __mer_fmt_any(v, top);
}

function __mer_print_typed(vals, descs) {
  const parts = [];
  for (let i = 0; i < vals.length; i++) parts.push(__mer_fmt(vals[i], descs[i], true));
  __mer_out(parts.join(" ") + "\n");
}

class __MerTag {
  constructor(tag, variantIndex, variantName, fields) {
    this.tag = tag;
    this.variantIndex = variantIndex;
    this.variantName = variantName;
    this.fields = fields;
  }
}

function __mer_copy(v) {
  if (v === undefined || v === null || typeof v !== "object") return v;
  if (Array.isArray(v) || v instanceof Map || v instanceof Set) return v;
  if (v.__merErr) return v;
  if (v instanceof __MerTag) {
    const fields = {};
    for (const k of Object.keys(v.fields)) fields[k] = __mer_copy(v.fields[k]);
    return new __MerTag(v.tag, v.variantIndex, v.variantName, fields);
  }
  const proto = Object.getPrototypeOf(v);
  if (proto && proto.__merFields) {
    const o = Object.create(proto);
    for (const f of proto.__merFields) o[f] = __mer_copy(v[f]);
    return o;
  }
  return v;
}

function __mer_eq(a, b) {
  const active = new Map();
  function hasPair(ka, kb) {
    const s = active.get(ka);
    return s !== undefined && s.has(kb);
  }
  function addPair(ka, kb) {
    let s = active.get(ka);
    if (s === undefined) { s = new Set(); active.set(ka, s); }
    s.add(kb);
  }
  function delPair(ka, kb) {
    const s = active.get(ka);
    if (s !== undefined) s.delete(kb);
  }
  function rec(x, y) {
    if (x === y) return true;
    if (typeof x === "number" || typeof y === "number") return x === y;
    if (typeof x !== "object" || typeof y !== "object" || x === null || y === null) return false;
    if (Array.isArray(x) && Array.isArray(y)) {
      if (x.length !== y.length) return false;
      if (hasPair(x, y)) throw new Error("runtime error: cyclic equality comparison");
      addPair(x, y);
      for (let i = 0; i < x.length; i++) if (!rec(x[i], y[i])) { delPair(x, y); return false; }
      delPair(x, y);
      return true;
    }
    if (x instanceof Map && y instanceof Map) {
      if (x.size !== y.size) return false;
      if (hasPair(x, y)) throw new Error("runtime error: cyclic equality comparison");
      addPair(x, y);
      for (const [k, v] of x.entries()) {
        if (!y.has(k) || !rec(v, y.get(k))) { delPair(x, y); return false; }
      }
      delPair(x, y);
      return true;
    }
    if (x instanceof Set && y instanceof Set) {
      if (x.size !== y.size) return false;
      if (hasPair(x, y)) throw new Error("runtime error: cyclic equality comparison");
      addPair(x, y);
      for (const v of x.values()) if (!y.has(v)) { delPair(x, y); return false; }
      delPair(x, y);
      return true;
    }
    if (__mer_isErr(x) || __mer_isErr(y)) {
      if (!(__mer_isErr(x) && __mer_isErr(y))) return false;
      return rec(x.error, y.error);
    }
    if (x instanceof __MerTag && y instanceof __MerTag) {
      if (x.tag !== y.tag || x.variantIndex !== y.variantIndex) return false;
      const kx = Object.keys(x.fields), ky = Object.keys(y.fields);
      if (kx.length !== ky.length) return false;
      if (hasPair(x, y)) throw new Error("runtime error: cyclic equality comparison");
      addPair(x, y);
      for (const k of kx) if (!rec(x.fields[k], y.fields[k])) { delPair(x, y); return false; }
      delPair(x, y);
      return true;
    }
    const px = Object.getPrototypeOf(x);
    const py = Object.getPrototypeOf(y);
    if (px && px.__merFields && py && py.__merFields) {
      if (px !== py) return false;
      if (hasPair(x, y)) throw new Error("runtime error: cyclic equality comparison");
      addPair(x, y);
      for (const f of px.__merFields) if (!rec(x[f], y[f])) { delPair(x, y); return false; }
      delPair(x, y);
      return true;
    }
    return false;
  }
  return rec(a, b);
}

function __mer_str_cmp(a, b) {
  const ca = Array.from(a), cb = Array.from(b);
  const n = Math.min(ca.length, cb.length);
  for (let i = 0; i < n; i++) {
    const xa = ca[i].codePointAt(0), xb = cb[i].codePointAt(0);
    if (xa < xb) return -1;
    if (xa > xb) return 1;
  }
  return ca.length === cb.length ? 0 : (ca.length < cb.length ? -1 : 1);
}

function __mer_norm_int(x) {
  if (typeof x === "bigint") return Number(x);
  const t = Math.trunc(x);
  return Number.isNaN(t) ? 0 : t;
}
function __mer_cast_i8(x) { return (__mer_norm_int(x) << 24) >> 24; }
function __mer_cast_i16(x) { return (__mer_norm_int(x) << 16) >> 16; }
function __mer_cast_i32(x) { return __mer_norm_int(x) | 0; }
function __mer_cast_u8(x) { return __mer_norm_int(x) & 0xff; }
function __mer_cast_u16(x) { return __mer_norm_int(x) & 0xffff; }
function __mer_cast_u32(x) { return __mer_norm_int(x) >>> 0; }
function __mer_cast_i64(x) {
  if (typeof x === "bigint") return BigInt.asIntN(64, x);
  const t = Math.trunc(x);
  if (!Number.isFinite(t)) return 0n;
  return BigInt.asIntN(64, BigInt(t === 0 ? 0 : t));
}
function __mer_cast_u64(x) {
  if (typeof x === "bigint") return BigInt.asUintN(64, x);
  const t = Math.trunc(x);
  if (!Number.isFinite(t)) return 0n;
  return BigInt.asUintN(64, BigInt(t === 0 ? 0 : t));
}

function __mer_idiv(a, b) { if (b === 0) return 0; return Math.trunc(a / b); }
function __mer_idiv_big(a, b) { if (b === 0n) return 0n; return a / b; }
function __mer_mod(a, b) {
  if (b === 0) return 0;
  return a - Math.floor(a / b) * b;
}
function __mer_mod_big(a, b) {
  if (b === 0n) return 0n;
  const r = a % b;
  if (r !== 0n && ((r < 0n) !== (b < 0n))) return r + b;
  return r;
}
function __mer_tmod(a, b) { if (b === 0) return 0; return a % b; }
function __mer_tmod_big(a, b) { if (b === 0n) return 0n; return a % b; }
function __mer_trunc_div(a, b) { if (b === 0) return 0; return Math.trunc(a / b); }

function __mer_iter(v) {
  if (typeof v === "string") return Array.from(v);
  if (v instanceof Map) return Array.from(v.keys());
  if (v instanceof Set) return Array.from(v.values());
  return v;
}

function __mer_len(v) {
  if (typeof v === "string") return Array.from(v).length;
  if (Array.isArray(v)) return v.length;
  if (v instanceof Map || v instanceof Set) return v.size;
  return 0;
}

function __mer_range(...args) {
  let start = 0, end = 0, step = 1;
  if (args.length === 1) { end = args[0]; }
  else if (args.length === 2) { start = args[0]; end = args[1]; }
  else if (args.length === 3) { start = args[0]; end = args[1]; step = args[2]; }
  const out = [];
  if (step > 0) for (let i = start; i < end; i += step) out.push(i);
  else if (step < 0) for (let i = start; i > end; i += step) out.push(i);
  return out;
}

function __mer_abs(v) { return typeof v === "bigint" ? (v < 0n ? -v : v) : Math.abs(v); }
function __mer_min(...args) {
  let vals = args;
  if (args.length === 1 && Array.isArray(args[0])) vals = args[0];
  if (vals.length === 0) return undefined;
  let best = vals[0];
  for (let i = 1; i < vals.length; i++) {
    const c = (typeof best === "string") ? __mer_str_cmp(vals[i], best) : (vals[i] < best ? -1 : 1);
    if (c < 0) best = vals[i];
  }
  return best;
}
function __mer_max(...args) {
  let vals = args;
  if (args.length === 1 && Array.isArray(args[0])) vals = args[0];
  if (vals.length === 0) return undefined;
  let best = vals[0];
  for (let i = 1; i < vals.length; i++) {
    const c = (typeof best === "string") ? __mer_str_cmp(vals[i], best) : (vals[i] < best ? -1 : 1);
    if (c > 0) best = vals[i];
  }
  return best;
}
function __mer_to_string(v) {
  if (typeof v === "string") return v;
  if (typeof v === "boolean") return v ? "True" : "False";
  if (typeof v === "number") return __mer_floatRepr(v);
  if (typeof v === "bigint") return v.toString();
  if (v === undefined || v === null) return "None";
  return __mer_repr(v);
}
function __mer_to_int(v) {
  if (typeof v === "bigint") return Number(BigInt.asIntN(32, v));
  if (typeof v === "number") return __mer_cast_i32(v);
  if (typeof v === "boolean") return v ? 1 : 0;
  if (typeof v === "string") {
    const n = parseInt(v.trim(), 10);
    return Number.isNaN(n) ? 0 : (n | 0);
  }
  return 0;
}
function __mer_to_float(v) {
  if (typeof v === "number") return v;
  if (typeof v === "bigint") return Number(v);
  if (typeof v === "boolean") return v ? 1 : 0;
  if (typeof v === "string") { const n = parseFloat(v.trim()); return Number.isNaN(n) ? 0 : n; }
  return 0;
}
function __mer_to_bool(v) { return __mer_truthy(v); }
function __mer_ord(s) { const a = Array.from(s); return a.length === 0 ? 0 : a[0].codePointAt(0); }
function __mer_chr(n) { return String.fromCodePoint(n); }
function __mer_sum(v) {
  if (Array.isArray(v)) {
    let acc = 0;
    for (const x of v) acc = (typeof acc === "bigint" || typeof x === "bigint") ? (BigInt(acc) + BigInt(x)) : (acc + x);
    return acc;
  }
  return 0;
}
function __mer_all(v) {
  for (const x of __mer_iter(v)) if (!__mer_truthy(x)) return false;
  return true;
}
function __mer_any(v) {
  for (const x of __mer_iter(v)) if (__mer_truthy(x)) return true;
  return false;
}
function __mer_sorted(v) {
  const arr = Array.from(__mer_iter(v));
  arr.sort((a, b) => {
    if (typeof a === "string" && typeof b === "string") return __mer_str_cmp(a, b);
    if (typeof a === "bigint" || typeof b === "bigint") return (BigInt(a) < BigInt(b)) ? -1 : (BigInt(a) > BigInt(b) ? 1 : 0);
    return a < b ? -1 : (a > b ? 1 : 0);
  });
  return arr;
}
function __mer_to_list(v) { return Array.from(__mer_iter(v)); }
function __mer_to_set(v) { return new Set(Array.from(__mer_iter(v))); }

// lists
function __mer_list_len(l) { return l.length; }
function __mer_list_push(l, v) { l.push(v); }
function __mer_list_pop(l) { return l.length === 0 ? undefined : l.pop(); }
function __mer_list_insert(l, i, v) {
  if (i < 0) i = 0;
  if (i > l.length) i = l.length;
  l.splice(i, 0, v);
}
function __mer_list_remove_at(l, i) {
  if (i < 0 || i >= l.length) return undefined;
  return l.splice(i, 1)[0];
}
function __mer_list_contains(l, v) { return l.some((x) => __mer_eq(x, v)); }
function __mer_list_index_of(l, v) {
  for (let i = 0; i < l.length; i++) if (__mer_eq(l[i], v)) return i;
  return undefined;
}
function __mer_list_slice(l, start, end) {
  let s = start === undefined ? 0 : start;
  let e = end === undefined ? l.length : end;
  if (s === null || s === undefined) s = 0;
  if (e === null || e === undefined) e = l.length;
  if (s < 0) s = 0;
  if (e < 0) e = 0;
  if (s > l.length) s = l.length;
  if (e > l.length) e = l.length;
  if (e < s) e = s;
  return l.slice(s, e);
}
function __mer_list_concat(a, b) { return a.concat(b); }
function __mer_list_reverse(l) { l.reverse(); }
function __mer_list_sort(l) {
  l.sort((a, b) => {
    if (typeof a === "string" && typeof b === "string") return __mer_str_cmp(a, b);
    if (typeof a === "bigint" || typeof b === "bigint") return (BigInt(a) < BigInt(b)) ? -1 : (BigInt(a) > BigInt(b) ? 1 : 0);
    return a < b ? -1 : (a > b ? 1 : 0);
  });
}
function __mer_list_clear(l) { l.length = 0; }
function __mer_list_map(l, f) {
  const out = [];
  for (let i = 0; i < l.length; i++) out.push(f(l[i]));
  return out;
}
function __mer_list_filter(l, f) {
  const out = [];
  for (let i = 0; i < l.length; i++) if (__mer_truthy(f(l[i]))) out.push(l[i]);
  return out;
}
function __mer_list_reduce(l, init, f) {
  let acc = init;
  for (let i = 0; i < l.length; i++) acc = f(acc, l[i]);
  return acc;
}
function __mer_list_reduce1(l, f) {
  if (l.length === 0) return undefined;
  let acc = l[0];
  for (let i = 1; i < l.length; i++) acc = f(acc, l[i]);
  return acc;
}
function __mer_list_find(l, f) {
  for (let i = 0; i < l.length; i++) if (__mer_truthy(f(l[i]))) return l[i];
  return undefined;
}
function __mer_list_any(l, f) {
  for (let i = 0; i < l.length; i++) if (__mer_truthy(f(l[i]))) return true;
  return false;
}
function __mer_list_all(l, f) {
  for (let i = 0; i < l.length; i++) if (!__mer_truthy(f(l[i]))) return false;
  return true;
}
function __mer_list_join(l, sep) {
  return l.map((x) => (typeof x === "string" ? x : __mer_to_string(x))).join(sep);
}
function __mer_list_index_unchecked(l, i) {
  if (i < 0 || i >= l.length) return undefined;
  return l[i];
}

// maps
function __mer_map_len(m) { return m.size; }
function __mer_map_get(m, k) { return m.has(k) ? m.get(k) : undefined; }
function __mer_map_set(m, k, v) { m.set(k, v); }
function __mer_map_has(m, k) { return m.has(k); }
function __mer_map_delete(m, k) { return m.delete(k); }
function __mer_map_keys(m) { return Array.from(m.keys()); }
function __mer_map_values(m) { return Array.from(m.values()); }
function __mer_map_entries(m) { return Array.from(m.entries()).map(([k, v]) => [k, v]); }
function __mer_map_clear(m) { m.clear(); }

// sets
function __mer_set_len(s) { return s.size; }
function __mer_set_add(s, v) { s.add(v); }
function __mer_set_remove(s, v) { return s.delete(v); }
function __mer_set_has(s, v) { return s.has(v); }
function __mer_set_clear(s) { s.clear(); }
function __mer_set_union(a, b) { return new Set([...a, ...b]); }
function __mer_set_intersection(a, b) {
  const out = new Set();
  for (const x of a) if (b.has(x)) out.add(x);
  return out;
}
function __mer_set_difference(a, b) {
  const out = new Set();
  for (const x of a) if (!b.has(x)) out.add(x);
  return out;
}

// strings (all indices are code points)
function __mer_string_len(s) { return Array.from(s).length; }
function __mer_string_contains(s, sub) { return s.includes(sub); }
function __mer_string_starts_with(s, sub) { return s.startsWith(sub); }
function __mer_string_ends_with(s, sub) { return s.endsWith(sub); }
function __mer_string_index_of(s, sub) {
  const idx = s.indexOf(sub);
  if (idx < 0) return undefined;
  return Array.from(s.slice(0, idx)).length;
}
function __mer_string_split(s, sep) { return s.split(sep); }
function __mer_string_replace(s, old, rep) { return s.split(old).join(rep); }
function __mer_string_trim(s) { return s.trim(); }
function __mer_string_upper(s) { return s.toUpperCase(); }
function __mer_string_lower(s) { return s.toLowerCase(); }
function __mer_string_repeat(s, n) { return n <= 0 ? "" : s.repeat(n); }
function __mer_string_chars(s) { return Array.from(s); }


// ---------------- host: random ----------------
function __mer_random_float() {
  return Math.random();
}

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

// ---------------- user structs ----------------
class C_Game {
  constructor(p0, p1, p2, p3) {
    this["boxes"] = p0;
    this["difficulty"] = p1;
    this["points"] = p2;
    this["lives"] = p3;
  }
  __mer_repr() { return "Game(" + "boxes=" + __mer_fmt(this["boxes"], ["list", ["struct", C_Box]], false) + ", " + "difficulty=" + __mer_fmt(this["difficulty"], ["struct", C_Difficulty], false) + ", " + "points=" + __mer_fmt(this["points"], "i32", false) + ", " + "lives=" + __mer_fmt(this["lives"], ["struct", C_Lives], false) + ")"; }
}
C_Game.prototype.__merFields = ["boxes", "difficulty", "points", "lives"];

class C_Difficulty {
  constructor(p0, p1, p2, p3, p4, p5) {
    this["spawn_attempts"] = p0;
    this["spawn_rate"] = p1;
    this["growth_rate"] = p2;
    this["start_size"] = p3;
    this["max_size"] = p4;
    this["box_limit"] = p5;
  }
  __mer_repr() { return "Difficulty(" + "spawn_attempts=" + __mer_fmt(this["spawn_attempts"], "i32", false) + ", " + "spawn_rate=" + __mer_fmt(this["spawn_rate"], "f64", false) + ", " + "growth_rate=" + __mer_fmt(this["growth_rate"], "f64", false) + ", " + "start_size=" + __mer_fmt(this["start_size"], "f64", false) + ", " + "max_size=" + __mer_fmt(this["max_size"], "f64", false) + ", " + "box_limit=" + __mer_fmt(this["box_limit"], "i32", false) + ")"; }
}
C_Difficulty.prototype.__merFields = ["spawn_attempts", "spawn_rate", "growth_rate", "start_size", "max_size", "box_limit"];

class C_Box {
  constructor(p0, p1, p2, p3) {
    this["color"] = p0;
    this["center"] = p1;
    this["lifetime"] = p2;
    this["alive"] = p3;
  }
  __mer_repr() { return "Box(" + "color=" + __mer_fmt(this["color"], "any", false) + ", " + "center=" + __mer_fmt(this["center"], "any", false) + ", " + "lifetime=" + __mer_fmt(this["lifetime"], "f64", false) + ", " + "alive=" + __mer_fmt(this["alive"], "bool", false) + ")"; }
}
C_Box.prototype.__merFields = ["color", "center", "lifetime", "alive"];

class C_Lives {
  constructor(p0, p1) {
    this["current"] = p0;
    this["total"] = p1;
  }
  __mer_repr() { return "Lives(" + "current=" + __mer_fmt(this["current"], "i32", false) + ", " + "total=" + __mer_fmt(this["total"], "i32", false) + ")"; }
}
C_Lives.prototype.__merFields = ["current", "total"];


// ---------------- user functions ----------------
function fn_Difficulty__normal() {
  return __mer_copy(new C_Difficulty(1, 0.01, 3.0, 5.0, 100.0, 50));
}

function fn_init() {
  return __mer_copy(new C_Game([], __mer_copy(fn_Difficulty__normal()), 0, __mer_copy(new C_Lives(3, 3))));
}

function fn_get_box_size(v_start_size, v_max_size, v_lifetime, v_growth_rate) {
  return __mer_min((v_start_size * (v_lifetime * v_growth_rate)), v_max_size);
}

function fn_Box__get_position(v_self, v_size) {
  return __mer_pyray_new_Vector2((((v_self)["center"])["x"] - (v_size / 2.0)), (((v_self)["center"])["y"] - (v_size / 2.0)));
}

function fn_get_points(v_start_size, v_max_size, v_lifetime, v_growth_rate) {
  let v___t10 = fn_get_box_size(v_start_size, v_max_size, v_lifetime, v_growth_rate);
  return ((v___t10 / v_max_size) * 100.0);
}

function fn_Box__random(v_color) {
  let v___t15 = __mer_random_float();
  let v___t16 = __mer_pyray_get_screen_width();
  let v___t17 = __mer_random_float();
  let v___t18 = __mer_pyray_get_screen_height();
  return __mer_copy(new C_Box(v_color, __mer_pyray_new_Vector2((v___t15 * v___t16), (v___t17 * v___t18)), 0.0, true));
}

function fn_Game__update(v_self) {
  let v___t3 = __mer_pyray_get_frame_time();
  let v_dt = v___t3;
  let v___t4 = __mer_pyray_get_mouse_position();
  let v_mouse = v___t4;
  let v___t5 = __mer_list_slice((v_self)["boxes"], 0, 0);
  let v_survivors = v___t5;
  for (const __js_t1 of __mer_iter((v_self)["boxes"])) {
    let v_box = __mer_copy(__js_t1);
    (v_box)["lifetime"] = ((v_box)["lifetime"] + v_dt);
    let v___t6 = fn_get_box_size(((v_self)["difficulty"])["start_size"], ((v_self)["difficulty"])["max_size"], (v_box)["lifetime"], ((v_self)["difficulty"])["growth_rate"]);
    let v_box_size = v___t6;
    let v___t7 = fn_Box__get_position(v_box, v_box_size);
    let v_box_pos = v___t7;
    let v___t8 = __mer_pyray_new_Rectangle((v_box_pos)["x"], (v_box_pos)["y"], v_box_size, v_box_size);
    let v___t9 = __mer_pyray_check_collision_point_rec(v_mouse, v___t8);
    let v_collision = v___t9;
    if ((v_collision)) {
      (v_box)["alive"] = false;
      let v___t11 = fn_get_points(((v_self)["difficulty"])["start_size"], ((v_self)["difficulty"])["max_size"], (v_box)["lifetime"], ((v_self)["difficulty"])["growth_rate"]);
      (v_self)["points"] = ((((v_self)["points"] + __mer_cast_i32(v___t11))) | 0);
    }
    if (((v_box_size >= ((v_self)["difficulty"])["max_size"]))) {
      ((v_self)["lives"])["current"] = (((((v_self)["lives"])["current"] - 1)) | 0);
      (v_box)["alive"] = false;
    }
    if (((v_box)["alive"])) {
      __mer_list_push(v_survivors, __mer_copy(v_box));
    }
  }
  (v_self)["boxes"] = v_survivors;
  let v___t12 = __mer_len((v_self)["boxes"]);
  if (((v___t12 < ((v_self)["difficulty"])["box_limit"]))) {
    let v___t13 = __mer_range(0, (((((v_self)["difficulty"])["spawn_attempts"] + 1)) | 0));
    for (const __js_t2 of __mer_iter(v___t13)) {
      let v___t14 = __mer_random_float();
      let v_spawn_attempt = v___t14;
      if (((v_spawn_attempt < ((v_self)["difficulty"])["spawn_rate"]))) {
        let v___t19 = fn_Box__random(__mer_pyray_color(200, 122, 255, 255));
        __mer_list_insert((v_self)["boxes"], 0, __mer_copy(v___t19));
      }
    }
  }
  return undefined;
}

function fn_Game__draw(v_self) {
  __mer_pyray_clear_background(__mer_pyray_color(245, 245, 245, 255));
  for (const __js_t3 of __mer_iter((v_self)["boxes"])) {
    let v_box = __mer_copy(__js_t3);
    let v___t20 = fn_get_box_size(((v_self)["difficulty"])["start_size"], ((v_self)["difficulty"])["max_size"], (v_box)["lifetime"], ((v_self)["difficulty"])["growth_rate"]);
    let v_box_life_size = v___t20;
    let v___t21 = fn_Box__get_position(v_box, v_box_life_size);
    let v___t22 = __mer_pyray_new_Vector2(v_box_life_size, v_box_life_size);
    let v___t23 = __mer_pyray_draw_rectangle_v(v___t21, v___t22, (v_box)["color"]);
  }
  __mer_pyray_draw_fps(12, 12);
  let v___t24 = __mer_len((v_self)["boxes"]);
  let v___t25 = __mer_fmt(v___t24, "i32", true);
  __mer_pyray_draw_text(("Boxes: " + v___t25), 12, (((12 + 20)) | 0), 20, __mer_pyray_color(80, 80, 80, 255));
  let v___t26 = __mer_fmt((v_self)["points"], "i32", true);
  __mer_pyray_draw_text(("Points: " + v___t26), 12, (((12 + 40)) | 0), 20, __mer_pyray_color(80, 80, 80, 255));
  let v___t27 = __mer_range(0, ((v_self)["lives"])["total"]);
  for (const __js_t4 of __mer_iter(v___t27)) {
    let v_i = __js_t4;
    let v_alive = (v_i < ((v_self)["lives"])["current"]);
    let v_xoff = (((((Math.imul(v_i, 22)) | 0) + 20)) | 0);
    let v_yoff = 82;
    __mer_pyray_draw_circle(v_xoff, v_yoff, 10.0, __mer_pyray_color(130, 130, 130, 255));
    if ((v_alive)) {
      __mer_pyray_draw_circle(v_xoff, v_yoff, 8.0, __mer_pyray_color(230, 41, 55, 255));
    }
  }
  return undefined;
}

async function fn_main() {
  __mer_pyray_init_window(800, 600, "mer + Raylib");
  __mer_pyray_set_target_fps(60);
  let v___t1 = fn_init();
  let v_game = __mer_copy(v___t1);
  while (true) {
    let v___t2 = __mer_pyray_window_should_close();
    if (((!((!(v___t2)))))) {
      break;
    }
    fn_Game__update(v_game);
    __mer_pyray_begin_drawing();
    fn_Game__draw(v_game);
    let v___t28 = __mer_pyray_end_drawing();
    await __mer_pyray_yield();
  }
  __mer_pyray_close_window();
  return undefined;
}


// entry
await fn_main();
