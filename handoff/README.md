# 剪映导出接力看门狗 · jianying-handoff

盯住剪映里「源工程」导出完成，自动关弹窗、重启剪映、打开「目标工程」并按指定分辨率导出。

**全程纯本地、零 token、不调用任何大模型或云端服务。** 通过 Windows 计划任务每分钟跑一次单轮 tick，每轮只推进一步；哪怕进程被系统回收，最多只丢 1 分钟，不会像常驻后台脚本那样"自己停了还没人知道"。

## 它解决什么问题

剪映桌面版没有官方自动化导出接口，导出面板是 QML 自绘、不暴露可访问对象。想让两个工程连续导出，常见做法是起一个常驻 Python 进程盯着——但会话一结束进程就被回收，锁文件还留着"假装在运行"，第二个工程就断档了。

这个项目把流程拆成 7 个单步阶段，交给 Windows 计划任务逐轮推进，并把剪映官方 MCP 的几条设计原则搬了过来（见 [`docs/设计笔记.md`](docs/设计笔记.md)）。

## 快速开始

```bash
# 1. 复制配置模板，改成你自己的工程名和路径
cp config.example.json config.local.json

# 2. 纯本地自检（不碰剪映、不点任何按钮）
python jianying_handoff.py --selftest

# 3. 只读体检：确认路径、状态目录、锁是否干净
python jianying_handoff.py --config config.local.json --doctor

# 4. 注册每分钟计划任务并立刻跑一轮
python jianying_handoff.py --config config.local.json --setup

# 5. 随时查看状态与回执
python jianying_handoff.py --config config.local.json --status
```

任务完成后自动禁用计划任务；要复用同一个配置跑新任务，先执行 `--reset`。

`configs/*.local.json` 与 `config.local.json` 已加入 `.gitignore`，用来放含本机绝对路径的真实配置，上传仓库时不会把个人路径带出去。

## 五个设计原则

| 原则 | 做法 |
|---|---|
| **每工程独立状态与锁** | 每个 `project_id` 一个 `state_dir`，内含 `state.json` / `tick.lock` / `receipt.json` / `report.json` / `run.log` / `shots/`，不同工程互不抢锁 |
| **单步边界写死** | `PHASE_SPEC` 显式声明每阶段的 `allowed` / `forbidden`；监控阶段禁止初始化 UIA，导出阶段禁止按 Enter、禁止改码率框 |
| **统一回执 + 心跳 + nextAction** | 每轮写出 `receipt.json`（`status` / `nextAction` / `heartbeatSec` / `evidence` / `errors`），非终态只按心跳等待，不重复提交原动作 |
| **真实产物判完成** | 成片落盘 + 连续两轮大小稳定 + 导出成功弹窗，多信号确认；绝不用"装了软件 / 进程在 / 锁文件在"当接口可用 |
| **失败不静默降级** | 超重试上限或超时进入 `needs_attention`，写错误码与报告并禁用计划任务 |

## 状态机

```
watching_src → close_dialog → close_jianying → start_jianying
             → open_target → start_export → watching_target → done
```

任何阶段异常都可重试；超过 `max_phase_retries` 或超时则进入 `needs_attention` 并告警。

## 配置项

必填：`project_id`、`task_name`、`state_dir`、`export_dir`、`source_draft`、`target_draft`、`resolution`。

常用可选项（默认值见 `DEFAULT_CONFIG`）：

| 字段 | 含义 |
|---|---|
| `resolution_pattern` / `other_resolution_pattern` | 导出面板文本核验正则，读到非目标分辨率时拒绝点导出 |
| `min_final_mb` / `source_min_final_mb` | 目标 / 源成片最小体积门槛，避免把小文件误判成片 |
| `stable_seconds` | 成片大小连续不变多少秒才认为落盘完成 |
| `heartbeat_sec` | 回执里的心跳间隔（配合计划任务分钟粒度） |
| `lock_stale_sec` | 超过多少秒视为卡死锁，自动强杀旧实例回收 |
| `source_timeout_sec` / `target_timeout_sec` | 两个监控阶段的超时上限 |
| `jianying_exe` | 剪映主程序候选路径列表，取第一个存在的 |
| `uia_scripts` | 提供 `uiautomation` 与 `ControlFinder` 的脚本目录 |

## 环境与已知限制

- Windows x64，Python 3.10+；截图需要 Pillow（可选，缺失时只跳过截图）。
- UIA 阶段依赖 `uiautomation` 和 `vendor.pyJianYingDraft.jianying_controller`，通过 `uia_scripts` 指定路径。
- 已在剪映专业版 **5.9.0.11632**（明文草稿）上验证。6.x 加密草稿结构不同，未适配。
- 导出码率保持剪映面板默认值，**不自动填、不按 Enter**，点导出前会截图 + 只读文本核验分辨率。
- 注册计划任务调用 `schtasks`；若系统安全策略拦截，可改在「任务计划程序」里手动新建每分钟任务，命令为 `"<pythonw>" "<jianying_handoff.py>" --config "<config.json>" --tick`。
- 本项目是社区自动化工具，与字节跳动 / 剪映官方无关，不绕过会员校验、不修改付费功能。

## 与官方剪映 MCP 的关系

官方 MCP（`@capcut/jianying-mcp`）走剪映 11.9.1+ 的内置桥接，主打一句话粗剪、画布生成与预览导出，按剪映积分计费，且明确禁止直写草稿。本项目走的是本机草稿/界面自动化，胜在细粒度、离线、免费，适合需要精确控制工程与零成本自动化的场景。两者定位不同，可以并存。

欢迎提 issue 交流剪映各版本的界面差异、草稿结构变化与更稳的判完成信号。
