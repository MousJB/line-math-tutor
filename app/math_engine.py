"""Deterministic maths: parsing, solving and grading. No LLM involved.

SymPy's parser uses eval() internally, so student text only reaches it after a strict whitelist.
"""
import re
import unicodedata
from dataclasses import asdict, dataclass

import sympy
from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application, parse_expr,
                                        standard_transformations)

X = sympy.Symbol("x", real=True)
_TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor)
_SAFE = re.compile(r"[0-9x+\-*/^()]+")
_MATH = re.compile(r"[0-9x+\-*/^()=\s]*[0-9x)][0-9x+\-*/^()=\s]*")


class Unsupported(ValueError):
    pass


def normalize(text: str) -> str:
    text = text.replace("²", "^2").replace("³", "^3")  # NFKC would turn x² into x2
    text = unicodedata.normalize("NFKC", text)
    return text.translate(str.maketrans({"−": "-", "ー": "-", "–": "-", "×": "*", "÷": "/", "X": "x", "ｘ": "x"}))


def parse(source: str) -> sympy.Expr:
    text = re.sub(r"\s+", "", source).replace("**", "^")
    if not text or len(text) > 60 or not _SAFE.fullmatch(text):
        raise Unsupported("使えない文字が含まれるか、式が長すぎます")
    # Block expressions that are cheap to type and expensive to evaluate.
    if re.search(r"\d{7,}|\^(?![0-9](?![0-9^]))|\)\^[5-9]", text) or text.count("^") > 4:
        raise Unsupported("数か指数が大きすぎます")
    try:
        expr = parse_expr(text, local_dict={"x": X}, transformations=_TRANSFORMS)
    except Exception as exc:  # noqa: BLE001 - the parser raises many types
        raise Unsupported("式を読み取れませんでした") from exc
    if not isinstance(expr, sympy.Expr) or expr.free_symbols - {X} or expr.has(sympy.zoo, sympy.nan):
        raise Unsupported("この式は扱えません")
    return expr


@dataclass
class Problem:
    kind: str  # equation | derivative | expand | factor
    source: str  # the expression as typed, normalized
    solutions: list  # equation: roots as strings; otherwise [result]

    def to_dict(self) -> dict:
        return asdict(self)


def read_problem(message: str) -> Problem | None:
    """None when the message does not look like a problem at all."""
    text = normalize(message)
    kind = ("derivative" if "微分" in text else "expand" if "展開" in text
            else "factor" if "因数分解" in text else "equation" if "=" in text else None)
    if kind is None:
        return None
    candidates = [m.strip() for m in _MATH.findall(text) if "x" in m]
    if not candidates:
        return None
    source = max(candidates, key=len)
    source = re.sub(r"^(?:y|f\(x\))\s*=|^=", "", source).strip()

    if kind == "equation":
        if source.count("=") != 1:
            raise Unsupported("方程式は「=」を1つにしてください")
        left, right = (parse(side) for side in source.split("="))
        poly = sympy.expand(left - right)
        if not poly.is_polynomial(X) or sympy.degree(poly, X) not in (1, 2):
            raise Unsupported("1次方程式と2次方程式に対応しています")
        roots = sorted(sympy.solveset(poly, X, domain=sympy.S.Reals), key=float)
        return Problem(kind, source, [str(r) for r in roots])

    expr = parse(source)
    result = {"derivative": lambda: sympy.diff(expr, X), "expand": lambda: sympy.expand(expr),
              "factor": lambda: sympy.factor(expr)}[kind]()
    if kind == "factor" and not _is_factored(result):
        raise Unsupported("この式は有理数の範囲で因数分解できません")
    return Problem(kind, source, [str(result)])


def _is_factored(expr: sympy.Expr) -> bool:
    if isinstance(expr, sympy.Pow):
        return True
    if not isinstance(expr, sympy.Mul):
        return False
    return sum(1 for a in expr.args if a.free_symbols) + sum(a.is_Number and abs(a) != 1 for a in expr.args) >= 2


