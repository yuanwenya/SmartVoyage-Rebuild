"""可选的 Qwen 基座和 LoRA 意图打分器。"""
import json
from pathlib import Path

from .intent_data import LABELS, prompt

BASE = "Qwen/Qwen2.5-0.5B"
REVISION = "060db6499f32faf8b98477b0a26969ef7d8b9987"
DEFAULT_BASE_DIR = Path(__file__).resolve().parents[1] / "runtime/models/qwen25-05b"


def load_base(source, device):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    # 本地使用与训练相同的分词器，远端基座固定版本。
    options = {"revision": REVISION} if source == BASE else {}
    tokenizer = AutoTokenizer.from_pretrained(source, **options)
    dtype = torch.float16 if device == "cuda" else torch.float32
    model = AutoModelForCausalLM.from_pretrained(
        source,
        torch_dtype=dtype,
        use_safetensors=True,
        attn_implementation="sdpa",
        **options
    ).to(device)
    return model, tokenizer


def label_ids(tokenizer):
    ids = [tokenizer.encode(code, add_special_tokens=False) for code in LABELS]
    if any(len(i) != 1 for i in ids) or len({i[0] for i in ids}) != len(ids):
        raise ValueError("标签必须对应不同的单个词元")
    return [i[0] for i in ids]


def logits(model, tokenizer, previous, question):
    tokens = tokenizer(prompt(previous, question), return_tensors="pt")
    if tokens.input_ids.shape[-1] > 512:
        raise ValueError("意图输入超过模型上下文预算")
    tokens = tokens.to(model.device)
    # 标准 SFT 的目标是补全文本后的一个标签词元，只计算最后一个位置的 logits。
    return model(**tokens, use_cache=False, logits_to_keep=1).logits[0, -1].float()


class IntentAdapter:
    def __init__(self, directory, device=None):
        import torch
        from peft import PeftModel

        meta = json.loads((Path(directory) / "intent_adapter.json").read_text("utf8"))
        if meta["revision"] != REVISION or meta["labels"] != list(LABELS):
            raise ValueError("适配器版本或标签不匹配")
        if device is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        source = (
            str(DEFAULT_BASE_DIR)
            if (DEFAULT_BASE_DIR / "model.safetensors").exists()
            else BASE
        )
        model, self.tokenizer = load_base(source, device)
        self.model = PeftModel.from_pretrained(model, str(directory)).eval()
        self.ids = label_ids(self.tokenizer)

    def predict(self, previous, question):
        import torch

        with torch.inference_mode():
            score = logits(self.model, self.tokenizer, previous, question)
            prob = score[self.ids].softmax(dim=-1)
            confidence, index = prob.max(dim=0)
            code = list(LABELS)[int(index)]
            return LABELS[code], float(confidence)
