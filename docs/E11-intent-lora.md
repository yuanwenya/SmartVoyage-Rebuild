# E11　意图识别 LoRA、评测与回退

E11 用自编数据训练一个旅行意图分类器。它负责识别意图和缺参追问。现有网关提示词仍是项目默认入口。训练、离线评测和应用路由在各自的入口运行。

[34 步执行顺序](#e11-steps) · [代码与一次实测](#e11-code) · [对照结果](#e11-check)

<a id="e11-steps"></a>

## 34 步执行顺序

```mermaid
flowchart TD
    D["合成 JSONL · 156 条"]
    subgraph T["01–16 · train.py"]
        T1["01–03 运行模块、导入、解析参数"]
        T2["04–05 检查参数和目录、设种子、读数据"]
        T3["06–09 加载 Qwen 和分词器、装 LoRA、查标签编号、准备优化器"]
        T4["10–12 用 101 条训练题分组更新 LoRA"]
        T5["13–14 用 19 条验证题打分并打印本轮成绩"]
        T6{"15 本轮验证正确数更高？"}
        T7["16 保存 LoRA 权重和元信息"]
        T8{"还有下一轮？"}
        T1 --> T2 --> T3 --> T4 --> T5 --> T6
        T6 -->|有提高| T7 --> T8
        T6 -->|持平或下降| T8
        T8 -->|有| T4
    end
    D --> T2
    T8 -->|结束| A["e11-v1 · 第 2 轮 7/19"]
    subgraph E["17–28 · evaluate.py 分两次运行"]
        E1["17–18 读取方法和相同的 36 条测试题"]
        E2["19 基线：原提示词请求网关"]
        E3["20 LoRA：加载 e11-v1"]
        E4["21–22 每题运行 timed，记录预测、异常和耗时"]
        E5["23 按字段拆列"]
        E6["24–26 对照标准答案计算 F1、追问召回和误判订票比例"]
        E7["27–28 保存逐题记录和整体指标"]
        E1 --> E2 & E3
        E2 & E3 --> E4 --> E5 --> E6 --> E7
    end
    D --> E1
    A --> E3
    E7 --> R["baseline.json 与 lora.json · 各 36 条"]
```

```mermaid
flowchart TD
    N["网页请求 → LangGraph Nodes.plan"]
    X{"已有订单入口命中标准报价命令？"}
    O["原报价流程"]
    C["chat.recognize 读取 SV_INTENT_ADAPTER"]
    V{"配置了候选版本？"}
    B["recognize_prompt 传当前日期、历史和问题给网关"]
    R["29 和 31 检查版本名、历史、长度、订票词、相对日期"]
    Q{"通过前置检查？"}
    I["32 获取推理锁；调用第 30 步的 adapter 加载或复用模型"]
    J{"predict 返回成功？"}
    W["记录异常类型"]
    K["33 检查 0.8 门槛、追问、意图个数和只读名单"]
    G{"条件全部满足？"}
    F["choose 返回 None，交给原提示词"]
    S["34 返回意图列表、原问题字典、空追问"]
    H["Nodes.plan 根据结果追问或进入已有业务节点"]
    N --> X
    X -->|是| O
    X -->|否| C --> V
    V -->|空值，当前默认| B
    V -->|已配置| R --> Q
    Q -->|否| F
    Q -->|是| I --> J
    J -->|异常| W --> F
    J -->|成功| K --> G
    G -->|否| F
    G -->|是| S --> H
    F --> B --> H
```

| 步骤 | 运行到的代码 | 输入和得到的结果 |
|---|---|---|
| 1–3 | `train.main()` 的启动与 `parse_args()` | `--epochs 4 --output …/e11-v1`；本机选 CUDA。 |
| 4–5 | 参数检查、`manual_seed()`、`Random()`、`load()` | 轮数至少为 1，已有产物的目录会拒绝覆盖；用 17 作种子；得到 101/19/36 三个集合。 |
| 6–9 | `load_base()`、`get_peft_model()`、`label_ids()`、`AdamW` | 得到基座、分词器、LoRA、标签词元编号和优化器。实际可训练 540,672 个参数。 |
| 10–12 | `model.train()`、批次循环、`backward()`、`optimizer.step()` | 每轮重排训练集；每组最多四条，逐题形成组内平均梯度，裁剪后做一次更新。 |
| 13–16 | `model.eval()`、验证计数、比较 `best`、保存 | 4 轮验证依次为 4/19、7/19、7/19、6/19；严格超过才保存，所以保留第 2 轮。 |
| 17–20 | `evaluate.main()`、两个 `predict(row)` 分支 | 相同的 36 条留出题，分别用网关提示词和本地适配器；各自生成 `Decision`。 |
| 21–23 | `timed()`、线程池或顺序循环、`zip(*results)` | 一次调用只返回一条 `(预测, 异常, 毫秒)` 记录。基线最多并发 3 条，LoRA 本机逐条；结果按题目顺序拆列。 |
| 24–26 | `score()` | 正确标签还原为 `Decision`；计算各意图 F1 的平均值、缺参追问召回和非订票题误判比例。 |
| 27–28 | `zip(rows, guesses, errors, ms)`、`write_text()` | 把同题的数据重新配到一行，写入各自的报告。 |
| 29–31 | `routing.py` 的匹配规则、`adapter()` 定义、`choose()` 前置检查 | 配置版本后才进入路由。相对日期等请求在模型加载或打分前回退。 |
| 32–34 | `with INFERENCE`、`predict()`、接管检查 | 成功时给出意图、查询和追问三元组；异常或条件不满足时返回 `None`，由 `chat.recognize()` 调用原提示词。 |

<a id="e11-code"></a>

## 共享代码与一次实测

[数据加载](../SmartVoyage/training/intent_data.py) · [完整样本](../SmartVoyage/training/intent_examples.jsonl) · [模型、词元与推理](../SmartVoyage/training/model.py) · [训练](../SmartVoyage/training/train.py) · [评测](../SmartVoyage/training/evaluate.py) · [路由](../SmartVoyage/training/routing.py) · [应用入口](../SmartVoyage/services/chat.py) · [图节点](../SmartVoyage/workflow/nodes.py)

- `intent_data.load()` 校验标签、对话组隔离和输入去重。划分已写在样本的 `split` 字段中。字母 B 表示天气查询且需要追问，字母 A 表示天气查询且不需要追问。
- `model.logits()` 把问题拼在「标签：」前，经分词器转成张量，限制输入为 512 个词元，只保留最后位置对下一词元的分数。北京天气样本的输入形状是 `[1, 94]`，输出分数形状是 `[151936]`。94 表示题目长度，151936 表示供下一格选择的词表大小。A 的词元编号是 32。训练从整张表计算交叉熵，推理只对 A–P 的 16 项做 softmax。
- `IntentAdapter` 加载时检查元信息中的基座版本及标签顺序，再将已保存的 LoRA 权重挂载到基座上。`routing.adapter()` 以版本为键缓存一个实例，`INFERENCE` 让同一进程里的并发加载和推理排队。
- `recognize_prompt()` 是原提示词基线。应用中由 `chat.recognize()` 决定先试本地路由还是直接走基线。命令行评测中的 `baseline` 直接调用基线，`lora` 直接调用适配器，因此两份离线报告衡量的是分类器原始结果。

### 一次训练更新和一次实际应用请求

第 1 轮的随机排列把「北京明天会降雨吗」放在第 15 组、第 4 条。单独取这组四条数据，从新初始化的 LoRA 执行一次更新，看到这题在更新前的损失是 3.8344；更新后是 3.3666。同一位置的正确词元 A 在完整词表中的概率从约 2.16% 增至 3.45%。这里记录的是独立的单组复跑，完整训练到第 15 组时已执行过前 14 组。这次更新后最高候选仍未选中 A，因此单组的损失下降不能替代验证集成绩。

加载正式训练保存的 `e11-v1`，直接预测同一条训练样本得到 `Decision(intents=("weather",), ask=False)` 和约 0.6343 的候选分数。把它从网页送入时，「明天」命中相对日期规则，应用先回退到原提示词。这条请求不会在应用里算出 0.6343。

「今朝刮不刮风」来自留出集，正确标签 B。基线报告给出 `weather, ask=True`，实际记录约 2224.1 ms。LoRA 报告给出 `weather, ask=False`，实际记录约 33.8 ms。这题对 LoRA 的天气意图算正确命中，对缺参追问算漏判。报告的 `error=null` 表示调用成功完成，分类正确性由评分函数另行判断。

<a id="e11-check"></a>

## 对照结果与业务决定

| 同一批 36 条留出题 | 原提示词 | LoRA |
|---|---:|---:|
| 意图宏 F1 | 1.0000 | 0.5404 |
| 缺参追问召回 | 15/16 | 12/16 |
| 不必要的追问 | 1 | 7 |
| 非订票请求被预测为订票 | 0/32 | 1/32 |
| 平均分类耗时 | 7,664.2 ms | 60.6 ms |

基线耗时包含网关请求和限流重试，LoRA 耗时从本地模型载入后开始统计。应用端另做了一次接管检查，36 条里有 0 条通过。当前保持原提示词为默认，LoRA 作为可复现的教学实验保留。自动化覆盖了数据划分、模拟高分只读接管、非只读或低分回退、适配器缺失回退。E11 全量回归共 96 项通过。

## 复现命令

从 `SmartVoyage-rebuild` 根目录执行。本次使用 Windows、RTX 3050 和 CUDA 11.8 对应的 PyTorch 包。基线用项目现有的网关配置。

```powershell
uv pip install --python .\.venv\Scripts\python.exe --index-url https://download.pytorch.org/whl/cu118 torch==2.6.0
uv pip install --python .\.venv\Scripts\python.exe -r .\SmartVoyage\training\requirements.txt
.\.venv\Scripts\python.exe -m SmartVoyage.training.train --epochs 4 --output SmartVoyage/runtime/intent/e11-v1
.\.venv\Scripts\python.exe -m SmartVoyage.training.evaluate baseline --output SmartVoyage/runtime/intent/baseline.json
.\.venv\Scripts\python.exe -m SmartVoyage.training.evaluate lora --adapter SmartVoyage/runtime/intent/e11-v1 --output SmartVoyage/runtime/intent/lora.json
```

首次训练会加载固定版本的基座；已存在训练产物时给新训练指定一个新目录。清空 `SV_INTENT_ADAPTER` 后重启，应用直接回到原提示词。训练权重、逐题运行报告和私有环境配置保存在本机。
