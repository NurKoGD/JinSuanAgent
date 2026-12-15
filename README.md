# 锦算助手

算力服务售前方案智能体的本地原型。支持客户需求整理、补问、资料检索、目录筛选、规则计费和方案草稿。公司PDF作为背景资料；服务目录、价格、FAQ和兼容说明为模拟记录，不代表上海锦源昇实际在售资源或正式报价。

## 当前能做什么

- 使用真实DeepSeek模型抽取需求，选择并调用四个受控工具。
- 按预算、GPU张数、单卡显存、每日小时数和总天数整理需求；阻塞字段缺失时补问。
- 使用LangGraph的interrupt/Command和SQLite检查点，在重新启动后继续等待补充的咨询。
- 本机已导入2份公司PDF，共38个物理页；提供原文、页码、文件指纹与原文件链接。
- 扩展演示包包含8条服务、8条价格、20条FAQ、6条兼容说明和12组合成咨询。
- 使用FTS5及中文短词兜底检索，保留原文；已知工期差异会同时检索并提示核实。
- 以Decimal计算GPU小时费用，保留约束并展示超预算差额；最多比较三个候选，其他匹配项单独保留。
- 提供30例版本化合成评测集、结构化断言运行器，以及24例词法检索对照；检索对照不等同于向量语义检索。
- 在数据管理页上传CSV/XLSX/JSON，映射字段、整批校验、预览，再启用或恢复历史版本。
- 每轮绑定数据版本和计价日期；补问恢复沿用原版本，新一轮读取当前版本，历史方案保持原金额。
- 在咨询页查看需求、候选、费用公式、资料来源、处理记录和历史方案。

本阶段尚未实现完整React工作台、向量检索、方案编辑和Word导出。模拟数据中的适配和库存均未实际验证。

## 启动

已在本机创建独立虚拟环境。在本目录执行：

```powershell
.\start.ps1
```

默认地址为 `http://127.0.0.1:8765`，启动脚本会显示实际地址。指定端口：

```powershell
.\start.ps1 -Port 8766
```

数据管理地址为 `http://127.0.0.1:8765/data`。导入步骤与字段要求见[数据导入说明](docs/data-import.md)。

从新环境安装：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

项目从源码目录启动。当前不作为独立wheel安装包发布。

## 模型配置

优先读取进程环境变量，再读取本目录`.env`，最后读取显式指定的既有配置文件：

```dotenv
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_BASE_URL=https://api.deepseek.com
JINSUAN_DATA_DIR=data
```

密钥通过`DEEPSEEK_API_KEY`设置。也可以在`.env`设置`JINSUAN_CREDENTIAL_ENV_FILE`指向已有的dotenv文件。本机已配置只读引用旧项目文件，没有复制密钥。不要把密钥放入截图、业务资料或提交。

图运行关闭LangSmith云端追踪，记录保存在本地。模型请求仍会把当次输入和检索片段发送给配置的模型服务，当前仅使用合成业务案例。

## 试用输入

完整咨询：

> 推理验证，需要1张GPU，单卡显存至少48GiB，每天8小时，共20天，GPU资源预算1500元。地域限定演示区域A，软件兼容待验证。

在扩展演示包原价下，DEMO-GPU-02返回960.00元。低于48GiB或不属于演示区域A的资源被排除。

同一咨询继续输入：

> 预算改为800元，其余条件不变。

DEMO-GPU-02超预算160.00元，原20天保持不变。

补问恢复：新建咨询后输入：

> 做推理验证，1张GPU，单卡显存至少48GiB，GPU资源预算1500元，地域限定演示区域A。

待补问后，可重启服务并打开原咨询，再输入“每天8小时，共20天”。显存字段使用明确GiB单位，未确认的口语GB不会自动当成GiB。

公司背景问答：

> 请按公司资料介绍商业合作方向并引用原文。

> 公司资料第3页和第5页的工期口径是否一致？

第二个问题应同时引用两个页码并提示核实，不能按封面日期自行判定哪项有效。投资测算中的假设价格也不能当作当前正式报价。

## 架构

`extract -> validate -> clarify / agent -> tools -> agent -> finalize`

- `extract`：Pydantic目标结构抽取增量需求。
- `validate`：确定性检查关键字段；缺项进入`interrupt`。
- `agent`：模型通过LangChain工具协议选择操作。
- `tools`：四个注册工具，参数与前置条件均由程序校验。
- `finalize`：从工具结果装配金额、候选与引用，避免模型重写价格。
- SQLite checkpoint：记录每个咨询线程的状态；不同线程分别保存。
- SQLite datasets：保存导入预览、原文件、不可变业务版本和当前版本指针；咨询方案另存历史快照。

工具为`search_knowledge`、`find_offerings`、`estimate_cost`、`build_proposal`。每轮最多8次业务工具调用，单次模型请求最多45秒，累计活跃执行预算120秒；补问等待不计入活跃时间。界面显示节点与工具结果摘要，不展示模型内部思维。

## 检查与证据

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/probe_model.py
.\.venv\Scripts\python.exe scripts/verify_live.py
.\.venv\Scripts\python.exe scripts/verify_data_live.py
.\.venv\Scripts\python.exe evals/run_live_eval.py --rounds 3
```

`probe_model.py`、`verify_live.py`和`verify_data_live.py`会真实调用模型。后者使用独立验证数据目录，检查公司引用和换价历史。自动测试使用明确标识的模型替身验证图和业务规则，不能替代真实模型评测。

真实运行结果保存在忽略目录`data/verification/`，包含模型能力探测、六步验收、浏览器检查、30例三轮评测及定向回归记录。修复前的完整评测基线为51/90；修复区域标签和抽取边界后的完整评测为77/90，随后针对M02的“1张单卡”边界定向复测通过。K02/K05/K08仍暴露词法召回稳定性问题，B06属于“正式报价”范围口径待修订案例。实际进展见[开发记录](docs/progress.md)，实施安排见[最小原型计划](docs/superpowers/plans/2026-11-29-agent-mvp.md)。

## 数据和范围

方案可补充客户信息、摘要、人工推荐项和备注，保存为独立修订版并导出Word。
金额、需求和资料保持原始快照，历史方案不会随新价格改变。
操作及验收说明见[方案文档](docs/proposal-documents.md)。

`demo/catalog.json`和`demo/knowledge.json`保留最初的小型测试包，新环境首次启动使用它。`demo/expanded/`为扩展演示包；本机已启用“公司背景 + 演示业务 v2”。新环境可以显式执行以下命令导入扩展包及用户提供的原PDF：

```powershell
.\.venv\Scripts\python.exe scripts/seed_company.py --source-dir "E:\GAODUAN\材料"
```

企业资料导入应新建公司数据集。数据集之间隔离，缺少企业目录或价格不会借用演示值；同一数据集的业务来源不能改标。每批为整批替换，未上传的表为空。公司PDF原文只用作背景，不生成库存或报价。来源声明本身不构成真实性认证。

当前只支持人民币/GPU小时计费。月租、税费、折扣、最低租期及真实适配规则需要另行实现，不能仅替换数据就声称支持。所有方案均为待人工核对的内部草稿。

原型输入范围有限：GPU张数最多100万，单卡显存最多100万GiB，总天数最多36500；每日小时数最多4位小数，预算最多1万亿元且最多2位小数，价格最多100万元/GPU小时且最多4位小数。这些上限用于阻止无法计算的极端输入，不表示能提供此规模资源。
