"""原提示词和 LoRA 在同一留出集上的分类评测。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from statistics import mean
from time import perf_counter

from .intent_data import Decision, LABELS, load


def score(rows, guesses, milliseconds):
    expected = [LABELS[r["label"]] for r in rows]
    labels = sorted({label for row in expected for label in row.intents})

    def f1(label):
        tp = sum(
            label in a.intents and label in b.intents
            for a, b in zip(expected, guesses, strict=True)
        )
        total = sum(label in a.intents for a in expected) + sum(
            label in b.intents for b in guesses
        )
        return 2 * tp / total if total else 0

    required = [i for i, row in enumerate(expected) if row.ask]
    negatives = [i for i, row in enumerate(expected) if "order" not in row.intents]
    return {
        "examples": len(rows),
        "macro_f1": round(mean(f1(label) for label in labels), 4),
        "clarification_recall": round(
            sum(guesses[i].ask for i in required) / len(required), 4
        ),
        "unnecessary_clarification": sum(
            not a.ask and b.ask for a, b in zip(expected, guesses, strict=True)
        ),
        "false_order_rate": round(
            sum("order" in guesses[i].intents for i in negatives) / len(negatives), 4
        ),
        "false_orders": sum("order" in guesses[i].intents for i in negatives),
        "non_order_examples": len(negatives),
        "mean_ms": round(mean(milliseconds), 1),
        "errors": sum(not g.intents for g in guesses),
    }


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("method", choices=["baseline", "lora"])
    cli.add_argument("--adapter", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    rows = load()["test"]
    if args.method == "baseline":
        from SmartVoyage.services.chat import create_model, recognize_prompt

        llm = create_model()

        def predict(row):
            intents, _, follow = recognize_prompt(llm, row["previous"], row["question"])
            # 范围外的答复允许包含 follow_up_message，但不算缺参追问。
            return Decision(
                tuple(intents), bool(follow) and "out_of_scope" not in intents
            )

    else:
        from .model import IntentAdapter

        if args.adapter is None:
            cli.error("lora requires --adapter")
        adapter = IntentAdapter(args.adapter)

        def predict(row):
            decision, _ = adapter.predict(row["previous"], row["question"])
            return decision

    def timed(row):
        start = perf_counter()
        try:
            guess, error = predict(row), None
        except Exception as exc:
            guess, error = Decision(()), type(exc).__name__
        return guess, error, (perf_counter() - start) * 1000

    if args.method == "baseline":
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(timed, rows))
    else:
        results = [timed(row) for row in rows]
    guesses, errors, ms = zip(*results, strict=True)
    metrics = score(rows, guesses, ms)
    output = {
        "method": args.method,
        "metrics": metrics,
        "predictions": [
            dict(
                dialogue_id=row["dialogue_id"],
                question=row["question"],
                label=row["label"],
                intents=guess.intents,
                ask=guess.ask,
                error=error,
                milliseconds=round(duration, 1),
            )
            for row, guess, error, duration in zip(
                rows, guesses, errors, ms, strict=True
            )
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(json.dumps(metrics, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
