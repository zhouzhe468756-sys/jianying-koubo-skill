# 第三方许可与归属声明

本仓库 `jianying-koubo-skill` 是**口播剪辑专精层**，其代码、规则与工具均为原创，未拷贝任何第三方代码。

本仓库**可选依赖**一个外部通用剪映操作基座层。该基座层的许可与归属如下，本项目保留其全部版权声明，未修改、未重新发布。

---

## 1. 基座层：`jianying-editor-skill`

| 项目 | 内容 |
|---|---|
| 仓库 | `https://github.com/harveyzhang/jianying-editor-skill` |
| 版本 | v1.8.2 |
| 许可证 | **MIT License** |
| 版权 | **Copyright © 2026 luoluoluo22** |
| 原始作者 | `luoluoluo22`（原仓 `luoluoluo22/jianying-editor-skill`，2026-10 变为 404 后由社区延续） |
| 内置依赖 | `pyJianYingDraft`（**Apache-2.0**） |
| 本项目关系 | **可选依赖**。本项目不拷贝、不修改、不重新发布其任何代码；仅在文档中说明如何接入，以及通过 `tools/jy_base_bridge.py` 探测其是否安装 |

### MIT 许可证原文（基座层）

```
MIT License

Copyright (c) 2026 luoluoluo22

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```

### Apache-2.0（`pyJianYingDraft`，基座层内置）

`jianying-editor-skill` 的 `scripts/vendor/pyJianYingDraft` 遵循 Apache-2.0 许可。本项目未包含该依赖，如需接入基座层请自行安装并遵守其许可条款。

---

## 2. 本项目原创内容

以下均为本项目原创，**不基于任何第三方代码**：

- `rules/口播剪辑学习纲领_1.1.0.md`（60 条硬规则 + 顶层 5 问复盘闭环）
- `tools/jy110_subs_gold.py`（词级字幕对齐 + 金标准胶囊样式继承）
- `tools/jy110_qc_gate.py`（15 条 QC 红线硬闸门）
- `tools/jy110_draft_ops.py`（草稿模板继承与零悬空校验）
- `tools/jy_base_bridge.py`（基座层探测，零依赖）
- `handoff/jianying_handoff.py`（零 token 导出接力看门狗）
- `SKILL.md`、`docs/`、`README.md`

本项目遵循 **MIT License**，与基座层的 MIT 许可同源但独立。