"""A statement-level parser for POORIA source (language spec 0.1).

It recovers exactly what the tooling needs from a program that the real
compiler accepts: imports, function signatures, statement start offsets and
`if` arms. Expressions are skipped token by token, except that anonymous
functions inside them are entered. It is not a validator: anything it cannot
follow raises SourceError and the caller defers to `por check`.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass, field

KEYWORDS = frozenset(
    "use type function native as let fix be set to if then else while do for in from by "
    "return break continue raise attempt rescue end and or not true false nil".split()
)

TOKEN = re.compile(
    r"""(?P<ws>[ \t\r\n]+)
      |(?P<comment>\#[^\n]*)
      |(?P<number>0[xX][0-9a-fA-F][0-9a-fA-F_]*
                 |[0-9][0-9_]*(?:\.[0-9][0-9_]*)?(?:[eE][+-]?[0-9][0-9_]*)?)
      |(?P<word>[A-Za-z_][A-Za-z0-9_]*)
      |(?P<string>"(?:[^"\\]|\\.)*")
      |(?P<member>\.(?=[A-Za-z_]))
      |(?P<stop>\.)
      |(?P<op>==|!=|<=|>=|[-+*/%()\[\]{},:<>])""",
    re.X | re.S,
)


class SourceError(Exception):
    def __init__(self, message, line):
        super().__init__(message)
        self.line = line


@dataclass
class Token:
    kind: str  # keyword text, operator text, or: ident number string member stop eof
    text: str
    start: int
    end: int


@dataclass
class Use:
    name: str | None  # `use Name.`
    path: str | None  # `use "path".`
    line: int
    start: int  # extent of the operand, for rewriting
    end: int


@dataclass
class Function:
    name: str
    params: list  # [(name, type text)]
    returns: str | None
    line: int
    end_line: int
    body: int  # offset just after the signature
    generic: bool = False
    end: int = 0  # offset of the closing `end`
    exits: list = field(default_factory=list)  # [(return start, value start or None, end)]


@dataclass
class Arm:
    offset: int
    line: int
    implicit: bool  # an `if` without `else`: the arm must be materialised


@dataclass
class Module:
    text: str
    uses: list = field(default_factory=list)
    functions: list = field(default_factory=list)  # top level only
    all_functions: list = field(default_factory=list)
    natives: set = field(default_factory=set)
    names: set = field(default_factory=set)  # every top-level name
    statements: list = field(default_factory=list)  # [(offset, line)]
    arms: list = field(default_factory=list)
    comments: dict = field(default_factory=dict)  # line -> text, own-line comments only


def string_value(literal):
    """Decode a POORIA string literal."""
    table = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
    return re.sub(r"\\(.)", lambda m: table.get(m[1], m[0]), literal[1:-1], flags=re.S)


def quote(text):
    """Encode text as a POORIA string literal."""
    out = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return '"' + out.replace("\t", "\\t").replace("\r", "\\r") + '"'


class _Parser:
    def __init__(self, text):
        self.text = text
        self.starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self.module = Module(text)
        self.tokens = []
        pos = 0
        while pos < len(text):
            m = TOKEN.match(text, pos)
            if not m:
                raise SourceError(f"unexpected character {text[pos]!r}", self.line(pos))
            kind = m.lastgroup
            if kind == "comment":
                line = self.line(pos)
                if not text[self.starts[line - 1]:pos].strip():
                    self.module.comments[line] = m[0].rstrip("\r")
            elif kind != "ws":
                if kind == "word":
                    kind = m[0] if m[0] in KEYWORDS else "ident"
                elif kind == "op":
                    kind = m[0]
                self.tokens.append(Token(kind, m[0], m.start(), m.end()))
            pos = m.end()
        self.tokens.append(Token("eof", "", len(text), len(text)))
        self.i = 0
        self.enclosing = []  # functions around the current statement

    def line(self, offset):
        return bisect_right(self.starts, offset)

    @property
    def cur(self):
        return self.tokens[self.i]

    def take(self, *kinds):
        tok = self.cur
        if kinds and tok.kind not in kinds:
            raise SourceError(
                f"expected {' or '.join(kinds)}, found {tok.text or 'end of file'!r}",
                self.line(tok.start),
            )
        if tok.kind != "eof":
            self.i += 1
        return tok

    def accept(self, kind):
        if self.cur.kind == kind:
            return self.take()
        return None

    # ---- pieces

    def type_text(self):
        start = self.take("ident").start
        while self.accept("member"):
            self.take("ident")
        if self.accept("["):
            self.type_text()
            while self.accept(","):
                self.type_text()
            self.take("]")
        return re.sub(r"\s+", "", self.text[start:self.tokens[self.i - 1].end])

    def generics(self):
        if not self.accept("["):
            return False
        while self.take("ident", ",", "]").kind != "]":
            pass
        return True

    def signature(self):
        self.take("(")
        params = []
        while not self.accept(")"):
            if params:
                self.take(",")
            name = self.take("ident").text
            self.take("as")
            params.append((name, self.type_text()))
        return params, (self.type_text() if self.accept("as") else None)

    def expression(self, *stops):
        """Skip an expression and consume the token that terminates it."""
        depth = 0
        while True:
            tok = self.cur
            if depth == 0 and tok.kind in stops:
                return self.take()
            if tok.kind == "function":
                self.take()
                self.function("", tok, False)
                continue
            if tok.kind in "([{":
                depth += 1
            elif tok.kind in ")]}":
                depth -= 1
            elif tok.kind in KEYWORDS - {"and", "or", "not", "true", "false", "nil"} or (
                tok.kind in ("eof", "stop")
            ):
                depth = -1
            if depth < 0:
                raise SourceError(f"unexpected {tok.text or 'end of file'!r} in expression",
                                  self.line(tok.start))
            self.take()

    def function(self, name, start, generic):
        params, returns = self.signature()
        body = self.tokens[self.i - 1].end
        fn = Function(name, params, returns, self.line(start.start), 0, body, generic)
        self.module.all_functions.append(fn)
        self.enclosing.append(fn)
        self.block("end")
        self.enclosing.pop()
        fn.end = self.take("end").start
        fn.end_line = self.line(fn.end)
        return fn

    def block(self, *ends):
        while self.cur.kind not in ends:
            self.statement()

    def statement(self):
        tok = self.cur
        if tok.kind == "function":
            self.take()
            name = self.take("ident").text
            return self.function(name, tok, self.generics())
        self.module.statements.append((tok.start, self.line(tok.start)))
        if tok.kind in ("let", "fix"):
            self.take()
            name = self.take("ident").text
            if self.accept("as"):
                self.type_text()
            self.take("be")
            self.expression("stop")
            return name
        if tok.kind == "set":
            self.take()
            self.expression("to")
            self.expression("stop")
        elif tok.kind == "if":
            while True:
                self.take("if")
                then = self.expression("then")
                self.module.arms.append(Arm(then.end, self.line(then.start), False))
                self.block("else", "end")
                other = self.accept("else")
                if not other:
                    self.module.arms.append(Arm(self.cur.start, self.line(tok.start), True))
                    break
                if self.cur.kind == "if":
                    continue
                self.module.arms.append(Arm(other.end, self.line(other.start), False))
                self.block("end")
                break
            self.take("end")
        elif tok.kind == "while":
            self.take()
            self.expression("do")
            self.block("end")
            self.take("end")
        elif tok.kind == "for":
            self.take()
            self.take("ident")
            if self.take("in", "from").kind == "from":
                self.expression("to")
                if self.expression("by", "do").kind == "by":
                    self.expression("do")
            else:
                self.expression("do")
            self.block("end")
            self.take("end")
        elif tok.kind == "attempt":
            self.take()
            self.block("rescue")
            self.take("rescue")
            if self.cur.kind == "ident" and self.tokens[self.i + 1].kind == "as":
                self.take()
                self.take()
                self.type_text()
            self.block("end")
            self.take("end")
        elif tok.kind == "return":
            self.take()
            value = None if self.cur.kind == "stop" else self.cur.start
            stop = self.expression("stop")
            if self.enclosing:
                self.enclosing[-1].exits.append((tok.start, value, stop.end))
        elif tok.kind in ("break", "continue", "raise"):
            self.take()
            self.expression("stop")
        else:
            self.expression("stop")
        return None

    def program(self):
        mod = self.module
        while self.cur.kind != "eof":
            tok = self.cur
            if tok.kind == "use":
                self.take()
                name = self.take("ident", "string")
                is_path = name.kind == "string"
                mod.uses.append(Use(None if is_path else name.text,
                                    string_value(name.text) if is_path else None,
                                    self.line(tok.start), name.start, name.end))
                self.take("stop")
            elif tok.kind == "type":
                self.take()
                mod.names.add(self.take("ident").text)
                self.generics()
                self.take("{")
                while self.take().kind != "}":
                    if self.cur.kind == "eof":
                        raise SourceError("unterminated type declaration", self.line(tok.start))
            elif tok.kind == "native":
                self.take()
                name = self.take("ident").text
                mod.natives.add(name)
                mod.names.add(name)
                self.signature()
                self.take("stop")
            else:
                item = self.statement()
                if isinstance(item, Function):
                    mod.functions.append(item)
                    mod.names.add(item.name)
                elif item:
                    mod.names.add(item)
        return mod


def parse(text):
    try:
        return _Parser(text).program()
    except RecursionError:
        raise SourceError("nested too deeply for the test tooling", 1) from None


def read_source(path):
    """Read a file so that writing it back reproduces the same bytes."""
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def write_source(path, text):
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(text)
