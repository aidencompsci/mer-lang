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
