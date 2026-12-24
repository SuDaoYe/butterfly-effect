# Butterfly）））Effect

Python 变更波及分析与选择性回归测试 Agent。通过文件快照、AST、逐测试覆盖和 YAML 需求／设计关系提供证据。模型提议 pytest nodeid，程序验证参数，执行固定测试并将结果反馈给模型。公开演示为独立构造的价格与配送多模块案例。

## 一键演示

Windows PowerShell，需 Python 3.12。

    python -m venv .venv
    .venv/Scripts/python.exe -m pip install -r requirements.lock
    .venv/Scripts/python.exe demo.py --backend rules
    .venv/Scripts/python.exe -m pytest -q

macOS／Linux 使用 .venv/bin/python。离线规则演示会产生 runs/demo/trace.json 与 report.md。它以内置错误版演示预期的两项缺陷，即优惠券金额改变及包邮临界点被间接破坏。实测全量结果作为参照写入 JSON。

真实模型演示另需 Codex CLI 支持 --output-schema、--ignore-user-config、--ephemeral、--effort 和已获授权的账户。使用现有登录，模型请求 gpt-6.2-sol low。CLI 会发送快照差摘要、追踪证据、测试 ID 和运行状态作为模型上下文。先确认这些信息适合交给模型服务。

    codex login status
    .venv/Scripts/python.exe demo.py --backend codex --out runs/demo-model

## 通用 CLI

    python -m butterfly_effect --baseline <基线目录> --candidate <候选目录> --trace examples/trace.yaml --backend codex --out runs/custom

以可信的本地 Python 仓库或自有快照为输入，pytest 会加载并运行项目代码。基线固定断言在候选树的临时影子副本中执行。路径由用户提供，模型输出没有路径、模块、命令或脚本权限。--backend rules 显式进入离线排序。CLI 退出 0 表示本次选测通过，1 表示选测发现失败，2 表示工具或真实闭环验收失败。demo.py 以预设缺陷被实测捕获作为成功。

每条边带有方向、来源和快照版本。普通任务的首轮模型最多选择四条测试，反馈轮可以用完六条总额度。只修改已收集测试的断言表达式时，保护该函数的参数化实例及执行相关断言的基线上下文。无法安全定位时按文件保护历史断言。共享配置、无效追踪或不完整索引触发全量执行，随后模型审阅实际结果。

日志包含模型输入输出、工具参数、退出码、各阶段结果、保护追加及保守扩测。空执行、全跳过和执行清单缺项分别记录。宏观符号图适用简单 Python 调用和读依赖，动态绑定、文件外状态和逻辑分支仍有覆盖局限。变更引起的独立验收应使用验收依据另写预言。

目录 tests 是产品行为测试。示例课程版本的私有评分数据和论文交付包独立保存。

