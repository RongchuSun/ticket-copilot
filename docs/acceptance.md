# 交付验收记录

验收日期：2026-12-07（Asia/Shanghai）。原始设计见 design_brief.md；所有数据为合成。

| 里程碑 | 实现计划与交付 | 实际验收状态 |
|---|---|---|
| M0 | 固定依赖、生成器、SQLite、容器骨架 | 322 工单 / 140 黄金样例 / 13 手册；make setup 成功；数据哈希可复现；Compose 配置通过 |
| M1 | 分块、Qdrant、BM25、RRF、重排 | 76 分块；独立检索评测与 A/B/C/D 报告已生成 |
| M2 | LangGraph、真实 MCP、草稿与 trace | 20/20 演示请求成功，真实 stdio MCP 查询及工具返回已验证 |
| M3 | 注入护栏、引用约束、拒答与审批 | 注入变体、恶意引用、安全优先、未审批写入、故障降级均有测试 |
| M4 | Streamlit、批准/修改/升级、反馈与审计 | AppTest 提交工单成功；API 测试验证修改保留、审批幂等与审计关联 |
| M5 | 完整评测、消融、成本/延迟、失败分析 | make eval 已运行；逐条原始结果、JSONL trace、Markdown 报告和失败分析已保存 |
| M6 | 云端/本地适配、文档、演示录制 | OpenAI 兼容适配协议经模拟 HTTP 测试；真实云端/本地服务对比待提供服务；终端录制与三分钟 MP4 已生成 |

## 本地验收输出摘要

```text
make test
34 passed, 1 warning

make lint
All checks passed!

python -m src.ingest.build
chunks: 76

make demo
PASS: 20/20 requests; cited drafts; read-only MCP; explicit simulated approval + audit.

docker compose config --quiet
exit 0
```

告警来自 Starlette 测试客户端对 AnyIO 的弃用接口；MCP 依赖可能输出 Pydantic settings 前向引用警告，本次未影响功能。未通过隐藏告警来制造零告警结果。

## 实测报告解释

不要把编排跑通等同于真实模型效果。离线分类、哈希向量和词项重排为明确的简化基线。评测样本有限且由同一领域模板生成；Recall@5 容易饱和，本次没有检索增益，报告照实保留。D 的证据置信度不足导致部分误拒答及工具未调用，未通过改标签或随意调阈值粉饰成绩。

## 人工或外部条件待完成

- 作者亲自填写 discovery_notes 并抽检至少 30 条（已提供 35 条清单）。
- 配置真实模型端点与费率，运行云端/本地质量、延迟、成本和 LLM judge 对照。
- 作者亲自修改代码、解释设计和记录一项改进。

Docker 实际启动与浏览器验收结果在本文件后续记录，以上配置检查不是运行成功声明。

## 最终路径与浏览器验证

最终目录：`/Users/rongchu/Projects/ticket-copilot`。在此目录执行 make test：34 passed, 1 warning；make lint：All checks passed；make eval-retrieval 成功。

已通过真实浏览器验证本机 API（临时端口 8008）与 Streamlit（8508）：API 已连接，普通故障生成 auto_draft，包含 PRD-01#start 与 tool:get_warranty 引用，审核页展示持久化工单、编辑框和审计入口。未替用户审批此浏览器产生的待审核工单。

已初始化本地 Git（codex/initial-project），没有推送远端。三分钟 docs/demo.mp4 为实际终端输出的放慢回放，已抽查画面可读。

## 容器验收的外部阻塞

Docker Desktop 已启动，Qdrant 和 Python 基础镜像下载完成；完整应用镜像未构建完成。ghcr.io 的 uv 层下载停滞，切换至 PyPI 的同版本 uv 后出现 files.pythonhosted.org ReadTimeoutError；增加超时后再次下载仍长时间停滞，已停止本次构建。

因此 **Docker Compose 仅配置校验通过，不能声明容器运行验收成功**。网络恢复后在项目根目录执行 make up 继续验证。当前本地 API 与 Streamlit 已实际运行并通过浏览器验证；应用测试和评测不依赖 Docker。

## 2026-12-15 升级 M0 / P0-A

M0 原测试：34 passed, 1 warning。新增四个代表用例和两种独立问法：6 failed（修改前真实运行），见 eval/baseline_20261215/regressions_before.txt。原报告、配置、黄金集及 SHA256 已快照；独立临时库、真实 stdio MCP 重跑 140 条见 rerun.json。

