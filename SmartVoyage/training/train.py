"""冻结 Qwen 权重，SFT 仅更新 LoRA，按验证集选择适配器。"""
import argparse
import json
from pathlib import Path
from random import Random

from .intent_data import LABELS, load
from .model import BASE, DEFAULT_BASE_DIR, REVISION, label_ids, load_base, logits


def main():
    import torch
    from peft import LoraConfig, get_peft_model

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument(
        "--device",
        choices=["cuda", "cpu"],
        default="cuda" if torch.cuda.is_available() else "cpu",
    )
    args = parser.parse_args()
    if args.epochs < 1:
        parser.error("epochs must be positive")
    if args.output.exists() and any(args.output.iterdir()):
        parser.error("选择一个新的适配器目录")

    torch.manual_seed(17)
    rng = Random(17)
    data = load()
    source = (
        str(DEFAULT_BASE_DIR)
        if (DEFAULT_BASE_DIR / "model.safetensors").exists()
        else BASE
    )
    model, tokenizer = load_base(source, args.device)
    model = get_peft_model(
        model,
        LoraConfig(
            r=8,
            lora_alpha=16,
            lora_dropout=0.05,
            target_modules=["q_proj", "v_proj"],
            task_type="CAUSAL_LM",
        ),
    )
    ids = label_ids(tokenizer)
    # PEFT 会将可训练的适配器权重保持为 FP32，冻结的基座按设备选精度。
    optimizer = torch.optim.AdamW(
        [p for p in model.parameters() if p.requires_grad], lr=3e-4
    )
    model.print_trainable_parameters()
    best = -1
    for epoch in range(args.epochs):
        model.train()
        rows = rng.sample(data["train"], len(data["train"]))
        total = 0.0
        for i in range(0, len(rows), 4):
            batch = rows[i : i + 4]
            optimizer.zero_grad(set_to_none=True)
            for row in batch:
                score = logits(model, tokenizer, row["previous"], row["question"])
                gold = torch.tensor(
                    [ids[list(LABELS).index(row["label"])]], device=args.device
                )
                # 以完整词表的交叉熵训练标签续写，历史与问题不计入损失。
                loss = torch.nn.functional.cross_entropy(score.unsqueeze(0), gold)
                (loss / len(batch)).backward()
                total += float(loss.detach())
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
        model.eval()
        with torch.inference_mode():
            correct = sum(
                list(LABELS)[
                    int(
                        logits(model, tokenizer, row["previous"], row["question"])[
                            ids
                        ].argmax()
                    )
                ]
                == row["label"]
                for row in data["validation"]
            )
        print(
            f"epoch={epoch+1} train_loss={total/len(rows):.3f} validation={correct}/{len(data['validation'])}",
            flush=True,
        )
        if correct > best:
            best = correct
            model.save_pretrained(args.output)
            meta = {
                "base": BASE,
                "revision": REVISION,
                "labels": list(LABELS),
                "epoch": epoch + 1,
                "validation_correct": correct,
                "validation_size": len(data["validation"]),
                "seed": 17,
            }
            (args.output / "intent_adapter.json").write_text(
                json.dumps(meta, indent=2), encoding="utf8"
            )


if __name__ == "__main__":
    main()
