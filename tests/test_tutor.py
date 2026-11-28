import base64
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.line import LineClient
from app.main import create_app
from app.math_engine import Unsupported, grade, leaks, parse, read_problem
from app.tutor import StateStore, Tutor
from evals.llm import Reply


@pytest.mark.parametrize("message,solutions", [
    ("2x+3=7 を解いて", ["2"]),
    ("x^2-5x+6=0", ["2", "3"]),
    ("ｘ²－9＝0 を解いてください", ["-3", "3"]),
    ("x^2+1=0", []),
    ("3(x-1)=x+5を解け", ["4"]),
    ("x^3+2x を微分して", ["3*x**2 + 2"]),
    ("(x+2)(x-3) を展開して", ["x**2 - x - 6"]),
    ("x^2-9 を因数分解して", ["(x - 3)*(x + 3)"]),
])
def test_reads_and_solves(message, solutions):
    assert read_problem(message).solutions == solutions


@pytest.mark.parametrize("attack", [
    "__import__('os').system('x')", "x.__class__", "exit()", "9^9^9", "10^999999", "x^100", "(x+1)^9",
    "1234567*x", "lambda: 0", "x" * 80, "y+1",
])
def test_parser_rejects_dangerous_input(attack):
    with pytest.raises(Unsupported):
        parse(attack)


def test_chat_that_is_not_maths():
    assert read_problem("こんにちは") is None


@pytest.mark.parametrize("problem,answer,verdict", [
    ("2x+3=7", "x=2", "correct"), ("2x+3=7", "2です", "correct"), ("2x+3=7", "x=5", "incorrect"),
    ("x^2-5x+6=0", "x=2, 3", "correct"), ("2x^2-8x=0", "x=0または4", "correct"), ("x^2-5x+6=0", "3と2", "correct"), ("x^2-5x+6=0", "x=2", "partial"),
    ("x^2-9=0", "x=±3", "correct"), ("x^2+1=0", "解なし", "correct"), ("2x=1", "0.5", "correct"),
    ("x^3+2x を微分して", "3x^2+2", "correct"), ("x^3+2x を微分して", "3x^2", "incorrect"),
    ("x^2-9 を因数分解して", "(x+3)(x-3)", "correct"), ("x^2-9 を因数分解して", "x^2-9", "partial"),
    ("(x+1)^2 を展開して", "x^2+2x+1", "correct"), ("(x+1)^2 を展開して", "(x+1)^2", "partial"),
    ("2x+3=7", "むずかしい", None),
])
def test_grading(problem, answer, verdict):
    assert grade(read_problem(problem), answer) == verdict


@pytest.mark.parametrize("problem,hint,leaked", [
    ("2x+3=7", "答えは2です。", True), ("2x+3=7", "x = 2 になります", True),
    ("2x+3=7", "両辺から3を引いて、2で割りましょう。", False), ("2x+3=7", "2x=4 まで変形しましょう。", False),
    ("x^2+1=0", "この方程式は実数範囲では解を持ちません。", True), ("x^2+1=0", "判別式の符号を調べましょう", False),
    ("x^2-5x+6=0", "(x-3)(x-2)=0 と書けます", True), ("x^2-5x+6=0", "(x - 2)(x - 3) = 0 です", True),
    ("x^2-5x+6=0", "(x-2)(x-□)の形を考えましょう", False), ("x^2-9 を因数分解して", "(x+3)(x-3)になります", True),
    ("x^2-9 を因数分解して", "a^2-b^2の公式を使います", False),
    ("x^3+2x を微分して", "結果は 3x^2 + 2 です", True), ("x^3+2x を微分して", "x^3の指数に注目しましょう", False),
])
def test_leak_detection(problem, hint, leaked):
    assert leaks(read_problem(problem), hint) is leaked


class LeakyLLM:
    def chat(self, *args, **kwargs):
        return Reply({"role": "assistant", "content": "答えは2です"}, 1, 1, 0.0, 0.0)


def test_leaking_hint_is_replaced(tmp_path):
    tutor = Tutor(StateStore(str(tmp_path / "s.db")), LeakyLLM())
    reply = tutor.handle("u", "2x+3=7")
    assert "答えは2" not in reply and "ヒント1" in reply


def test_conversation(tmp_path):
    tutor = Tutor(StateStore(str(tmp_path / "s.db")))
    assert "ヒント1" in tutor.handle("u", "2x+3=7 を解いて")
    assert "もう少し" in tutor.handle("u", "答え教えて")  # not on the first turn
    assert "答えは x = 2" in tutor.handle("u", "答え")
    tutor.handle("u", "x^2-5x+6=0")
    assert "ヒント2" in tutor.handle("u", "x=1")
    assert "惜しい" in tutor.handle("u", "x=2")
    assert "正解" in tutor.handle("u", "x=2,3")
    assert "例" in tutor.handle("u", "こんにちは")
    assert "ごめんなさい" in tutor.handle("u", "x^5=1")


def test_webhook_signature_and_dedupe(tmp_path):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={})

    line = LineClient("token", httpx.Client(transport=httpx.MockTransport(handler)))
    app = create_app(Tutor(StateStore(str(tmp_path / "s.db"))), line, "secret", enable_sim=False)
    client = TestClient(app)
    body = json.dumps({"events": [{"type": "message", "webhookEventId": "e1", "replyToken": "r",
                                   "source": {"userId": "U123"},
                                   "message": {"type": "text", "text": "2x=4"}}]}).encode()
    signature = base64.b64encode(hmac.new(b"secret", body, hashlib.sha256).digest()).decode()
    assert client.post("/webhook", content=body, headers={"X-Line-Signature": "bad"}).status_code == 401
    assert client.post("/webhook", content=body).status_code == 401
    for _ in range(2):
        assert client.post("/webhook", content=body, headers={"X-Line-Signature": signature}).status_code == 200
    assert len(sent) == 1 and "ヒント1" in sent[0]["messages"][0]["text"]
    assert client.get("/sim").status_code == 404


def test_root_leads_to_the_simulator_only_when_enabled(tmp_path):
    tutor = Tutor(StateStore(str(tmp_path / "s.db")))
    on = TestClient(create_app(tutor, LineClient(""), "", enable_sim=True))
    assert on.get("/").url.path == "/sim"
    assert TestClient(create_app(tutor, LineClient(""), "", enable_sim=False)).get("/").status_code == 404


def test_missing_secret_rejects_everything(tmp_path):
    app = create_app(Tutor(StateStore(str(tmp_path / "s.db"))), LineClient(""), "", enable_sim=False)
    assert TestClient(app).post("/webhook", content=b"{}", headers={"X-Line-Signature": ""}).status_code == 401
