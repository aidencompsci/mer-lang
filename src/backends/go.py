"""Go backend for the mer IR (single `package main` output)."""

from __future__ import annotations

import json
import math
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
    StructT,
    TagT,
    TupleT,
    UnitT,
    UnknownT,
    type_key,
)

_RUNTIME_PATH = Path(__file__).with_name("go_runtime.txt")

_GO_PRIM = {
    "i8": "int8",
    "i16": "int16",
    "i32": "int32",
    "i64": "int64",
    "u8": "uint8",
    "u16": "uint16",
    "u32": "uint32",
    "u64": "uint64",
    "f32": "float32",
    "f64": "float64",
    "bool": "bool",
    "string": "string",
}


def _ident(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not s or s[0].isdigit():
        s = "_" + s
    return s


def _mono_name(base: str, args: tuple) -> str:
    if not args:
        return base
    return base + "__" + "__".join(type_key(a) for a in args)


_PYRAY_GO_TYPES = {
    "Vector2": "rl.Vector2",
    "Rectangle": "rl.Rectangle",
    "Color": "rl.Color",
}

# mer field -> (Go field, conversion applied to read it as the mer-facing type)
_PYRAY_GO_FIELDS = {
    ("Vector2", "x"): ("X", "float64"),
    ("Vector2", "y"): ("Y", "float64"),
    ("Rectangle", "x"): ("X", "float64"),
    ("Rectangle", "y"): ("Y", "float64"),
    ("Rectangle", "width"): ("Width", "float64"),
    ("Rectangle", "height"): ("Height", "float64"),
    ("Color", "r"): ("R", "int32"),
    ("Color", "g"): ("G", "int32"),
    ("Color", "b"): ("B", "int32"),
    ("Color", "a"): ("A", "int32"),
}


def go_type(t) -> str:
    if isinstance(t, ExternalT):
        if t.module == "pyray":
            return _PYRAY_GO_TYPES.get(t.name, "any")
        return "any"
    if isinstance(t, Prim):
        return _GO_PRIM.get(t.name, "any")
    if isinstance(t, UnitT):
        return "struct{}"
    if isinstance(t, UnknownT):
        return "any"
    if isinstance(t, StructT):
        return "S_" + _ident(_mono_name(t.base, t.args))
    if isinstance(t, TagT):
        return "__merTag"
    if isinstance(t, ListT):
        return f"*__merList[{go_type(t.elem)}]"
    if isinstance(t, SetT):
        return f"*__merSet[{go_type(t.elem)}]"
    if isinstance(t, MapT):
        return f"*__merMap[{go_type(t.key)}, {go_type(t.value)}]"
    if isinstance(t, TupleT):
        n = len(t.elems)
        if n == 0:
            return "struct{}"
        if n == 1:
            return go_type(t.elems[0])
        if n <= 4:
            return "__merTuple%d[%s]" % (
                n,
                ", ".join(go_type(e) for e in t.elems),
            )
        raise TypeError(f"tuples of length {n} are not supported by Go backend")
    if isinstance(t, FuncT):
        ps = ", ".join(go_type(p) for p in t.params)
        if isinstance(t.ret, UnitT):
            return f"func({ps})"
        return f"func({ps}) {go_type(t.ret)}"
    if isinstance(t, MaybeT):
        if t.err is None:
            return f"__merMaybe[{go_type(t.inner)}]"
        return f"__merMaybeE[{go_type(t.inner)}, {go_type(t.err)}]"
    if isinstance(t, IterableT):
        return "[]" + go_type(t.elem)
    return "any"


class GoEmitter:
    def __init__(self, module: ir.Module):
        self.module = module
        self.lines: list[str] = []
        self.tmp = 0
        self.structs = {s.name: s for s in module.structs}
        self.funcs = module.func_by_name()
        self.cur_ret = UnitT()

    def var(self, name: str) -> str:
        return "v_" + _ident(name)

    def func(self, name: str) -> str:
        return "m_" + _ident(name)

    def cls(self, name: str) -> str:
        return "S_" + _ident(name)

    def fld(self, name: str) -> str:
        return "F_" + _ident(name)

    def fresh(self) -> str:
        self.tmp += 1
        return f"__go_t{self.tmp}"

    def out(self, indent: int, text: str) -> None:
        self.lines.append("\t" * indent + text)

    # ------------------------------------------------------------ module
    def emit(self) -> str:
        runtime = _RUNTIME_PATH.read_text(encoding="utf-8")
        extra_imports = ""
        if "pyray" in self.module.hosts:
            extra_imports = '\trl "github.com/gen2brain/raylib-go/raylib"'
        runtime = runtime.replace("// __MER_EXTRA_IMPORTS__", extra_imports)
        self.lines = runtime.rstrip().splitlines()
        self.lines.append("")
        self.lines.append("// ---------------- user structs ----------------")
        for sd in self.module.structs:
            self.emit_struct(sd)
        self.lines.append("")
        self.lines.append("// ---------------- user functions ----------------")
        for fn in self.module.funcs:
            self.emit_func(fn)
        self.lines.append("")
        if self.module.entry:
            self.lines.append("func main() {")
            self.out(1, f"{self.func(self.module.entry)}()")
            self.lines.append("}")
        else:
            self.lines.append("func main() {}")
        return "\n".join(self.lines) + "\n"

    def emit_struct(self, sd: ir.StructDef) -> None:
        name = self.cls(sd.name)
        self.lines.append(f"type {name} struct {{")
        for f in sd.fields:
            self.out(1, f"{self.fld(f.name)} {go_type(f.type)}")
        self.lines.append("}")
        parts = []
        for f in sd.fields:
            label = json.dumps(f.name + "=", ensure_ascii=False)
            parts.append(f"{label} + __merRepr(any(x.{self.fld(f.name)}))")
        if parts:
            expr = " + \", \" + ".join(parts)
            self.lines.append(
                f"func (x {name}) MerRepr() string {{ return {json.dumps(sd.source_name + '(', ensure_ascii=False)} + {expr} + \")\" }}"
            )
        else:
            self.lines.append(
                f"func (x {name}) MerRepr() string {{ return {json.dumps(sd.source_name + '()', ensure_ascii=False)} }}"
            )
        self.lines.append(f"func (x {name}) MerTop() string {{ return x.MerRepr() }}")
        self.lines.append("")

    def emit_func(self, fn: ir.FuncDef) -> None:
        params = []
        for i, p in enumerate(fn.params):
            t = go_type(p.type)
            if i == 0 and fn.receiver is not None and fn.receiver.kind == "instance":
                t = "*" + t
            params.append(f"{self.var(p.name)} {t}")
        ret = "" if isinstance(fn.ret, UnitT) else " " + go_type(fn.ret)
        self.lines.append(f"func {self.func(fn.name)}({', '.join(params)}){ret} {{")
        old = self.cur_ret
        self.cur_ret = fn.ret
        self.emit_block(fn.body, 1)
        self.cur_ret = old
        self.lines.append("}")
        self.lines.append("")

    # ------------------------------------------------------------ statements
    def emit_block(self, block: ir.Block, indent: int) -> None:
        for st in block.stmts:
            self.emit_stmt(st, indent)

    def emit_stmt(self, st: ir.Stmt, indent: int) -> None:
        if isinstance(st, ir.DeclStmt):
            v = self.var(st.name)
            self.out(indent, f"var {v} {go_type(st.type)}")
            self.out(indent, f"_ = {v}")
        elif isinstance(st, ir.LetStmt):
            v = self.var(st.name)
            if isinstance(st.type, UnitT):
                self.emit_unit_value(st.expr, indent)
                self.out(indent, f"var {v} struct{{}} = struct{{}}{{}}")
            else:
                self.out(indent, f"var {v} {go_type(st.type)} = {self.expr(st.expr)}")
            self.out(indent, f"_ = {v}")
        elif isinstance(st, ir.AssignStmt):
            if isinstance(self.lvalue_type(st.target), UnitT):
                self.emit_unit_value(st.expr, indent)
                self.out(indent, f"{self.lvalue(st.target)} = struct{{}}{{}}")
            else:
                self.out(indent, f"{self.lvalue(st.target)} = {self.expr(st.expr)}")
        elif isinstance(st, ir.ExprStmt):
            e = st.expr
            code = self.expr(e)
            if isinstance(e, (ir.CallUserExpr, ir.CallFuncExpr, ir.CallBuiltinExpr, ir.HostCallExpr)):
                self.out(indent, f"{code}")
            else:
                self.out(indent, f"_ = {code}")
        elif isinstance(st, ir.IfStmt):
            cond = self.truthy(self.expr(st.cond), st.cond.type)
            self.out(indent, f"if {cond} {{")
            self.emit_block(st.then, indent + 1)
            for br in st.elifs:
                c = self.truthy(self.expr(br.cond), br.cond.type)
                self.out(indent, f"}} else if {c} {{")
                self.emit_block(br.block, indent + 1)
            if st.else_ is not None:
                self.out(indent, "} else {")
                self.emit_block(st.else_, indent + 1)
            self.out(indent, "}")
        elif isinstance(st, ir.LoopStmt):
            self.out(indent, "for {")
            self.emit_block(st.body, indent + 1)
            self.out(indent, "}")
        elif isinstance(st, ir.ForEachStmt):
            self.emit_foreach(st, indent)
        elif isinstance(st, ir.BreakStmt):
            self.out(indent, "break")
        elif isinstance(st, ir.ContinueStmt):
            self.out(indent, "continue")
        elif isinstance(st, ir.ReturnStmt):
            if st.expr is None or isinstance(st.expr.type, UnitT):
                if st.expr is not None and not isinstance(st.expr, ir.UnitLit):
                    self.emit_unit_value(st.expr, indent)
                if isinstance(self.cur_ret, UnitT):
                    self.out(indent, "return")
                else:
                    self.out(indent, "return")
            else:
                self.out(indent, f"return {self.expr(st.expr)}")
        elif isinstance(st, ir.PropagateStmt):
            self.emit_propagate(st, indent)
        else:
            raise TypeError(f"unknown stmt {type(st).__name__}")

    def emit_propagate(self, st: ir.PropagateStmt, indent: int) -> None:
        target = self.var(st.target)
        self.out(indent, f"var {target} {go_type(st.target_type)}")
        self.out(indent, f"_ = {target}")
        m = self.fresh()
        self.out(indent, "{")
        self.out(indent + 1, f"{m} := {self.expr(st.expr)}")
        et = st.expr.type
        ret = self.cur_ret
        if isinstance(et, MaybeT) and et.err is not None:
            self.out(indent + 1, f"if {m}.Err != nil {{")
            if isinstance(ret, MaybeT) and ret.err is not None:
                self.out(
                    indent + 2,
                    f"return __merErrOf[{go_type(ret.inner)}, {go_type(ret.err)}](*{m}.Err)",
                )
            elif isinstance(ret, MaybeT):
                self.out(
                    indent + 2,
                    f"return __merNone[{go_type(ret.inner)}]()",
                )
            else:
                self.out(indent + 2, "return")
            self.out(indent + 1, "}")
        if isinstance(et, MaybeT):
            self.out(indent + 1, f"if !{m}.Ok {{")
            if isinstance(ret, MaybeT):
                if ret.err is None:
                    self.out(
                        indent + 2,
                        f"return __merNone[{go_type(ret.inner)}]()",
                    )
                else:
                    self.out(
                        indent + 2,
                        f"return __merNoneE[{go_type(ret.inner)}, {go_type(ret.err)}]()",
                    )
            else:
                self.out(indent + 2, "return")
            self.out(indent + 1, "}")
            self.out(indent + 1, f"{target} = {m}.Val")
        else:
            self.out(indent + 1, f"{target} = {m}")
        self.out(indent, "}")

    def emit_foreach(self, st: ir.ForEachStmt, indent: int) -> None:
        it_code = self.expr(st.iter)
        it = st.iter_type
        no_vars = len(st.vars) == 0
        if it == Prim("string"):
            if no_vars:
                self.out(indent, f"for range {it_code} {{")
            else:
                rv = self.fresh()
                self.out(indent, f"for _, {rv} := range {it_code} {{")
                self.bind_loop_vars(st, f"string({rv})", indent + 1)
        elif isinstance(it, ListT) or isinstance(it, SetT):
            if no_vars:
                self.out(indent, f"for range ({it_code}).Items {{")
            else:
                vv = self.fresh()
                self.out(indent, f"for _, {vv} := range ({it_code}).Items {{")
                self.bind_loop_vars(st, vv, indent + 1)
        elif isinstance(it, MapT):
            if no_vars:
                self.out(indent, f"for range ({it_code}).Entries {{")
            else:
                ev = self.fresh()
                self.out(indent, f"for _, {ev} := range ({it_code}).Entries {{")
                if len(st.vars) == 1:
                    self.bind_loop_vars(st, f"{ev}.Key", indent + 1)
                else:
                    name0, t0 = st.vars[0]
                    self.out(indent + 1, f"var {self.var(name0)} {go_type(t0)} = {ev}.Key")
                    self.out(indent + 1, f"_ = {self.var(name0)}")
                    if len(st.vars) >= 2:
                        name1, t1 = st.vars[1]
                        self.out(indent + 1, f"var {self.var(name1)} {go_type(t1)} = {ev}.Val")
                        self.out(indent + 1, f"_ = {self.var(name1)}")
                    for name, t in st.vars[2:]:
                        self.out(indent + 1, f"var {self.var(name)} {go_type(t)}")
                        self.out(indent + 1, f"_ = {self.var(name)}")
        elif isinstance(it, IterableT):
            if no_vars:
                self.out(indent, f"for range {it_code} {{")
            else:
                vv = self.fresh()
                self.out(indent, f"for _, {vv} := range {it_code} {{")
                self.bind_loop_vars(st, vv, indent + 1)
        else:
            if no_vars:
                self.out(indent, f"for range __mer_iter_any({it_code}) {{")
            else:
                vv = self.fresh()
                self.out(indent, f"for _, {vv} := range __mer_iter_any({it_code}) {{")
                self.bind_loop_vars(st, vv, indent + 1)
        self.emit_block(st.body, indent + 1)
        self.out(indent, "}")

    def bind_loop_vars(self, st: ir.ForEachStmt, src: str, indent: int) -> None:
        if len(st.vars) == 1:
            name, t = st.vars[0]
            v = self.var(name)
            code = src
            if isinstance(t, Prim) and t.name == "string" and src.startswith("string("):
                code = src
            self.out(indent, f"var {v} {go_type(t)} = {code}")
            self.out(indent, f"_ = {v}")
            return
        et = st.elem_type
        if isinstance(et, TupleT):
            for i, (name, t) in enumerate(st.vars):
                v = self.var(name)
                self.out(indent, f"var {v} {go_type(t)} = {src}.F{i}")
                self.out(indent, f"_ = {v}")
            return
        if isinstance(et, ListT):
            for i, (name, t) in enumerate(st.vars):
                v = self.var(name)
                self.out(
                    indent,
                    f"var {v} {go_type(t)} = __mer_list_index_unchecked[{go_type(t)}]({src}, int32({i}))",
                )
                self.out(indent, f"_ = {v}")
            return
        for i, (name, t) in enumerate(st.vars):
            v = self.var(name)
            if i == 0:
                self.out(indent, f"var {v} {go_type(t)} = {src}")
            else:
                self.out(indent, f"var {v} {go_type(t)}")
            self.out(indent, f"_ = {v}")

    def lvalue(self, lv: ir.LValue) -> str:
        if isinstance(lv, ir.VarTarget):
            return self.var(lv.name)
        if isinstance(lv, ir.FieldTarget):
            return f"{self.place(lv.base)}.{self.fld(lv.field)}"
        raise TypeError(f"unknown lvalue {type(lv).__name__}")

    def place(self, e: ir.Expr) -> str:
        if isinstance(e, ir.VarRef):
            return self.var(e.name)
        if isinstance(e, ir.FieldGetExpr):
            return f"{self.place(e.base)}.{self.fld(e.field)}"
        return self.expr(e)

    def lvalue_type(self, lv: ir.LValue):
        if isinstance(lv, (ir.VarTarget, ir.FieldTarget)):
            return lv.type
        return UnknownT()

    def emit_unit_value(self, e: ir.Expr, indent: int) -> None:
        code = self.expr(e)
        if isinstance(e, (ir.CallUserExpr, ir.CallFuncExpr, ir.CallBuiltinExpr, ir.HostCallExpr)):
            self.out(indent, code)
        else:
            self.out(indent, f"_ = {code}")

    # ------------------------------------------------------------ expressions
    def truthy(self, code: str, t) -> str:
        if isinstance(t, Prim):
            if t.name == "bool":
                return f"({code})"
            if t.name in INT_NAMES or t.name in FLOAT_NAMES:
                return f"(({code}) != 0)"
            if t.name == "string":
                return f'(({code}) != "")'
        if isinstance(t, ListT):
            return f"(len(({code}).Items) != 0)"
        if isinstance(t, SetT):
            return f"(len(({code}).Items) != 0)"
        if isinstance(t, MapT):
            return f"(len(({code}).Entries) != 0)"
        if isinstance(t, UnitT):
            return "false"
        if isinstance(t, (StructT, TagT, FuncT, ExternalT)):
            return "true"
        return f"__merTruthAny({code})"

    def cast_code(self, inner: ir.Expr, target) -> str:
        code = self.expr(inner)
        src = inner.type
        if isinstance(target, Prim):
            n = target.name
            gt = go_type(target)
            if n in INT_NAMES:
                if isinstance(src, Prim) and src.name in INT_NAMES:
                    return f"__mer_i2{n}({code})"
                if isinstance(src, Prim) and src.name in FLOAT_NAMES:
                    arg = f"float64({code})" if src.name == "f32" else code
                    return f"__mer_f2{n}({arg})"
                if src == Prim("string") or isinstance(src, UnknownT) or src == Prim("bool"):
                    return f"{gt}(__mer_to_int({code}))"
                return f"{gt}(__mer_to_int({code}))"
            if n in FLOAT_NAMES:
                if isinstance(src, Prim) and src.name in INT_NAMES:
                    return f"{gt}({code})"
                if isinstance(src, Prim) and src.name in FLOAT_NAMES:
                    if n == "f32":
                        return f"float32({code})"
                    return f"float64({code})"
                return f"{gt}(__mer_to_float({code}))"
            if n == "bool":
                return f"__mer_to_bool({code})"
            if n == "string":
                return f"__mer_to_string({code})"
        if isinstance(target, UnitT):
            return "struct{}{}"
        return code

    def expr(self, e: ir.Expr) -> str:
        if isinstance(e, ir.IntLit):
            if isinstance(e.type, Prim):
                return f"{go_type(e.type)}({e.value})"
            return str(e.value)
        if isinstance(e, ir.FloatLit):
            v = e.value
            if v != v:
                base = "math.NaN()"
            elif v == float("inf"):
                base = "math.Inf(1)"
            elif v == float("-inf"):
                base = "math.Inf(-1)"
            else:
                base = repr(v)
            if isinstance(e.type, Prim) and e.type.name in FLOAT_NAMES:
                return f"{go_type(e.type)}({base})"
            return base
        if isinstance(e, ir.BoolLit):
            return "true" if e.value else "false"
        if isinstance(e, ir.StringLit):
            return json.dumps(e.value, ensure_ascii=False)
        if isinstance(e, ir.UnitLit):
            return "struct{}{}"
        if isinstance(e, ir.NoneLit):
            inner = e.type.inner if isinstance(e.type, MaybeT) else UnknownT()
            return f"__merNone[{go_type(inner)}]()"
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
            if isinstance(e.type, TagT):
                return f"__mer_copy_tag({code})"
            return code
        if isinstance(e, ir.CallUserExpr):
            return self.call_user(e)
        if isinstance(e, ir.CallFuncExpr):
            callee = self.expr(e.callee)
            args = ", ".join(self.expr(a) for a in e.args)
            return f"({callee})({args})"
        if isinstance(e, ir.CallBuiltinExpr):
            return self.builtin(e)
        if isinstance(e, ir.FieldGetExpr):
            if isinstance(e.base.type, ExternalT):
                return self.host_field(e)
            return f"({self.expr(e.base)}).{self.fld(e.field)}"
        if isinstance(e, ir.StructInitExpr):
            fields = {name: val for name, val in e.fields}
            sd = self.structs.get(e.struct_name)
            order = [f.name for f in sd.fields] if sd is not None else list(fields)
            bits = []
            for n in order:
                if n in fields:
                    bits.append(f"{self.fld(n)}: {self.expr(fields[n])}")
            return f"{self.cls(e.struct_name)}{{{', '.join(bits)}}}"
        if isinstance(e, ir.TagInitExpr):
            td = self.tags_lookup(e.tag_name)
            display = td.source_name if td is not None else e.tag_name
            fbits = []
            for n, v in e.fields:
                fbits.append(
                    f"{{Name: {json.dumps(n, ensure_ascii=False)}, Val: {self.expr(v)}}}"
                )
            fields = "[]__merTagField{" + ", ".join(fbits) + "}"
            return (
                f"__merTag{{Tag: {json.dumps(display, ensure_ascii=False)}, "
                f"Variant: {e.variant_index}, "
                f"VariantName: {json.dumps(e.variant_name, ensure_ascii=False)}, "
                f"Fields: {fields}}}"
            )
        if isinstance(e, ir.ListLitExpr):
            et = e.type.elem if isinstance(e.type, ListT) else UnknownT()
            args = ", ".join(self.expr(x) for x in e.elements)
            return f"__mer_list_new[{go_type(et)}]({args})"
        if isinstance(e, ir.SetLitExpr):
            et = e.type.elem if isinstance(e.type, SetT) else UnknownT()
            args = ", ".join(self.expr(x) for x in e.elements)
            return f"__mer_set_new[{go_type(et)}]({args})"
        if isinstance(e, ir.MapLitExpr):
            if isinstance(e.type, MapT):
                kt, vt = e.type.key, e.type.value
            else:
                kt, vt = UnknownT(), UnknownT()
            if not e.pairs:
                return f"__mer_map_new[{go_type(kt)}, {go_type(vt)}]()"
            m = self.fresh()
            kt_s, vt_s = go_type(kt), go_type(vt)
            chunks = [f"func() *__merMap[{kt_s}, {vt_s}] {{ {m} := __mer_map_new[{kt_s}, {vt_s}]()"]
            for k, v in e.pairs:
                chunks.append(
                    f"__mer_map_set[{kt_s}, {vt_s}]({m}, {self.expr(k)}, {self.expr(v)})"
                )
            chunks.append(f"return {m} }}()")
            return "; ".join(chunks)
        if isinstance(e, ir.TupleExpr):
            n = len(e.elements)
            if n == 0:
                return "struct{}{}"
            if n == 1:
                return self.expr(e.elements[0])
            ts = ", ".join(go_type(x.type) for x in e.elements)
            fs = ", ".join(
                f"F{i}: {self.expr(x)}" for i, x in enumerate(e.elements)
            )
            return f"__merTuple{n}[{ts}]{{{fs}}}"
        if isinstance(e, ir.TupleGetExpr):
            return f"({self.expr(e.tuple)}).F{e.index}"
        if isinstance(e, ir.LambdaExpr):
            return self.lambda_expr(e)
        if isinstance(e, ir.MaybeSomeExpr):
            inner_t = e.type.inner if isinstance(e.type, MaybeT) else e.value.type
            err_t = e.type.err if isinstance(e.type, MaybeT) else None
            val = self.expr(e.value)
            if err_t is not None:
                return f"__merSomeE[{go_type(inner_t)}, {go_type(err_t)}]({val})"
            return f"__merSome[{go_type(inner_t)}]({val})"
        if isinstance(e, ir.MaybeNoneExpr):
            if isinstance(e.type, MaybeT):
                if e.type.err is not None:
                    return f"__merNoneE[{go_type(e.type.inner)}, {go_type(e.type.err)}]()"
                return f"__merNone[{go_type(e.type.inner)}]()"
            return "__merNone[any]()"
        if isinstance(e, ir.MaybeErrExpr):
            if isinstance(e.type, MaybeT):
                inner_t = e.type.inner
                err_t = e.type.err if e.type.err is not None else e.value.type
            else:
                inner_t, err_t = UnknownT(), e.value.type
            return f"__merErrOf[{go_type(inner_t)}, {go_type(err_t)}]({self.expr(e.value)})"
        if isinstance(e, ir.HostCallExpr):
            return self.host_call(e)
        if isinstance(e, ir.HostCtorExpr):
            return self.host_ctor(e)
        if isinstance(e, ir.HostConstExpr):
            return self.host_const(e)
        raise TypeError(f"unknown expr {type(e).__name__}")

    # ------------------------------------------------------------ host modules
    def host_field(self, e: ir.FieldGetExpr) -> str:
        t = e.base.type
        assert isinstance(t, ExternalT)
        if t.module == "pyray":
            spec = _PYRAY_GO_FIELDS.get((t.name, e.field))
            if spec is not None:
                go_field, conv = spec
                base = self.expr(e.base)
                return f"{conv}(({base}).{go_field})"
        raise TypeError(f"unsupported host field {t.module}.{t.name}.{e.field}")

    def host_const(self, e: ir.HostConstExpr) -> str:
        if e.module == "pyray" and e.name in hosts.PYRAY_COLORS:
            return f"rl.{hosts.PYRAY_COLORS[e.name][4]}"
        raise TypeError(f"unsupported host constant {e.module}.{e.name}")

    def host_ctor(self, e: ir.HostCtorExpr) -> str:
        args = [self.expr(a) for a in e.args]
        if e.module == "pyray":
            if e.type_name == "Vector2":
                return f"rl.NewVector2(float32({args[0]}), float32({args[1]}))"
            if e.type_name == "Rectangle":
                return (
                    "rl.NewRectangle("
                    + ", ".join(f"float32({a})" for a in args)
                    + ")"
                )
            if e.type_name == "Color":
                return (
                    "rl.NewColor("
                    + ", ".join(f"uint8({a})" for a in args)
                    + ")"
                )
        raise TypeError(f"unsupported host constructor {e.module}.{e.type_name}")

    def host_call(self, e: ir.HostCallExpr) -> str:
        args = [self.expr(a) for a in e.args]
        if e.module == "random" and e.name == "random":
            return "__mer_random_float()"
        if e.module == "pyray":
            direct = {
                "init_window": "InitWindow",
                "set_target_fps": "SetTargetFPS",
                "window_should_close": "WindowShouldClose",
                "begin_drawing": "BeginDrawing",
                "end_drawing": "EndDrawing",
                "close_window": "CloseWindow",
                "clear_background": "ClearBackground",
                "draw_rectangle_v": "DrawRectangleV",
                "draw_fps": "DrawFPS",
                "draw_text": "DrawText",
                "get_mouse_position": "GetMousePosition",
                "check_collision_point_rec": "CheckCollisionPointRec",
            }
            if e.name in direct:
                return f"rl.{direct[e.name]}(" + ", ".join(args) + ")"
            if e.name == "draw_circle":
                return f"rl.DrawCircle({args[0]}, {args[1]}, float32({args[2]}), {args[3]})"
            if e.name == "get_screen_width":
                return "int32(rl.GetScreenWidth())"
            if e.name == "get_screen_height":
                return "int32(rl.GetScreenHeight())"
            if e.name == "get_frame_time":
                return "float64(rl.GetFrameTime())"
        raise TypeError(f"unsupported host call {e.module}.{e.name}")

    def tags_lookup(self, name: str):
        for t in self.module.tags:
            if t.name == name:
                return t
        return None

    def call_user(self, e: ir.CallUserExpr) -> str:
        fn = self.funcs.get(e.func)
        codes = [self.expr(a) for a in e.args]
        if fn is not None and fn.receiver is not None and fn.receiver.kind == "instance":
            if codes:
                first = e.args[0]
                if isinstance(first, (ir.VarRef, ir.FieldGetExpr)):
                    codes[0] = "&" + self.place(first)
                else:
                    codes[0] = "__mer_addr_of(" + codes[0] + ")"
        return f"{self.func(e.func)}({', '.join(codes)})"

    def lambda_expr(self, e: ir.LambdaExpr) -> str:
        params = ", ".join(
            f"{self.var(p.name)} {go_type(p.type)}" for p in e.params
        )
        ret = "" if isinstance(e.ret, UnitT) else " " + go_type(e.ret)
        sub = GoEmitter(self.module)
        sub.tmp = self.tmp
        sub.cur_ret = e.ret
        sub.emit_block(e.body, 0)
        body = "\n".join(sub.lines)
        return f"func({params}){ret} {{\n{body}\n}}"

    def binary(self, e: ir.BinaryExpr) -> str:
        op = e.op
        l = self.expr(e.left)
        r = self.expr(e.right)
        if op == "and":
            return f"({l} && {r})"
        if op == "or":
            return f"({l} || {r})"
        lt, rt, t = e.left.type, e.right.type, e.type
        if op in ("==", "!="):
            if isinstance(lt, Prim) and isinstance(rt, Prim) and lt == rt:
                base = f"({l} == {r})"
            elif isinstance(lt, UnitT) and isinstance(rt, UnitT):
                base = "true"
            else:
                base = f"__mer_eq({l}, {r})"
            return base if op == "==" else f"(!{base})"
        if op == "is":
            if isinstance(lt, (ListT, SetT, MapT)) and isinstance(
                rt, (ListT, SetT, MapT)
            ):
                return f"({l} == {r})"
            if isinstance(lt, Prim) and isinstance(rt, Prim) and lt == rt:
                return f"({l} == {r})"
            return f"__mer_eq({l}, {r})"
        if op in ("<", "<=", ">", ">="):
            return f"({l} {op} {r})"
        if op == "+" and (lt == Prim("string") or rt == Prim("string") or t == Prim("string")):
            return f"({l} + {r})"
        if isinstance(t, Prim):
            n = t.name
            if n in INT_NAMES:
                if op in ("+", "-", "*"):
                    fn = {"+": "__mer_add", "-": "__mer_sub", "*": "__mer_mul"}[op]
                    return f"{fn}({l}, {r})"
                if op == "//":
                    return f"__mer_idiv({l}, {r})"
                if op == "%":
                    return f"__mer_pmod({l}, {r})"
                if op == "%%":
                    return f"__mer_tmod({l}, {r})"
                if op == "/":
                    return f"({l} / {r})"
            if n in FLOAT_NAMES:
                if op in ("+", "-", "*"):
                    if n == "f32":
                        return f"float32(float64({l}) {op} float64({r}))"
                    return f"({l} {op} {r})"
                if op == "/":
                    return (
                        f"__mer_fdiv32({l}, {r})"
                        if n == "f32"
                        else f"__mer_fdiv({l}, {r})"
                    )
                if op == "//":
                    return (
                        f"__mer_ftrunc_div32({l}, {r})"
                        if n == "f32"
                        else f"__mer_ftrunc_div({l}, {r})"
                    )
                if op == "%":
                    return (
                        f"__mer_fpmod32({l}, {r})"
                        if n == "f32"
                        else f"__mer_fpmod({l}, {r})"
                    )
                if op == "%%":
                    return (
                        f"__mer_ftmod32({l}, {r})"
                        if n == "f32"
                        else f"__mer_ftmod({l}, {r})"
                    )
        if op == "//":
            return f"__mer_idiv({l}, {r})"
        if op == "%":
            return f"__mer_pmod({l}, {r})"
        if op == "%%":
            return f"__mer_tmod({l}, {r})"
        return f"({l} {op} {r})"

    # ------------------------------------------------------------ builtins
    def builtin_type_args(self, e: ir.CallBuiltinExpr) -> list:
        name = e.name
        args = e.args
        elem_of_list = None
        if args and isinstance(args[0].type, ListT):
            elem_of_list = args[0].type.elem
        map_kv = None
        if args and isinstance(args[0].type, MapT):
            map_kv = (args[0].type.key, args[0].type.value)
        set_elem = None
        if args and isinstance(args[0].type, SetT):
            set_elem = args[0].type.elem

        list1 = {
            "list_len", "list_push", "list_pop", "list_insert",
            "list_remove_at", "list_contains", "list_index_of", "list_slice",
            "list_concat", "list_reverse", "list_sort", "list_clear",
            "list_filter", "list_find", "list_any", "list_all",
            "list_reduce1", "list_join", "list_index_unchecked",
        }
        if name in list1:
            if elem_of_list is not None:
                return [elem_of_list]
            if name in ("list_pop", "list_find", "list_remove_at") and isinstance(e.type, MaybeT):
                return [e.type.inner]
            if name == "list_map" and isinstance(e.type, ListT):
                return [e.type.elem]
            return []
        if name == "list_map":
            t = elem_of_list
            u = e.type.elem if isinstance(e.type, ListT) else None
            if u is None and len(args) > 1 and isinstance(args[1].type, FuncT):
                u = args[1].type.ret
            if t is not None and u is not None:
                return [t, u]
            return []
        if name == "list_reduce":
            t = elem_of_list
            u = args[1].type if len(args) > 1 else None
            if isinstance(u, UnknownT):
                u = e.type
            if t is not None and u is not None:
                return [t, u]
            return []
        map_names = {
            "map_len", "map_get", "map_set", "map_has", "map_delete",
            "map_keys", "map_values", "map_entries", "map_clear",
        }
        if name in map_names:
            if map_kv is not None:
                return [map_kv[0], map_kv[1]]
            return []
        set_names = {
            "set_len", "set_add", "set_remove", "set_has", "set_clear",
            "set_union", "set_intersection", "set_difference",
        }
        if name in set_names:
            if set_elem is not None:
                return [set_elem]
            if isinstance(e.type, SetT):
                return [e.type.elem]
            return []
        if name == "sum":
            if elem_of_list is not None:
                return [elem_of_list]
            if isinstance(e.type, Prim):
                return [e.type]
            return []
        if name == "sorted":
            if elem_of_list is not None:
                return [elem_of_list]
            if isinstance(e.type, ListT):
                return [e.type.elem]
            return []
        return []

    def builtin(self, e: ir.CallBuiltinExpr) -> str:
        name = e.name
        args = [self.expr(a) for a in e.args]
        if name == "print":
            return f"__mer_print({', '.join(args)})"
        if name == "len":
            return f"__mer_len({args[0]})"
        if name == "range":
            if len(args) == 1:
                return f"__mer_range1({args[0]})"
            if len(args) == 2:
                return f"__mer_range2({args[0]}, {args[1]})"
            return f"__mer_range3({args[0]}, {args[1]}, {args[2]})"
        if name == "abs":
            at = e.args[0].type if e.args else UnknownT()
            code = args[0] if args else "0"
            if isinstance(at, Prim):
                if at.name in ("i8", "i16", "i32", "i64"):
                    return f"__mer_abs_{at.name}({code})"
                if at.name in ("u8", "u16", "u32", "u64"):
                    return code
                if at.name == "f64":
                    return f"math.Abs({code})"
                if at.name == "f32":
                    return f"float32(math.Abs(float64({code})))"
            return f"math.Abs(__mer_to_float({code}))"
        if name in ("min", "max"):
            helper = "__mer_min2" if name == "min" else "__mer_max2"
            lhelper = "__mer_min_list" if name == "min" else "__mer_max_list"
            if len(args) == 1:
                at = e.args[0].type
                if isinstance(at, ListT):
                    t = at.elem
                elif isinstance(e.type, Prim):
                    t = e.type
                else:
                    t = UnknownT()
                return f"{lhelper}[{go_type(t)}]({args[0]})"
            if len(args) >= 2:
                if isinstance(e.args[0].type, Prim):
                    t = e.args[0].type
                elif isinstance(e.type, Prim):
                    t = e.type
                else:
                    t = UnknownT()
                acc = args[0]
                for a in args[1:]:
                    acc = f"{helper}[{go_type(t)}]({acc}, {a})"
                return acc
            return "0"
        if name == "to_string":
            return f"__mer_to_string({args[0]})"
        if name == "to_int":
            return f"__mer_to_int({args[0]})"
        if name == "to_float":
            return f"__mer_to_float({args[0]})"
        if name == "to_bool":
            return f"__mer_to_bool({args[0]})"
        if name == "ord":
            return f"__mer_ord({args[0]})"
        if name == "chr":
            return f"__mer_chr({args[0]})"
        if name == "all":
            return f"__mer_all({args[0]})"
        if name == "any":
            return f"__mer_any({args[0]})"
        tas = self.builtin_type_args(e)
        if tas:
            targs = ", ".join(go_type(t) for t in tas)
            return f"__mer_{name}[{targs}]({', '.join(args)})"
        return f"__mer_{name}({', '.join(args)})"


def emit(module: ir.Module) -> str:
    return GoEmitter(module).emit()
