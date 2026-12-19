# Ticket Copilot · 售后工单智能处理系统

为虚构制造企业「示例公司」搭建的 FDE 实习交付项目。**全部工单、客户、库存、保修和手册均为合成数据，不代表真实客户项目，也不能作为真实设备维修指南。**

输入一张工单，系统返回分类/优先级、逐段引用的回复草稿、业务工具查询结果，以及自动草稿/人工审核/等待批准升级的处理路由。审核台支持批准、修改、拒绝和升级，并保存反馈与审计日志。没有自动发送回复、登录体系或真实业务系统接入。

```mermaid
flowchart LR
  A[工单输入] --> B[清洗与脱敏]
  B --> C[LangGraph 分类]
  C --> D[Qdrant 向量 + BM25 + 重排]
  D --> E[MCP 只读工具]
  E --> F[引用式草稿]
  F --> G[护栏]
  G --> H[Streamlit 人工审核]
  H --> I[审批记录]
  I --> J[MCP 升级写入]
  G --> K[Trace / 成本 / SQLite 审计]
```

## 快速启动

需要 Python 3.11/3.12 和 uv；uv 会按 `.python-version` 下载 Python。安装后的项目路径：`/Users/rongchu/Projects/ticket-copilot`。

```bash
cd /Users/rongchu/Projects/ticket-copilot
make setup
make dev
```

另开一个终端运行：

```bash
cd /Users/rongchu/Projects/ticket-copilot
make ui
```

- 审核台：<http://127.0.0.1:8501>
- API 文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/health>

`make setup` 创建合成数据和 SQLite，在不存在 `.env` 时生成随机审核密钥。重复运行不覆盖已有 `.env` 或业务审批记录。无需 API key 即可离线演示。

```bash
curl -s http://127.0.0.1:8000/tickets \
  -H 'Content-Type: application/json' \
  -d '{"text":"设备启动不了","product_id":"PRD-01","serial":"SN-0001","customer_id":"CUS-001"}'
```

## 容器运行

先启动 Docker Desktop，再运行 `make setup && make up`。Compose 包含初始化、Qdrant、MCP、API、UI；仅 API/UI 绑定本机回环地址。`make down` 保留命名卷，避免丢失审核记录。

Docker 首次构建需要下载镜像和固定版本依赖。`make up` 会等待健康检查。完整验证状态见 [验收记录](docs/acceptance.md)，不要把配置校验当作容器运行成功。

## 一键验收

```bash
make test             # 单元 + FastAPI/MCP 集成 + 审批/护栏/故障测试
make eval             # 测试 + 140 条黄金集 × A/B/C/D 消融
make eval-retrieval   # 单独的非安全工单检索 Recall@5
make demo             # 临时数据库中真实跑 20 条，含模拟人工批准/修改
make record           # 录制实际终端输出到 docs/demo.cast
make lint
```

报告：[完整报告](eval/report.md)、[逐条原始结果](eval/report.json)、[检索报告](eval/retrieval_report.json)、[失败分析](docs/failure_analysis.md)。性能与质量数字仅以这些实测文件为准，README 不维护手写成绩。

## 模型模式与限制

在 `.env` 中设置 `LLM_PROVIDER=offline|hkust|openai|local`，重启 API。

| 模式 | 配置 | 行为 |
|---|---|---|
| hkust | HKUST_BASE_URL / HKUST_API_KEY / HKUST_MODEL / HKUST_EMBEDDING_MODEL | 真实语义链路，默认 api-key 鉴权 |
| offline（默认） | 无密钥 | 确定性引用模板，无 LLM 请求 |
| openai | OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL | OpenAI 兼容 Chat Completions，模型意图/重排/有来源生成与核验 |
| local | LOCAL_BASE_URL / LOCAL_MODEL | Ollama/vLLM 的 OpenAI 兼容端点；需支持 JSON 输出 |

所有模型请求都在 `src/llm/client.py`。真实模式理解脱敏问题，使用训练型语义向量、受控改写和模型重排；生成阶段接收受控意图与合格证据，每句绑定出处，经语义核验后附完整原文。工具数值由代码插入。模型没有工具写入或审批权限；客户历史不进入模型。失败明确转人工或标记 BM25 回退。

`offline` 仍使用规则、哈希词项投影与词项重排，不是训练型语义模型。真实服务质量、离线回归和模拟协议测试分开报告。

