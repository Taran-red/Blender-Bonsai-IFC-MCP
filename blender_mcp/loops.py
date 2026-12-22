"""Loops in jobs: `repeat` and `grid` features, expanded into ordinary features before a job is validated and hashed.

    {"op": "repeat", "for": {"i": [0, 5], "j": [0, 3]}, "features": [
        {"op": "wall", "name": "W{i}-{j}", "start_mm": [{"expr": "i*6000"}, {"expr": "j*4000"}], ..., "as": "w_{i}_{j}"}]}

Inside a loop body:
- `{"expr": "<arithmetic>"}` anywhere a value goes is replaced by the number it evaluates to;
- `{...}` inside any string (names, aliases, references, selectors) is replaced by the value of the expression in it;
  write `{{` and `}}` for literal braces.

Expressions are evaluated by the small parser below (numbers, names, + - * / // %, parentheses and a few functions).
Nothing is ever passed to Python's eval. The worker and the verifier only ever see the expanded job.
"""
import copy
import math
import re
from functools import lru_cache

MAX_FEATURES = 5000          # features in a job after expansion
MAX_ITERATIONS = 50000       # loop iterations in a job, empty ones included (bounds the work of expanding)
MAX_EXPR = 200               # characters in one expression
MAX_DEPTH = 32               # nesting in one expression
MAX_ABS = 1e12               # largest value an expression may produce
LOOP_OPS = ("repeat", "grid")
VAR = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")


class ExpandError(ValueError):
    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = problems


class ExprError(ValueError):
    pass


# ---------------------------------------------------------------- expressions

def _letter(n):
    """0 -> A, 25 -> Z, 26 -> AA (grid line names)."""
    n = _as_int(n, "letter()")
    if n < 0:
        raise ExprError("letter() needs a number of 0 or more")
    out = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _pick(i, *values):
    i = _as_int(i, "pick()")
    if not values:
        raise ExprError("pick(i, a, b, ...) needs at least one value after the index")
    if not 0 <= i < len(values):
        raise ExprError(f"pick() index {i} is outside 0..{len(values) - 1}")
    return values[i]


def _trig(fn, name):
    """sin/cos/tan of an angle in degrees, exact at the right angles (cos(90) is 0, not 6e-17)."""
    def f(a):
        a = _num(a, f"{name}()")
        if name == "tan" and a % 180 == 90:
            raise ExprError(f"tan({a:g}) has no value")
        return round(fn(math.radians(a % 360)), 12)
    return f


def _sqrt(a):
    if _num(a, "sqrt()") < 0:
        raise ExprError(f"sqrt() needs a number of 0 or more, got {a:g}")
    return math.sqrt(a)


FUNCTIONS = {
    "min": (1, None, lambda *a: min(_nums(a, "min()"))),
    "max": (1, None, lambda *a: max(_nums(a, "max()"))),
    "abs": (1, 1, lambda a: abs(_num(a, "abs()"))),
    "round": (1, 1, lambda a: math.floor(_num(a, "round()") + 0.5)),
    "floor": (1, 1, lambda a: math.floor(_num(a, "floor()"))),
    "ceil": (1, 1, lambda a: math.ceil(_num(a, "ceil()"))),
    "pick": (2, None, _pick),
    "letter": (1, 1, _letter),
    "sin": (1, 1, _trig(math.sin, "sin")),
    "cos": (1, 1, _trig(math.cos, "cos")),
    "tan": (1, 1, _trig(math.tan, "tan")),
    "sqrt": (1, 1, _sqrt),
}
RESERVED = set(FUNCTIONS)

TOKEN = re.compile(r"\s*(?:(\d+\.\d*|\.\d+|\d+)|([A-Za-z_][A-Za-z0-9_]*)|(//|[-+*/%(),]))")