def _value(token: str) -> sympy.Expr:
    """A numeric answer such as 3, -1/2 or 0.5."""
    if not re.fullmatch(r"-?\d{1,6}(?:[./]\d{1,6})?", token):
        raise Unsupported("数値を読み取れませんでした")
    try:
        return sympy.Rational(token)
    except (ValueError, ZeroDivisionError, TypeError) as exc:
        raise Unsupported("数値を読み取れませんでした") from exc


def grade(problem: Problem, message: str) -> str | None:
    """'correct', 'partial', 'incorrect', or None when the message is not an answer."""
    text = normalize(message).strip().rstrip("。.!！")
    if problem.kind == "equation":
        if re.search(r"(実数)?解(は)?(な[いし]|ありません)", text):
            return "correct" if not problem.solutions else "incorrect"
        body = re.sub(r"または|又は", ",", text)  # before "は" is stripped as a particle
        body = re.sub(r"答え|は|です|だと思う|かな|[?？]", " ", body)
        body = re.sub(r"x\s*=", " ", body)
        tokens = [t for t in re.split(r"と|,|、|\s+|or", body) if t]
        if not tokens:
            return None
        values = set()
        for token in tokens:
            try:
                if token.startswith("±"):
                    values |= {_value(token[1:]), -_value(token[1:])}
                else:
                    values.add(_value(token))
            except Unsupported:
                return None
        expected = {sympy.sympify(s) for s in problem.solutions}  # our own solver output, not user text
        if values == expected:
            return "correct"
        return "partial" if values < expected else "incorrect"

    body = re.sub(r"^(答えは|答え|f'\(x\)\s*=|y'\s*=)", "", text).strip()
    body = re.sub(r"(です|だと思います|だと思う|かな)?[?？]?$", "", body)
    try:
        answer = parse(body)
    except Unsupported:
        return None
    expected = _own(problem.solutions[0])
    if sympy.simplify(answer - expected) != 0:
        return "incorrect"
    # Equivalent is not enough: the requested form matters.
    typed = parse_expr(re.sub(r"\s+", "", body), local_dict={"x": X}, transformations=_TRANSFORMS, evaluate=False)
    if problem.kind == "factor" and not isinstance(typed, (sympy.Mul, sympy.Pow)):
        return "partial"
    if problem.kind == "expand" and "(" in body:
        return "partial"
    return "correct"


def answer_text(problem: Problem) -> str:
    pretty = [s.replace("**", "^").replace("*", "") for s in problem.solutions]
    if problem.kind == "equation":
        return "実数解なし" if not pretty else "x = " + ", ".join(pretty)
    return pretty[0]


def leaks(problem: Problem, hint: str) -> bool:
    """Does this hint give the answer away?"""
    flat = re.sub(r"[\s*$\\{}]", "", normalize(hint)).replace("left", "").replace("right", "")
    if problem.kind == "equation":
        for root in problem.solutions:
            r = re.escape(root)
            if re.search(rf"(?:x(?:=|は|が)|(?:答え|解)(?:は|が|=|:)){r}(?![\d/.^x])", flat):
                return True
        if not problem.solutions:
            return bool(re.search(r"解(を|は|が)?(持たな|持ちません|もたな|もちません|な[いし]|ありません|存在しな|存在しません)", flat))
        # Showing a linear factor for every root of a quadratic hands over the answer, in any order.
        if len(problem.solutions) == 2 and all("/" not in r and r.lstrip("-").isdigit() for r in problem.solutions):
            return all(f"(x{-int(r):+d})" in flat for r in problem.solutions if int(r))                  and any(int(r) for r in problem.solutions)
        return False
    expected = _own(problem.solutions[0])
    if problem.kind == "factor":  # every factor shown, in any order
        factors = [_flatten(f) for f in sympy.Mul.make_args(expected) if f.free_symbols]
        if len(factors) > 1:
            return all(f"({f})" in flat for f in factors)
    return _flatten(expected) in flat


def _own(expression: str) -> sympy.Expr:
    """Re-reads our own solver output (never user text) with the same real symbol x."""
    return sympy.sympify(expression, locals={"x": X})


def _flatten(expr: sympy.Expr) -> str:
    return str(expr).replace("**", "^").replace("*", "").replace(" ", "")
