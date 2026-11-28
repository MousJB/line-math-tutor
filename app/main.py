import hashlib
import json
import logging
import os
from collections import OrderedDict
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from evals.llm import LLM

from .line import LineClient, valid_signature
from .tutor import StateStore, Tutor

log = logging.getLogger("tutor")
SIM = Path(__file__).resolve().parent / "sim.html"


class SimMessage(BaseModel):
    user: str = Field(pattern=r"^[a-z0-9-]{1,40}$")
    message: str = Field(min_length=1, max_length=300)


def user_key(line_user_id: str) -> str:
    return hashlib.sha256(line_user_id.encode()).hexdigest()[:24]  # LINE ids are never stored


def create_app(tutor: Tutor | None = None, line: LineClient | None = None, secret: str | None = None,
               enable_sim: bool | None = None) -> FastAPI:
    env = os.environ.get
    if tutor is None:
        has_llm = env("LLM_API_KEY") or env("OPENROUTER_API_KEY")
        tutor = Tutor(StateStore(env("DB_PATH") or "tutor.db"), LLM(mode="live") if has_llm else None,
                      env("LLM_MODEL") or "auto")
    line = line or LineClient(env("LINE_CHANNEL_ACCESS_TOKEN") or "")
    secret = env("LINE_CHANNEL_SECRET") or "" if secret is None else secret
    enable_sim = env("ENABLE_SIM") == "1" if enable_sim is None else enable_sim
    seen: OrderedDict[str, None] = OrderedDict()  # LINE may redeliver an event
    app = FastAPI(title="line-math-tutor")

    def answer(event: dict) -> None:
        try:
            text = tutor.handle(user_key(event["source"]["userId"]), event["message"]["text"])
            line.reply(event["replyToken"], text)
        except Exception as exc:  # noqa: BLE001
            log.error("event failed: %s", type(exc).__name__)  # no message content in logs

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/webhook")
    async def webhook(request: Request, tasks: BackgroundTasks, x_line_signature: str = Header("")):
        body = await request.body()
        if not valid_signature(secret, body, x_line_signature):
            raise HTTPException(401, "bad signature")
        for event in json.loads(body).get("events", []):
            message = event.get("message") or {}
            if event.get("type") != "message" or message.get("type") != "text" \
                    or not event.get("source", {}).get("userId"):
                continue
            event_id = event.get("webhookEventId") or message.get("id", "")
            if event_id in seen:
                continue
            seen[event_id] = None
            while len(seen) > 1000:
                seen.popitem(last=False)
            tasks.add_task(answer, event)  # answer LINE fast, think afterwards
        return {"ok": True}

    if enable_sim:  # local demo only: no authentication
        @app.get("/")
        def home():
            return RedirectResponse("/sim")

        @app.get("/sim", response_class=HTMLResponse)
        def sim_page():
            return SIM.read_text(encoding="utf-8")

        @app.post("/sim/message")
        def sim_message(body: SimMessage):
            return {"reply": tutor.handle("sim-" + body.user, body.message)}

    return app