```bash
uv run --frozen python -m eval.runner --provider openai --modes D --output eval/report_openai.json
uv run --frozen python -m eval.runner --provider local --modes D --output eval/report_local.json
# 可选真实模型评审；会产生 API 请求与费用
uv run --frozen python -m eval.runner --provider local --judge local --modes D --output eval/report_local_judged.json
uv run --frozen python -m eval.compare eval/report_openai.json eval/report_local.json
```

只有实际运行后才会生成对应报告。未配置 token 费率或服务未返回 usage 时，成本记为 `null`。离线零 API 成本不包含机器和运维成本。真实云端/本地模型的质量对比、LLM 评审和人工复核当前不冒充已完成。

## 数据与证据

- 固定种子脚本：`data/generate.py`；产物及 SHA256：`data/manifest.json`。
- 322 条合成训练/演示工单、140 条黄金样例；开发集和黄金集使用不同措辞。
- 12 份虚构产品手册，加 1 份服务规则；Markdown 标题对应稳定段落 ID，例如 `PRD-01#start`。
- 黄金标签由场景定义生成，未由生产分类器反推；仍存在同源合成偏差，需独立数据和人工抽检。
- `eval/human_review.csv` 预选了 35 条，审核人、判断和日期留空。不要让自动化代签。
- 生成文件不手工改标签；在生成器的场景定义中纠正标签，再 `make data`。人工抽检 CSV 保留，不会自动覆盖。

## 项目作者待完成

按原设计文档，亲自填写 [discovery 笔记](docs/discovery_notes.md)、抽检至少 30 条标签、阅读各里程碑代码、亲手修一个 bug 并做一项改进。真实客户访谈和人工复核不能由生成的文字代替。演示脚本见 [demo_script.md](docs/demo_script.md)；录制为真实程序输出回放，不是客户使用录像。

更多交接材料：[架构](docs/architecture.md) · [运维](docs/runbook.md) · [交接](docs/handover.md) · [验收](docs/acceptance.md) · [原设计文档](docs/design_brief.md)。

## 主项目升级入口

- `make dev-hkust` + `make ui`：HKUST 真实意图、语义向量、受控改写、重排、生成与 grounding 核验；结构化业务事实仍经 MCP。
- `make live-check`：真实两题端到端验证；`make eval-hkust`：旧 140 题真实 D 模式及评审。
- `make eval-challenge`：40 条独立问法族离线挑战；真实挑战命令见 runbook。
- 同单补充、版本审核和内部事实区已实现；公开提交仅回执，审核详情需要 X-Review-Key。

真实模式不再使用哈希向量和模板模拟模型；offline 保留为可复现基线。向量故障明确标记 BM25 回退，生成失败转人工。旧章节的“模型只选择原文”是升级前约束，现已由有来源释义+逐字依据+语义核验替代。

[PoC 方案](docs/poc_solution.md) · [五分钟演示](docs/demo_script.md) · [升级验收](docs/acceptance.md) · [设计取舍](docs/decisions.md)。

HKUST 接口配置依据：[官方集成说明](https://itso.hkust.edu.hk/services/general-it-services/generative-ai-tools/hkust-genai-api-service/integration-ai-tools)。当前真实已完成范围是14条分层子集，报告见 [真实模型测量](eval/hkust_sample/report.md)；完整140条真实评测尚未完成。所有费率未配置的费用均标为未知。

## 离线复现两种 Agent

API 与评测入口共用 COPILOT_VERIFIED_REPLY。默认 0 使用 TicketAgent。
设为 1 后，只有 D 模式使用 VerifiedReplyAgent。A、B、C 保留原有消融条件。
API 启动时读取开关，切换后需重启。/health 的 agent_class 显示实际实现。
仅检索模式不运行 Agent。服务商和 Agent 选择彼此独立。

~~~bash
mkdir -p runtime
out=$(mktemp -d runtime/agent_compare_XXXXXX)
COPILOT_VERIFIED_REPLY=0 uv run --frozen python -m eval.runner --provider offline --modes D --output "$out/base.json"
COPILOT_VERIFIED_REPLY=1 uv run --frozen python -m eval.runner --provider offline --modes D --output "$out/verified.json"
uv run --frozen python -m eval.compare "$out/base.json" "$out/verified.json"
~~~

首次运行前请完成环境初始化并创建 runtime 目录。评测 Challenge 时给两次命令都添加
--cases eval/challenge.json，并另选输出目录。make eval 沿用原始默认输出路径，会重写默认报告。
每个 experiments.<模式> 下记录 agent_class、template_count 和 early_exit。
历史报告未记录实际实现时显示 unrecorded。模型调用完成数不能用于推断草稿生成次数。