P0-A：make lint → All checks passed；make eval → 45 passed, 1 warning，140 条 × A/B/C/D。D 原工具完全匹配 50/60 → 60/60，拒答判断 130/140 → 140/140；已知两批 20 条全部执行预期工具且引用目标段落（eval/p0a/known_twenty.json）。没有改黄金标签或降低覆盖率阈值；改为产品/主题/版本审核。输出见 eval/p0a/report.json、acceptance.log。全部为 offline 合成测量，不代表真实 LLM。

## 2026-12-15 P0-B

make lint → All checks passed；make test → 51 passed, 1 warning（eval/p0b/acceptance.log）。新增验证：匿名回执不含业务数据、受保护补充、重复补充幂等、过期审核 409、已批准版本不可覆盖、换设备清空关联字段、安全不可降级、无库存记录与零库存区分、审批保存后 MCP 失败、写入后响应丢失、两审核页并发重放仅一条升级/反馈。均使用临时数据库和模拟审核，不计入作者人工抽检。

## 2026-12-16 P1 本地与真实模型验收

最新 make lint：All checks passed；make test：61 passed, 1 warning；make eval 完成 140×A/B/C/D（该次测试为57项，随后新增4项边界测试单独通过）。make eval-retrieval 完成；make demo：20/20。原黄金集 SHA256 未改变。实际输出保存在 eval/upgrade_acceptance/。Streamlit AppTest 验证显式示例提交；尚未做升级后真人浏览器验收。docker compose config --quiet 成功，未将其当容器启动成功。

离线 D：普通工具匹配60/60，目标引用60/60，任务140/140。独立40题挑战任务33/40、普通题目标引用8/15；七条失败均保留，不能把旧集合满分当成泛化效果。模型协议、维度/零向量/非法排序、请求用量隔离、知识缩短后旧段落清除、并发补充均有测试。

HKUST：gpt-4.1-mini，text-embedding-3-small，1536维，api-key鉴权。实际完成旧集前14条（每类2条）的分层子集，见 eval/hkust_sample/report.json/md：任务13/14，普通工具6/6、出答5/6；EVAL-0010生成护栏拒答。P50=3684.136ms，P95=33156.719ms；请求模型42次，输入7282/输出645 Token；质量评审14/14有有效结果。索引与评审用量另列在原始报告。费率未配置，金额null。14条不是完整140条真实测评；旧版本在线140条运行在修复期间中止，仅留eval/hkust/report_partial.json，不算完整结果。

首次沙箱网络ConnectError、早期真实生成护栏误拒均保留于eval/live_smoke，不覆盖成成功记录。失败原因包括模型转述产品编号触发数字护栏、混淆备件编号与库存；后续只规范化已验证产品号并移除生成输入中不必要的编号，业务数值仍来自MCP。

### 真实演示与挑战补测

最终两条演示见 eval/live_smoke/final.json：backend=semantic，保修+库存复合题及保修题均非拒答；复合题真实调用 intent→embedding.query→rewrite→三次embedding.query→rerank→generation→grounding_check，质量评审 supported/relevant/complete 均true。保修题首次质量评审 ConnectError，单独重试见 judge_retry.json，三项均true；该文件绑定原报告SHA256，未覆盖失败或将原 passed=false 改为true。

真实挑战只测普通业务15条：任务10/15，调用56次，已知输入12004/输出1081 Token，4条用量未知。索引构建连接失败，backend=bm25_fallback；11条进入检索的请求均标回退。另4条在意图连接失败后转人工，1条缺少可用证据。质量评审15/15返回有效结果，但不能据此宣称任务全通过或语义检索提升。见 eval/challenge_hkust/report.json。

尚未验收：完整140题真实模型、完整40题真实语义挑战、升级后真实浏览器现场操作、完整容器启动。已验证：AppTest界面提交、真实MCP、完整offline回归、真实模型分层子集和两条语义端到端演示。作者人工抽检、需求练习及独立代码实践仍由本人完成。

本地服务补验：首次沙箱绑定回环端口被拒绝；获准后临时库API在127.0.0.1:8028启动、Streamlit在127.0.0.1:8528启动。该次为offline演示服务，不是HKUST运行质量验收。当前工具未提供浏览器控制能力，界面交互由AppTest覆盖，不宣称已做真实浏览器验收。
