"""JavaScript (ES module / Node) backend for the mer IR."""

from __future__ import annotations

import json
import re
from pathlib import Path

from src.ir import hosts
from src.ir import nodes as ir
from src.ir.types import (
    FLOAT_NAMES,
    INT_NAMES,
    ExternalT,
    FuncT,
    IterableT,
    ListT,
    MapT,
    MaybeT,
    Prim,
    SetT,
    STRING,
    UNIT,
    StructT,
    TagT,
    TupleT,
    UnitT,
    UnknownT,
    type_key,
)


def _mono_name(base: str, args: tuple) -> str:
    if not args:
        return base
    return base + "__" + "__".join(type_key(a) for a in args)

_RUNTIME_PATH = Path(__file__).with_name("js_runtime.js")
_PYRAY_WRAPPER_PATH = Path(__file__).with_name("js_pyray.js")


def _ident(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not s or s[0].isdigit():
        s = "_" + s
    return s


class JSEmitter:
    def __init__(self, module: ir.Module):
        self.module = module
        self.lines: list[str] = []
        self.tmp = 0
        self.structs = {s.name: s for s in module.structs}
        self.tags = {t.name: t for t in module.tags}
        self.funcs = module.func_by_name()
        self.in_async_entry = False

    # ------------------------------------------------------------ names
    def var(self, name: str) -> str:
        return "v_" + _ident(name)

    def func(self, name: str) -> str:
        return "fn_" + _ident(name)

    def cls(self, name: str) -> str:
        return "C_" + _ident(name)

    def fresh(self) -> str:
        self.tmp += 1
        return f"__js_t{self.tmp}"

    def out(self, indent: int, text: str) -> None:
        self.lines.append("  " * indent + text)

    # ------------------------------------------------------------ module
    def emit(self) -> str:
        runtime = _RUNTIME_PATH.read_text(encoding="utf-8")
        self.lines = runtime.rstrip().splitlines()
        if "pyray" in self.module.hosts:
            self.lines.append("")
            self.lines.append(_PYRAY_WRAPPER_PATH.read_text(encoding="utf-8").rstrip())
        self.lines.append("")
        self.lines.append("// ---------------- user structs ----------------")
        for sd in self.module.structs:
            self.emit_struct(sd)
        self.lines.append("")
        self.lines.append("// ---------------- user functions ----------------")
        for fn in self.module.funcs:
            self.emit_func(fn)
        if self.module.entry:
            self.lines.append("")
            self.lines.append(f"// entry")
            entry_fn = self.funcs.get(self.module.entry)
            if (
                entry_fn is not None
                and entry_fn.is_entry
                and "pyray" in self.module.hosts
            ):
                self.lines.append(f"await {self.func(self.module.entry)}();")
            else:
                self.lines.append(f"{self.func(self.module.entry)}();")
        return "\n".join(self.lines) + "\n"

    def emit_struct(self, sd: ir.StructDef) -> None:
        cname = self.cls(sd.name)
        params = ", ".join(f"p{i}" for i in range(len(sd.fields)))
        self.lines.append(f"class {cname} {{")
        self.lines.append(f"  constructor({params}) {{")
        for i, f in enumerate(sd.fields):
            key = json.dumps(f.name)
            self.lines.append(f"    this[{key}] = p{i};")
        self.lines.append("  }")
        parts = []
        for f in sd.fields:
            key = json.dumps(f.name)
            desc = self.type_desc(f.type)
            parts.append(
                f'{json.dumps(f.name + "=")} + __mer_fmt(this[{key}], {desc}, false)'
            )
        if parts:
            body = " + \", \" + ".join(parts)
            self.lines.append(
                f"  __mer_repr() {{ return {json.dumps(sd.source_name + '(')} + {body} + \")\"; }}"
            )
        else:
            self.lines.append(
                f"  __mer_repr() {{ return {json.dumps(sd.source_name + '()')}; }}"
            )
        self.lines.append("}")
        fields = ", ".join(json.dumps(f.name) for f in sd.fields)
        self.lines.append(f"{cname}.prototype.__merFields = [{fields}];")
        self.lines.append("")

    def emit_func(self, fn: ir.FuncDef) -> None:
        params = ", ".join(self.var(p.name) for p in fn.params)
        is_async = (
            fn.is_entry
            and "pyray" in self.module.hosts
        )
        prefix = "async function" if is_async else "function"
        self.lines.append(f"{prefix} {self.func(fn.name)}({params}) {{")
        old_async = self.in_async_entry
        self.in_async_entry = is_async
        self.emit_block(fn.body, 1)
        self.in_async_entry = old_async
        self.lines.append("}")
        self.lines.append("")

    # ------------------------------------------------------------ statements
    def emit_block(self, block: ir.Block, indent: int) -> None:
        if not block.stmts:
            self.out(indent, ";")
            return
        for st in block.stmts:
            self.emit_stmt(st, indent)

    def emit_stmt(self, st: ir.Stmt, indent: int) -> None:
        if isinstance(st, ir.DeclStmt):
            self.out(indent, f"let {self.var(st.name)};")
        elif isinstance(st, ir.LetStmt):
            self.out(indent, f"let {self.var(st.name)} = {self.expr(st.expr)};")
        elif isinstance(st, ir.AssignStmt):
            target = self.lvalue(st.target)
            self.out(indent, f"{target} = {self.expr(st.expr)};")
        elif isinstance(st, ir.ExprStmt):
            self.out(indent, f"{self.expr(st.expr)};")
        elif isinstance(st, ir.IfStmt):
            cond = self.truthy(self.expr(st.cond), st.cond.type)
            self.out(indent, f"if ({cond}) {{")
            self.emit_block(st.then, indent + 1)
            self.out(indent, "}")
            for br in st.elifs:
                c = self.truthy(self.expr(br.cond), br.cond.type)
                self.out(indent, f"else if ({c}) {{")
                self.emit_block(br.block, indent + 1)
                self.out(indent, "}")
            if st.else_ is not None:
                self.out(indent, "else {")
                self.emit_block(st.else_, indent + 1)
                self.out(indent, "}")
        elif isinstance(st, ir.LoopStmt):
            self.out(indent, "while (true) {")
            self.emit_block(st.body, indent + 1)
            if self.in_async_entry:
                self.out(indent + 1, "await __mer_pyray_yield();")
            self.out(indent, "}")
        elif isinstance(st, ir.ForEachStmt):
            self.emit_foreach(st, indent)
        elif isinstance(st, ir.BreakStmt):
            self.out(indent, "break;")
        elif isinstance(st, ir.ContinueStmt):
            self.out(indent, "continue;")
        elif isinstance(st, ir.ReturnStmt):
            if st.expr is None:
                self.out(indent, "return;")
            else:
                self.out(indent, f"return {self.expr(st.expr)};")
        elif isinstance(st, ir.PropagateStmt):
            self.emit_propagate(st, indent)
        else:
            raise TypeError(f"unknown stmt {type(st).__name__}")

    def emit_propagate(self, st: ir.PropagateStmt, indent: int) -> None:
        tmp = self.fresh()
        target = self.var(st.target)
        self.out(indent, f"let {target};")
        self.out(indent, "{")
        self.out(indent + 1, f"const {tmp} = {self.expr(st.expr)};")
        self.out(indent + 1, f"if ({tmp} === undefined) {{ return undefined; }}")
        self.out(indent + 1, f"if (__mer_isErr({tmp})) {{ return {tmp}; }}")
        self.out(indent + 1, f"{target} = {tmp};")
        self.out(indent, "}")

    def emit_foreach(self, st: ir.ForEachStmt, indent: int) -> None:
        item = self.fresh()
        it = self.expr(st.iter)
        if isinstance(st.iter_type, MapT):
            if len(st.vars) >= 2:
                self.out(indent, f"for (const {item} of ({it}).entries()) {{")
                self.emit_loop_bindings(st, item, indent + 1)
                self.emit_block(st.body, indent + 1)
                self.out(indent, "}")
                return
            self.out(indent, f"for (const {item} of ({it}).keys()) {{")
        else:
            self.out(indent, f"for (const {item} of __mer_iter({it})) {{")
        self.emit_loop_bindings(st, item, indent + 1)
        self.emit_block(st.body, indent + 1)
        self.out(indent, "}")

    def _copy_expr_for(self, code: str, t) -> str:
        if isinstance(t, (StructT, TagT)):
            return f"__mer_copy({code})"
        if isinstance(t, TupleT):
            return f"({code}).slice()"
        return code

    def emit_loop_bindings(self, st: ir.ForEachStmt, item: str, indent: int) -> None:
        if not st.vars:
            return
        if len(st.vars) == 1:
            name, vt = st.vars[0]
            val = self._copy_expr_for(item, st.elem_type)
            self.out(indent, f"let {self.var(name)} = {val};")
            return
        # destructuring tuple or list element
        src = self._copy_expr_for(item, st.elem_type)
        self.out(indent, f"const __js_dst = {src};")
        for i, (name, _vt) in enumerate(st.vars):
            self.out(indent, f"let {self.var(name)} = __js_dst[{i}];")

    def lvalue(self, lv: ir.LValue) -> str:
        if isinstance(lv, ir.VarTarget):
            return self.var(lv.name)
        if isinstance(lv, ir.FieldTarget):
            base = self.expr(lv.base)
            return f"({base})[{json.dumps(lv.field)}]"
        raise TypeError(f"unknown lvalue {type(lv).__name__}")

    # ------------------------------------------------------------ expressions
    def wrap_int(self, code: str, name: str) -> str:
        if name == "i32":
            return f"(({code}) | 0)"
        if name == "u32":
            return f"(({code}) >>> 0)"
        if name == "i8":
            return f"((({code}) << 24) >> 24)"
        if name == "i16":
            return f"((({code}) << 16) >> 16)"
        if name == "u8":
            return f"(({code}) & 0xff)"
        if name == "u16":
            return f"(({code}) & 0xffff)"
        if name == "i64":
            return f"BigInt.asIntN(64, {code})"
        if name == "u64":
            return f"BigInt.asUintN(64, {code})"
        return code

    def truthy(self, code: str, t) -> str:
        if isinstance(t, Prim):
            if t.name == "bool":
                return f"({code})"
            if t.name in ("i64", "u64"):
                return f"(({code}) !== 0n)"
            if t.name in INT_NAMES or t.name in FLOAT_NAMES:
                return f"(({code}) !== 0)"
            if t.name == "string":
                return f"(({code}).length !== 0)"
        if isinstance(t, ListT):
            return f"(({code}).length !== 0)"
        if isinstance(t, (SetT, MapT)):
            return f"(({code}).size !== 0)"
        if isinstance(t, (StructT, TagT, FuncT)):
            return "true"
        if isinstance(t, UnitT):
            return "false"
        return f"__mer_truthy({code})"

    def type_desc(self, t) -> str:
        if isinstance(t, Prim):
            return json.dumps(t.name)
        if isinstance(t, UnitT):
            return '"unit"'
        if isinstance(t, UnknownT):
            return '"any"'
        if isinstance(t, StructT):
            name = _mono_name(t.base, t.args)
            return '["struct", ' + self.cls(name) + ']'
        if isinstance(t, TagT):
            return '["tag"]'
        if isinstance(t, ListT):
            return '["list", ' + self.type_desc(t.elem) + ']'
        if isinstance(t, SetT):
            return '["set", ' + self.type_desc(t.elem) + ']'
        if isinstance(t, MapT):
            return (
                '["map", ' + self.type_desc(t.key) + ", "
                + self.type_desc(t.value) + "]"
            )
        if isinstance(t, TupleT):
            return '["tuple", [' + ", ".join(self.type_desc(e) for e in t.elems) + "]]"
        if isinstance(t, MaybeT):
            err = self.type_desc(t.err) if t.err is not None else "null"
            return '["maybe", ' + self.type_desc(t.inner) + ", " + err + "]"
        if isinstance(t, IterableT):
            return '["list", ' + self.type_desc(t.elem) + "]"
        if isinstance(t, FuncT):
            return '"fn"'
        if isinstance(t, ExternalT):
            return '"any"'
        return '"any"'

    def cast_code(self, inner: ir.Expr, target) -> str:
        code = self.expr(inner)
        src = inner.type
        if isinstance(target, Prim):
            n = target.name
            if n in INT_NAMES:
                if src == STRING:
                    return f"__mer_to_int({code})"
                return f"__mer_cast_{n}({code})"
            if n in FLOAT_NAMES:
                if src == STRING:
                    val = f"__mer_to_float({code})"
                elif isinstance(src, Prim) and src.name in ("i64", "u64"):
                    val = f"Number({code})"
                elif isinstance(src, Prim) and src.name == "string":
                    val = f"__mer_to_float({code})"
                else:
                    val = code
                return f"Math.fround({val})" if n == "f32" else val
            if n == "bool":
                return f"__mer_truthy({code})"
            if n == "string":
                return f"__mer_to_string({code})"
        if isinstance(target, UnitT):
            return "undefined"
        return code

    def expr(self, e: ir.Expr) -> str:
        if isinstance(e, ir.IntLit):
            if isinstance(e.type, Prim) and e.type.name in ("i64", "u64"):
                return f"({e.value}n)"
            return str(e.value)
        if isinstance(e, ir.FloatLit):
            v = e.value
            if v != v:
                lit = "NaN"
            elif v == float("inf"):
                lit = "Infinity"
            elif v == float("-inf"):
                lit = "-Infinity"
            else:
                lit = repr(v)
                if isinstance(e.type, Prim) and e.type.name == "f32":
                    return f"Math.fround({lit})"
            return lit
        if isinstance(e, ir.BoolLit):
            return "true" if e.value else "false"
        if isinstance(e, ir.StringLit):
            return json.dumps(e.value, ensure_ascii=False)
        if isinstance(e, ir.UnitLit):
            return "undefined"
        if isinstance(e, ir.NoneLit):
            return "undefined"
        if isinstance(e, ir.VarRef):
            return self.var(e.name)
        if isinstance(e, ir.FuncRef):
            return self.func(e.name)
        if isinstance(e, ir.UnaryExpr):
            if e.op == "not":
                return f"(!{self.truthy(self.expr(e.operand), e.operand.type)})"
            return f"(!{self.expr(e.operand)})"
        if isinstance(e, ir.BinaryExpr):
            return self.binary(e)
        if isinstance(e, ir.CastExpr):
            return self.cast_code(e.value, e.target)
        if isinstance(e, ir.CopyExpr):
            code = self.expr(e.value)
            if isinstance(e.type, (StructT, TagT)):
                return f"__mer_copy({code})"
            if isinstance(e.type, TupleT):
                return f"({code}).slice()"
            return code
        if isinstance(e, ir.CallUserExpr):
            args = ", ".join(self.expr(a) for a in e.args)
            return f"{self.func(e.func)}({args})"
        if isinstance(e, ir.CallFuncExpr):
            callee = self.expr(e.callee)
            args = ", ".join(self.expr(a) for a in e.args)
            return f"({callee})({args})"
        if isinstance(e, ir.CallBuiltinExpr):
            return self.builtin(e)
        if isinstance(e, ir.FieldGetExpr):
            return f"({self.expr(e.base)})[{json.dumps(e.field)}]"
        if isinstance(e, ir.StructInitExpr):
            fields = {name: val for name, val in e.fields}
            sd = self.structs.get(e.struct_name)
            order = [f.name for f in sd.fields] if sd is not None else list(fields)
            args = ", ".join(self.expr(fields.get(n, ir.UnitLit(UNIT))) for n in order)
            return f"new {self.cls(e.struct_name)}({args})"
        if isinstance(e, ir.TagInitExpr):
            td = self.tags.get(e.tag_name)
            display = td.source_name if td is not None else e.tag_name
            parts = ", ".join(
                f"{json.dumps(n)}: {self.expr(v)}" for n, v in e.fields
            )
            return (
                f"new __MerTag({json.dumps(display)}, {e.variant_index}, "
                f"{json.dumps(e.variant_name)}, {{{parts}}})"
            )
        if isinstance(e, ir.ListLitExpr):
            return "[" + ", ".join(self.expr(x) for x in e.elements) + "]"
        if isinstance(e, ir.SetLitExpr):
            return "new Set([" + ", ".join(self.expr(x) for x in e.elements) + "])"
        if isinstance(e, ir.MapLitExpr):
            pairs = ", ".join(
                f"[{self.expr(k)}, {self.expr(v)}]" for k, v in e.pairs
            )
            return f"new Map([{pairs}])"
        if isinstance(e, ir.TupleExpr):
            return "[" + ", ".join(self.expr(x) for x in e.elements) + "]"
        if isinstance(e, ir.TupleGetExpr):
            return f"({self.expr(e.tuple)})[{e.index}]"
        if isinstance(e, ir.LambdaExpr):
            params = ", ".join(self.var(p.name) for p in e.params)
            sub = JSEmitter(self.module)
            sub.lines = []
            sub.emit_block(e.body, 2)
            body = "\n".join(sub.lines)
            return f"(({params}) => {{\n{body}\n  }})"
        if isinstance(e, ir.MaybeSomeExpr):
            return f"({self.expr(e.value)})"
        if isinstance(e, ir.MaybeNoneExpr):
            return "undefined"
        if isinstance(e, ir.MaybeErrExpr):
            return f"__mer_makeErr({self.expr(e.value)})"
        if isinstance(e, ir.HostCallExpr):
            return self.host_call(e)
        if isinstance(e, ir.HostCtorExpr):
            return self.host_ctor(e)
        if isinstance(e, ir.HostConstExpr):
            return self.host_const(e)
        raise TypeError(f"unknown expr {type(e).__name__}")

    # ------------------------------------------------------------ host modules
    def host_const(self, e: ir.HostConstExpr) -> str:
        if e.module == "pyray" and e.name in hosts.PYRAY_COLORS:
            r, g, b, a, _go = hosts.PYRAY_COLORS[e.name]
            return f"__mer_pyray_color({r}, {g}, {b}, {a})"
        raise TypeError(f"unsupported host constant {e.module}.{e.name}")

    def host_ctor(self, e: ir.HostCtorExpr) -> str:
        args = ", ".join(self.expr(a) for a in e.args)
        if e.module == "pyray":
            if e.type_name == "Vector2":
                return f"__mer_pyray_new_Vector2({args})"
            if e.type_name == "Rectangle":
                return f"__mer_pyray_new_Rectangle({args})"
            if e.type_name == "Color":
                return f"__mer_pyray_new_Color({args})"
        raise TypeError(f"unsupported host constructor {e.module}.{e.type_name}")

    def host_call(self, e: ir.HostCallExpr) -> str:
        args = ", ".join(self.expr(a) for a in e.args)
        if e.module == "random" and e.name == "random":
            return "__mer_random_float()"
        if e.module == "pyray":
            return f"__mer_pyray_{_ident(e.name)}({args})"
        raise TypeError(f"unsupported host call {e.module}.{e.name}")

    def binary(self, e: ir.BinaryExpr) -> str:
        op = e.op
        l = self.expr(e.left)
        r = self.expr(e.right)
        if op == "and":
            return f"({l} && {r})"
        if op == "or":
            return f"({l} || {r})"
        lt = e.left.type
        rt = e.right.type
        t = e.type
        if op in ("==", "!="):
            prim = isinstance(lt, Prim) and isinstance(rt, Prim)
            if prim or (isinstance(lt, UnitT) and isinstance(rt, UnitT)):
                base = f"({l} === {r})"
            else:
                base = f"__mer_eq({l}, {r})"
            return base if op == "==" else f"(!{base})"
        if op == "is":
            return f"({l} === {r})"
        if op in ("<", "<=", ">", ">="):
            if lt == STRING and rt == STRING:
                return f"(__mer_str_cmp({l}, {r}) {op} 0)"
            return f"({l} {op} {r})"
        if op == "+" and (lt == STRING or rt == STRING or t == STRING):
            return f"({l} + {r})"
        if isinstance(t, Prim):
            n = t.name
            if n in ("i64", "u64"):
                if op == "+":
                    return self.wrap_int(f"({l} + {r})", n)
                if op == "-":
                    return self.wrap_int(f"({l} - {r})", n)
                if op == "*":
                    return self.wrap_int(f"({l} * {r})", n)
                if op == "//":
                    return self.wrap_int(f"__mer_idiv_big({l}, {r})", n)
                if op == "%":
                    return self.wrap_int(f"__mer_mod_big({l}, {r})", n)
                if op == "%%":
                    return self.wrap_int(f"__mer_tmod_big({l}, {r})", n)
                if op == "/":
                    return f"(Number({l}) / Number({r}))"
            if n in INT_NAMES:
                if op == "+":
                    return self.wrap_int(f"({l} + {r})", n)
                if op == "-":
                    return self.wrap_int(f"({l} - {r})", n)
                if op == "*":
                    return self.wrap_int(f"Math.imul({l}, {r})", n)
                if op == "//":
                    return self.wrap_int(f"__mer_idiv({l}, {r})", n)
                if op == "%":
                    return self.wrap_int(f"__mer_mod({l}, {r})", n)
                if op == "%%":
                    return self.wrap_int(f"__mer_tmod({l}, {r})", n)
                if op == "/":
                    return f"({l} / {r})"
            if n in FLOAT_NAMES:
                if op in ("+", "-", "*", "/"):
                    raw = f"({l} {op} {r})"
                elif op == "//":
                    raw = f"__mer_trunc_div({l}, {r})"
                elif op == "%":
                    raw = f"__mer_mod({l}, {r})"
                elif op == "%%":
                    raw = f"__mer_tmod({l}, {r})"
                else:
                    raw = f"({l} {op} {r})"
                if n == "f32":
                    return f"Math.fround({raw})"
                return raw
        if op == "//":
            return f"__mer_idiv({l}, {r})"
        if op == "%":
            return f"__mer_mod({l}, {r})"
        if op == "%%":
            return f"__mer_tmod({l}, {r})"
        return f"({l} {op} {r})"

    def builtin(self, e: ir.CallBuiltinExpr) -> str:
        name = e.name
        args = [self.expr(a) for a in e.args]
        if name == "print":
            vals = ", ".join(args)
            descs = ", ".join(self.type_desc(a.type) for a in e.args)
            return f"__mer_print_typed([{vals}], [{descs}])"
        if name == "to_string" and len(e.args) == 1:
            return f"__mer_fmt({args[0]}, {self.type_desc(e.args[0].type)}, true)"
        if name == "range":
            return "__mer_range(" + ", ".join(args) + ")"
        if name == "min":
            return "__mer_min(" + ", ".join(args) + ")"
        if name == "max":
            return "__mer_max(" + ", ".join(args) + ")"
        return f"__mer_{name}(" + ", ".join(args) + ")"


def emit(module: ir.Module) -> str:
    return JSEmitter(module).emit()
