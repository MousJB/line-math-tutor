# line-math-tutor

> **日本語要約**
> LINEで使う高校数学の家庭教師ボットです。答えをすぐに教えず、段階的なヒントを出します。
> 正誤判定はLLMではなくSymPyが行い、答えが漏れたヒントは送信前に差し替えます。
> 30問で解答・採点を検証しました。90件のヒントのうち、審査で答えの漏れとされたものは送信分87件中2件です。

**Live demo:** <https://line-math-tutor.vercel.app/sim> (browser simulator, **no model key**: template hints; grading is the real SymPy engine). A session can reset between serverless instances.

![Tutoring session in the local simulator](docs/demo.gif)

**Status:** the LINE webhook is tested with signed requests against a mocked reply API, but the bot has **not been connected to a real LINE channel** yet. The recording shows the local browser simulator.

## Measured numbers

30 problems (linear and quadratic equations, derivatives, expansion, factoring), 60 hand-labelled student answers, and 90 generated hints (3 levels each). Run on 2026-11-28 through [llm-gateway-jp](https://github.com/MousJB/llm-gateway-jp): hints by `qwen3.7-flash`, cross-check by `deepseek-v4-flash`. Raw output: [results.json](evals_tutor/results.json).

| Metric | Result |
|---|---|
| Problems solved correctly (SymPy) | 30 / 30 |
| Student answers graded correctly | 60 / 60 ¹ |
| Hints that revealed the answer, before the guard (LLM judge) | 5 / 90 |
| Hints blocked by the rule-based guard | 3 / 90 |
| Revealing hints still sent (LLM judge) | 2 / 87 |
| Sent hints the judge called mathematically wrong | 3 / 87 |
| Hint latency | p50 1.9 s, p95 2.3 s |
| LLM cost per hint | ¥0.0015 |

¹ The first run scored 59/60: `x=0または4` was not understood, because the particle は was stripped from inside また**は**. That run also showed two "no real solution" hints slipping past the guard. Both are now regression tests.

What still gets through:
- Derivative hints that state each term's derivative separately (the two leaks above). The guard only matches the assembled answer.
- Reading the level-3 hints by hand turned up one that neither the guard nor the judge flagged: for `x²-4x+4=0`, "express the left side as the square of (x-2)".
- Some hints are wrong, e.g. telling a student to multiply by 3 where the factor is 3x. Grading is unaffected, since it never uses the model.
- The problems were also used to fix defects, so these are not held-out results.

## How it works

```mermaid
flowchart LR
  S[Student on LINE] --> W[Webhook: HMAC check, dedupe] --> P[Whitelist parser]
  P --> M[SymPy: solve + grade]
  M --> T[Tutor state: hint level 1-3]
  T --> L[LLM words the hint] --> G{Reveals the answer?}
  G -- yes --> F[Template hint]
  G -- no --> R[Reply]
  F --> R
```

- The model never decides whether an answer is right.
- The answer is only given on request after one attempt or a second hint.
- **Untrusted input:** SymPy's parser relies on `eval`, so only `0-9 x + - * / ^ ( )` reach it, with limits on length, digits and exponents. Attack strings are in the tests.
- LINE user ids are hashed before storage, message text is not logged, and the gateway masks personal data before it reaches a model.

## Run it

```bash
docker compose up    # simulator on http://localhost:8002/sim, template hints without a key
```

For LLM hints, put `OPENROUTER_API_KEY` and `LLM_API_KEY=demo-key` in `.env`.

**Connect to LINE:** create a Messaging API channel in the LINE Developers console, set `LINE_CHANNEL_SECRET` and `LINE_CHANNEL_ACCESS_TOKEN`, set `ENABLE_SIM=0`, deploy ([render.yaml](render.yaml)), and register `https://<your-host>/webhook` as the webhook URL.

```bash
pip install -r requirements.txt pytest && pytest -q
```

Supported messages: `2x+3=7 を解いて`, `x^2-5x+6=0`, `x^3+2x を微分して`, `(x+2)(x-3) を展開して`, `x^2-9 を因数分解して`, plus `ヒント`, `答え`, `リセット`, `ヘルプ`. Evaluation tooling comes from [agent-eval-harness](https://github.com/MousJB/agent-eval-harness).

## What I would do in production

1. Check every expression in a hint symbolically against the answer, term by term, instead of matching text.
2. Have a teacher label a sample of hints for correctness and usefulness; the LLM judge is not enough.
3. Process webhook events on a queue, with deduplication in a shared store rather than in memory.
4. Add photo input (OCR) with the student confirming the recognised expression.
5. Set retention limits and parental consent for minors' data, and rate-limit each user.