def _num(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ExprError(f"{what} needs a number, got {v!r}")
    return v


def _nums(values, what):
    return [_num(v, what) for v in values]


def _as_int(v, what):
    v = _num(v, what)
    if isinstance(v, float):
        if not v.is_integer():
            raise ExprError(f"{what} needs a whole number, got {v!r}")
        v = int(v)
    return v


def _tidy(v):
    """Whole floats become ints (750.0 -> 750), so names and numbers read naturally."""
    if isinstance(v, float) and v.is_integer() and abs(v) < 2 ** 53:
        return int(v)
    return v


def _tokens(text):
    pos, out = 0, []
    text = text.rstrip()
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise ExprError(f"unexpected {text[pos:].strip()[:10]!r} at character {pos + 1}")
        num, name, op = m.groups()
        if num is not None:
            out.append(("num", float(num) if "." in num else int(num)))
        elif name is not None:
            if name != name.lower():
                raise ExprError(f"names are lowercase: {name!r}")
            out.append(("name", name))
        else:
            out.append(("op", op))
        pos = m.end()
    return out


@lru_cache(maxsize=4096)
def parse(text: str):
    """Parse an arithmetic expression into a small tree of tuples (cached). Raises ExprError."""
    if not isinstance(text, str) or not text.strip():
        raise ExprError("empty expression")
    if len(text) > MAX_EXPR:
        raise ExprError(f"expression longer than {MAX_EXPR} characters")
    toks = _tokens(text)
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else ("end", None)

    def take(kind=None, value=None):
        nonlocal pos
        tok = peek()
        if (kind and tok[0] != kind) or (value and tok[1] != value):
            want = value or kind
            got = "the end" if tok[0] == "end" else repr(tok[1])
            raise ExprError(f"expected {want!r} but found {got}")
        pos += 1
        return tok

    def expr(depth):
        if depth > MAX_DEPTH:
            raise ExprError("expression nested too deeply")
        node = term(depth)
        while peek() in (("op", "+"), ("op", "-")):
            node = (take()[1], node, term(depth))
        return node

    def term(depth):
        node = unary(depth)
        while peek()[0] == "op" and peek()[1] in ("*", "/", "//", "%"):
            node = (take()[1], node, unary(depth))
        return node

    def unary(depth):
        if peek() in (("op", "-"), ("op", "+")):
            sign = take()[1]
            inner = unary(depth + 1)
            return ("neg", inner) if sign == "-" else inner
        return atom(depth)

    def atom(depth):
        kind, value = peek()
        if kind == "num":
            take()
            return ("num", value)
        if kind == "name":
            take()
            if peek() == ("op", "("):
                if value not in FUNCTIONS:
                    raise ExprError(f"unknown function {value}() (known: {', '.join(sorted(FUNCTIONS))})")
                take("op", "(")
                args = [expr(depth + 1)]
                while peek() == ("op", ","):
                    take()
                    args.append(expr(depth + 1))
                take("op", ")")
                lo, hi, _ = FUNCTIONS[value]
                if len(args) < lo or (hi is not None and len(args) > hi):
                    raise ExprError(f"{value}() takes {lo if lo == hi else f'{lo} or more'} argument(s), got {len(args)}")
                return ("call", value, tuple(args))
            return ("name", value)
        if (kind, value) == ("op", "("):
            take()
            node = expr(depth + 1)
            take("op", ")")
            return node
        raise ExprError("expected a number, a name or '(' but found " + ("the end" if kind == "end" else repr(value)))

    tree = expr(0)
    if pos != len(toks):
        raise ExprError(f"unexpected {toks[pos][1]!r} after a complete expression")
    return tree


def _eval(node, env):
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "name":
        if node[1] not in env:
            known = ", ".join(sorted(env)) or "none"
            raise ExprError(f"unknown name {node[1]!r} (known here: {known})")
        return env[node[1]]
    if kind == "neg":
        return -_num(_eval(node[1], env), "'-'")
    if kind == "call":
        return FUNCTIONS[node[1]][2](*[_eval(a, env) for a in node[2]])
    a, b = _num(_eval(node[1], env), f"'{kind}'"), _num(_eval(node[2], env), f"'{kind}'")
    if kind in ("/", "//", "%") and b == 0:
        raise ExprError("division by zero")
    return {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b, "/": lambda: a / b,
            "//": lambda: a // b, "%": lambda: a % b}[kind]()


def evaluate(text: str, env: dict):
    """Value of an expression (a number, or a string from letter()/pick() of strings). Raises ExprError."""
    try:
        value = _eval(parse(text), env)
    except OverflowError:  # e.g. a parameter of 1e308 multiplied up
        raise ExprError("a number in the expression is too large") from None
    if isinstance(value, float) and not math.isfinite(value):
        raise ExprError("result is not a finite number")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) > MAX_ABS:
        raise ExprError(f"result {value:g} is larger than {MAX_ABS:g}")
    return _tidy(value)


def interpolate(text: str, env: dict) -> str:
    """Replace every {expression} in a string by its value; {{ and }} are literal braces."""
    out, pos = [], 0
    while pos < len(text):
        ch = text[pos]
        if text.startswith("{{", pos) or text.startswith("}}", pos):
            out.append(ch)
            pos += 2
        elif ch == "{":
            end = text.find("}", pos)
            if end < 0:
                raise ExprError(f"'{{' without a closing '}}' in {text!r} (write {{{{ for a literal brace)")
            out.append(str(evaluate(text[pos + 1:end], env)))
            pos = end + 1
        elif ch == "}":
            raise ExprError(f"'}}' without an opening '{{' in {text!r} (write }}}} for a literal brace)")
        else:
            out.append(ch)
            pos += 1
    return "".join(out)


# ---------------------------------------------------------------- expansion

def has_loops(job) -> bool:
    feats = job.get("features") if isinstance(job, dict) else None
    return isinstance(feats, list) and any(isinstance(f, dict) and f.get("op") in LOOP_OPS for f in feats)


def _is_expr(v):
    return isinstance(v, dict) and len(v) == 1 and "expr" in v


def _find_expr(value, path):
    """Path of the first {"expr": ...} in a value (outside a loop it has no meaning), or None."""
    if _is_expr(value):
        return path
    if isinstance(value, dict):
        for k, v in value.items():
            found = _find_expr(v, f"{path}/{k}")
            if found:
                return found
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found = _find_expr(v, f"{path}/{i}")
            if found:
                return found
    return None


def grid_to_repeat(node: dict) -> dict:
    """A `grid` is a `repeat` over i (along X) and j (along Y). Each point's position, x and y in mm, is looked up per
    iteration from the axis specs kept under "_axes" (internal: never part of a job as written)."""
    x = node["x"]
    y = node.get("y", {"at_mm": [0]})
    rep = {"op": "repeat", "for": {}, "_axes": {}, "features": node["features"]}
    for axis, index, spec in (("x", "i", x), ("y", "j", y)):
        rep["for"][index] = [0, len(spec["at_mm"])] if "at_mm" in spec else [0, spec["count"]]
        rep["_axes"][axis] = (index, spec)
    if "let" in node:
        rep["let"] = node["let"]
    return rep


class _Expander:
    def __init__(self, job):
        self.params = {k: v for k, v in job.get("parameters", {}).items()
                       if isinstance(v, (int, float, str)) and not isinstance(v, bool)}
        self.features, self.origins, self.problems = [], [], []
        self.iterations = 0

    def fail(self, where, message):
        raise ExpandError([f"{where}: {message}"])

    def number(self, value, env, where, what):
        """A loop bound: an integer, {"param": name} or {"expr": "..."}."""
        try:
            if _is_expr(value):
                value = evaluate(value["expr"], {**self.params, **env})
            elif isinstance(value, dict) and "param" in value:
                if value["param"] not in self.params:
                    raise ExprError(f"parameter '{value['param']}' is not declared")
                value = self.params[value["param"]]
            return _as_int(value, what)
        except ExprError as exc:
            self.fail(where, str(exc))

    def measure(self, value, env, where):
        """A grid position or spacing: a number, {"param": name} or {"expr": "..."}, in mm."""
        try:
            if _is_expr(value):
                value = evaluate(value["expr"], {**self.params, **env})
            elif isinstance(value, dict) and "param" in value:
                if value["param"] not in self.params:
                    raise ExprError(f"parameter '{value['param']}' is not declared")
                value = self.params[value["param"]]
            value = _num(value, "a grid position")
            if not abs(value) <= MAX_ABS:  # also refuses inf and nan
                raise ExprError(f"a grid position or spacing must be a number up to {MAX_ABS:g}")
            return value
        except ExprError as exc:
            self.fail(where, str(exc))

    def axis(self, spec, env, where):
        """Position (mm) of grid line k along one axis, as a function of k."""
        if "at_mm" in spec:
            at = [self.measure(v, env, f"{where}/at_mm/{n}") for n, v in enumerate(spec["at_mm"])]
            return lambda k: _tidy(at[k])
        start = self.measure(spec.get("start_mm", 0), env, f"{where}/start_mm")
        step = self.measure(spec["spacing_mm"], env, f"{where}/spacing_mm")
        return lambda k: _tidy(start + k * step)

    def values(self, spec, env, where):
        if isinstance(spec, dict) and "in" in spec:
            return list(spec["in"])
        bounds = [self.number(b, env, where, "a loop bound") for b in spec]
        start, stop, step = (bounds + [1])[:3]
        if step == 0:
            self.fail(where, "the step of a range can't be 0")
        return range(start, stop, step)

    def check_name(self, name, env, where, kind):
        if not VAR.match(name):
            self.fail(where, f"{kind} '{name}' must be lowercase letters, digits and _ (starting with a letter)")
        if name in RESERVED:
            self.fail(where, f"{kind} '{name}' is the name of a function; pick another")
        if name in self.params:
            self.fail(where, f"{kind} '{name}' is also a job parameter; pick another name")
        if name in env:
            self.fail(where, f"{kind} '{name}' is already used by an enclosing loop; pick another name")

    def loop(self, node, env, at, trail):
        op = node["op"]
        where = " → ".join(trail + [at])  # where this loop is in the job as written, for messages
        if op == "grid":
            for axis in ("x", "y"):  # grid point coordinates must not shadow anything either
                if axis in env or axis in self.params:
                    self.fail(where, f"grid defines '{axis}' (and i, j), but '{axis}' is already used "
                                     "by an enclosing loop or a job parameter")
                if axis in node.get("let", {}):
                    self.fail(f"{where}/let/{axis}", f"a grid already defines '{axis}' (the point's position in mm)")
            node = grid_to_repeat(node)
        loops = node["for"]
        names = list(loops)
        for name in names:
            self.check_name(name, env, f"{where}/for/{name}", "loop variable")
        lets = node.get("let", {})
        for name in lets:
            self.check_name(name, {**env, **dict.fromkeys(names), **dict.fromkeys(node.get("_axes", {}))},
                            f"{where}/let/{name}", "let name")
        base = {**self.params, **env}
        axes = {name: (index, self.axis(spec, base, f"{where}/{name}"))
                for name, (index, spec) in node.get("_axes", {}).items()}
        # Size check before anything is made, with every variable at its first value (a later variable's bounds
        # may use an earlier one, e.g. "j": [0, {"expr": "i + 1"}]); the running count catches the rest.
        runs, scope = 1, dict(base)
        for name in names:
            values = self.values(loops[name], scope, f"{where}/for/{name}")
            if len(values) > MAX_FEATURES:
                self.fail(f"{where}/for/{name}", f"this loop would run {len(values):,} times; the limit is "
                                                 f"{MAX_FEATURES:,} (the most features a job can have)")
            runs *= len(values)
            scope[name] = values[0] if len(values) else 0
        room = MAX_FEATURES - len(self.features)
        if runs * len(node["features"]) > room:
            self.fail(where, f"this {op} makes {runs:,} iteration(s) x {len(node['features'])} feature(s) = "
                             f"{runs * len(node['features']):,} features, but only {room:,} more fit under the "
                             f"{MAX_FEATURES:,}-feature limit. Split the work over several jobs.")
        for combo in self.combos(names, loops, base, where):
            scope = {**base, **combo}
            for name, (index, position) in axes.items():
                scope[name] = position(scope[index])
            label = ", ".join(f"{n}={v!r}" if isinstance(v, str) else f"{n}={_tidy(v)}" for n, v in combo.items())
            for name, text in lets.items():
                try:
                    scope[name] = evaluate(text, scope)
                except ExprError as exc:
                    self.fail(f"{where}/let/{name} ({label})", str(exc))
            for k, body in enumerate(node["features"]):
                self.feature(body, scope, f"features/{k}", trail + [f"{at} ({op}, {label})"])

    def combos(self, names, loops, scope, where):
        """Every combination of the loop variables, the first one outermost; a variable's bounds may use the ones
        before it. Bounded: at most MAX_ITERATIONS combinations in the whole job, empty ones included."""
        if not names:
            yield {}
            return
        name = names[0]
        values = self.values(loops[name], scope, f"{where}/for/{name}")
        if len(values) > MAX_FEATURES:
            self.fail(f"{where}/for/{name}", f"this loop would run {len(values):,} times; the limit is {MAX_FEATURES:,}")
        for v in values:
            self.iterations += 1
            if self.iterations > MAX_ITERATIONS:
                self.fail(where, f"the job's loops run more than {MAX_ITERATIONS:,} iterations in all; "
                                 "make the loops smaller")
            for rest in self.combos(names[1:], loops, {**scope, name: v}, where):
                yield {name: v, **rest}

    def feature(self, f, env, where, trail):
        if isinstance(f, dict) and f.get("op") in LOOP_OPS:
            return self.loop(f, env, where, trail)
        if not trail:  # an ordinary top-level feature: kept as written
            found = _find_expr(f, where)
            if found:
                self.fail(found, '{"expr": ...} only works inside a repeat or grid feature; use a number, '
                                 '{"param": ...} or {"sum": [...]} here')
            self.features.append(copy.deepcopy(f))
            self.origins.append(where)
        else:
            origin = " → ".join(trail + [where])
            try:
                self.features.append(self.subst(f, env))
            except ExprError as exc:
                self.fail(origin, str(exc))
            self.origins.append(origin)
        if len(self.features) > MAX_FEATURES:
            self.fail(self.origins[-1], f"the job has more than {MAX_FEATURES:,} features after expanding its loops")

    def subst(self, value, env):
        if _is_expr(value):
            result = evaluate(value["expr"], env) if isinstance(value["expr"], str) else None
            if result is None:
                raise ExprError('"expr" must be a string such as "i*6000"')
            if isinstance(result, str):
                raise ExprError(f"expr {value['expr']!r} gives the text {result!r}, not a number "
                                "(put text in a string: \"{...}\")")
            return result
        if isinstance(value, dict):
            return {self.subst(k, env): self.subst(v, env) for k, v in value.items()}
        if isinstance(value, list):
            return [self.subst(v, env) for v in value]
        if isinstance(value, str) and ("{" in value or "}" in value):
            return interpolate(value, env)
        return value


def expand(job: dict) -> tuple[dict, list[str]]:
    """Return (job with every repeat/grid expanded, origin of each expanded feature).

    The origin of a feature is where it came from in the job as written: "features/3", or for a feature made by a
    loop, e.g. "features/2 (repeat, i=1, j=0) → features/0". Raises ExpandError with readable problems."""
    ex = _Expander(job)
    for name, value in (("outputs", job.get("outputs")), ("validation", job.get("validation"))):
        found = _find_expr(value, name)
        if found:
            ex.fail(found, '{"expr": ...} only works inside a repeat or grid feature')
    for i, f in enumerate(job["features"]):
        ex.feature(f, {}, f"features/{i}", [])
    # Aliases made by a loop must differ per iteration ("as": "col_{i}_{j}"), or the second one collides.
    seen = {}
    for f, origin in zip(ex.features, ex.origins):
        alias = f.get("as") if isinstance(f, dict) else None
        if not isinstance(alias, str):
            continue
        if alias in seen and "→" in origin:
            first = seen[alias]
            hint = ' Put the loop variables in it, e.g. "as": "col_{i}_{j}".' if "→" in first else ""
            ex.problems.append(f"{origin}: alias '{alias}' is also made by {first}: an alias made inside a loop "
                               f"must be different in every iteration.{hint}")
        seen.setdefault(alias, origin)
    if ex.problems:
        raise ExpandError(ex.problems)
    out = dict(job)
    out["features"] = ex.features
    return out, ex.origins
