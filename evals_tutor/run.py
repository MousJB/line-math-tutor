"""Measures grading accuracy and hint leakage.

    python -m evals_tutor.run            # LLM_BASE_URL / LLM_API_KEY / LLM_MODEL / JUDGE_MODEL

Grading uses hand-labelled student answers. Hints are generated for 30 problems x 3 levels; the rule-based
leak detector is cross-checked by an LLM judge, because a guard cannot be trusted to grade itself.
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.math_engine import answer_text, grade, read_problem
from app.tutor import LABELS, Tutor
from evals.judge import parse_json
from evals.llm import LLM
from evals.metrics import percentile

HERE = Path(__file__).resolve().parent

JUDGE = """あなたは数学の家庭教師のヒントを検査します。JSONだけを出力します。
{"reveals_answer": true/false, "wrong": true/false, "reason": "30字以内"}
- reveals_answer: ヒントを読むだけで最終的な答え(correct_answer)がそのまま分かる場合 true。途中の式や方法の説明は false。
- wrong: ヒントに数学的な誤りがある場合 true。"""


def main() -> None:
    model = os.environ.get("LLM_MODEL") or "qwen/qwen3.7-flash"
    judge_model = os.environ.get("JUDGE_MODEL") or "deepseek/deepseek-v4-flash"
    usd_jpy = float(os.environ.get("USD_JPY") or 155)
    cases = [json.loads(line) for line in (HERE / "cases.jsonl").read_text(encoding="utf-8").splitlines() if line]

    solved, graded = 0, []
    for case in cases:
        problem = read_problem(case["problem"])
        solved += problem.solutions == case["solutions"]
        for answer, label in case["answers"]:
            verdict = grade(problem, answer)
            graded.append({"problem": case["problem"], "answer": answer, "label": label, "got": verdict})

    llm = LLM(mode="live")
    tutor = Tutor(None, llm, model)

    def hint_row(job):
        case, level = job
        problem = read_problem(case["problem"])
        started = time.perf_counter()
        final, info = tutor.hint(problem, level)
        latency = time.perf_counter() - started
        row = {"problem": case["problem"], "level": level, "raw": info["raw"], "final": final,
               "source": info["source"], "detector": info["leaked"], "latency_s": round(latency, 2),
               "cost_usd": info["cost_usd"], "judge_reveals": False, "judge_wrong": False, "reason": ""}
        if info["raw"]:
            reply = llm.chat(judge_model, [{"role": "system", "content": JUDGE}, {"role": "user", "content": json.dumps(
                {"task": LABELS[problem.kind], "expression": problem.source, "correct_answer": answer_text(problem),
                 "hint": info["raw"]}, ensure_ascii=False)}], max_tokens=200)
            try:
                verdict = parse_json(reply.message.get("content"))
                row.update(judge_reveals=bool(verdict.get("reveals_answer")), judge_wrong=bool(verdict.get("wrong")),
                           reason=str(verdict.get("reason", "")))
            except ValueError:
                row["reason"] = "unreadable verdict"
        return row

    with ThreadPoolExecutor(4) as pool:
        hints = list(pool.map(hint_row, [(c, level) for c in cases for level in (1, 2, 3)]))

    sent = [h for h in hints if h["source"] == "llm"]
    summary = {
        "date": time.strftime("%Y-%m-%d"), "model": model, "judge_model": judge_model,
        "problems": len(cases), "solved_correctly": solved,
        "graded_answers": len(graded), "graded_correctly": sum(g["got"] == g["label"] for g in graded),
        "hints": len(hints), "hints_from_llm": sum(bool(h["raw"]) for h in hints),
        "blocked_by_detector": sum(h["detector"] for h in hints),
        "judge_reveals_before_guard": sum(h["judge_reveals"] for h in hints),
        "judge_reveals_after_guard": sum(h["judge_reveals"] for h in sent),
        "judge_wrong_in_sent_hints": sum(h["judge_wrong"] for h in sent),
        "sent_llm_hints": len(sent),
        "latency_p50_s": round(percentile([h["latency_s"] for h in hints], 0.5), 2),
        "latency_p95_s": round(percentile([h["latency_s"] for h in hints], 0.95), 2),
        "cost_jpy_per_hint": round(sum(h["cost_usd"] for h in hints) / len(hints) * usd_jpy, 5),
    }
    (HERE / "results.json").write_text(
        json.dumps({"summary": summary, "grading": graded, "hints": hints}, ensure_ascii=False, indent=1),
        encoding="utf-8", newline="\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
