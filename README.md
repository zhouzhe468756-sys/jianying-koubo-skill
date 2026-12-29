# 剪映口播剪辑技能包 · jianying-koubo-skill

一套从真实口播系列反复手工改稿、逐条复盘沉淀出来的**剪映口播剪辑标准 + 零依赖工具 + 零 token 导出接力看门狗**。

面向的是「一个人在镜头前讲观点、配空镜与克制字幕」这类口播片：不靠花哨包装，靠**原声零压缩、字幕金标准、空镜语义贴合、调色分层、机器硬闸门**把成片质量锁死。

**左：空镜（旅行实拍 + 胶囊字幕）｜右：口播（本清单人近景 + 同款胶囊字幕）**

![口播与空镜效果预览](assets/preview.png)

[▶ 看 10 秒演示片段（空镜 → 口播 → 空镜，原声 + 字幕）](assets/preview_10s.mp4)

## 这套东西包含什么

| 目录 | 内容 | 作用 |
|---|---|---|
| `rules/` | `口播剪辑学习纲领_1.1.0.md`（60 条硬规则 + 顶层 5 问） | 唯一执行标准：叙事、字幕、声音、空镜、调色、验收全覆盖 |
| `tools/` | `jy110_subs_gold.py`、`jy110_qc_gate.py`、`jy110_draft_ops.py` | 词级对齐字幕 + 金标准胶囊样式继承、15 条红线硬闸门（FAIL 即 exit 1）、模板继承与素材引用零悬空校验 |
| `handoff/` | `jianying_handoff.py` + 配置模板 + 设计笔记 | Windows 计划任务每分钟单轮推进，盯住源工程导出完自动开目标工程再按指定分辨率导出 |

三个工具**零第三方依赖**，只看/写草稿 JSON，不修改已验收工程；看门狗**全程本地、零大模型调用、零 token**。

## 为什么会有这套东西

- 剪映桌面版没有官方草稿/导出自动化接口，导出面板是 QML 自绘、不暴露可访问对象。
- 次世代官方 MCP（`@capcut/jianying-mcp`）走剪映 11.9.1+ 内置桥接，主打一句话粗剪与画布生成，按剪映积分计费，且明确禁止直写草稿。
- 本技能包走本机草稿 JSON + Win32/UIA 自动化，已在**剪映专业版 5.9.0.11632（明文草稿）**上验证：细粒度到片段与素材引用、离线、免费、不上传素材。两者定位不同，可以并存。

## 快速上手

```bash
# 1. 读纲领（60 条规则，先记住顶层 5 问）
cat rules/口播剪辑学习纲领_1.1.0.md

# 2. 从词级时间戳生成字幕计划（首字起音 +0.15s，0 标点 0 重叠）
python tools/jy110_subs_gold.py plan --words examples/words.sample.json --out subs_plan.json

# 3. 对草稿跑硬闸门（任一红线 FAIL 直接 exit 1，并做独立交叉核验）
python tools/jy110_qc_gate.py --draft "D:\360se6\JianyingPro Drafts\你的草稿"

# 4. 校验模板继承后素材引用零悬空
python tools/jy110_draft_ops.py verify --draft "D:\360se6\JianyingPro Drafts\你的草稿"

# 5. 导出接力看门狗（详见 handoff/README.md）
cd handoff
python jianying_handoff.py --selftest
cp config.example.json config.local.json   # 改成自己的工程名与路径
python jianying_handoff.py --config config.local.json --doctor
python jianying_handoff.py --config config.local.json --setup
```

## 设计原则（借鉴官方 MCP 的骨架）

1. **能力边界写死**：每阶段显式声明 `allowed` / `forbidden`，禁止动作在代码层根本不实现（绝不向码率框按 Enter）。
2. **统一回执 + 心跳 + nextAction**：每轮写 `receipt.json`，明确当前阶段、状态、下一步和证据。
3. **每工程独立状态与锁**：不同工程互不抢锁，杜绝"锁文件残留假装在运行"。
4. **真实产物判完成**：成片落盘 + 连续两轮大小稳定 + 成功弹窗，绝不拿"进程在"当"能用"。
5. **失败不静默降级**：超时或重试耗尽进 `needs_attention`，写错误码并禁用计划任务。

细节见 `handoff/docs/设计笔记.md`。

## 脱敏说明

本仓库只含**方法与工具**：不含任何素材视频、音频、成片、转写全文、剪映安装包或个人路径。`rules/` 中的 `144.MP4` / `144.WAV` 等仅为规则里说明音轨差异的示例文件名，本机绝对路径已在发布前移除。

## 欢迎一起精进

- 提 Issue：剪映新版本草稿结构/加密变化、界面差异、判完成信号失效、规则在别的口播题材上不适用。
- 提 PR：补新的 QC 红线、适配新版剪映、改进词级对齐与音量包络、增加 `--selftest` 覆盖。
- Fork 后可按自己的题材改纲领（比如从单人口播扩到双人对话），保留顶层 5 问的复盘闭环即可。

核心审美判断（哪句话留、哪个镜头接、什么味道）属于创作者；开源社区帮忙把规矩实现得更稳、适配得更广。

## 许可与免责

MIT License。本项目为社区自动化工具，与字节跳动 / 剪映官方无关，不绕过会员校验、不修改付费功能。请在有授权的素材与草稿上使用。
