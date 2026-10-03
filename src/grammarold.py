# from pydantic.dataclasses import dataclass
#
#
# type Start = FunctionDefinition | Ok
#
#
# @dataclass
# class Ok:
#     ok = "ok"
#
#
# @dataclass
# class ExpressionBody:
#     open = "{"
#     # todo add list of expressions here
#     # exprs: list[...]
#     close = "}"
#
#
# @dataclass
# class FunctionArgs:
#     open = "("
#     # todo add args in here
#     # args: list[...]
#     close = ")"
#
#
# @dataclass
# class FunctionDefinition:
#     fn = "fn"
#     name = "main"
#     args: FunctionArgs
#     body: ExpressionBody
