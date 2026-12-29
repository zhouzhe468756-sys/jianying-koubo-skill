#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""基座层探测与能力桥接（零第三方依赖，可选启用）。

用途：探测本机是否安装了通用剪映操作基座层
（isYangs/jianying-editor-skill，MIT），并输出两层能力分工声明。

本工具只做探测与声明，不 import 基座层、不改动草稿、不安装任何依赖。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

BASE_NAME = "jianying-editor"
BASE_REPO = "https://github.com/harveyzhang/jianying-editor-skill"
BASE_VERSION = "1.8.2"
BASE_LICENSE = "MIT (Copyright 2026 luoluoluo22; pyJianYingDraft Apache-2.0)"

BASE_CAPABILITIES = [
    "JyWrapper 高层封装：素材自包含导入、多轨时间轴、Edge TTS 配音、特效转场与关键帧",
    "clip_selector.py：DJI LRF 本地预处理、contact sheet、音频包络、本地 ASR 与选片单",
    "subtitle_align.py：RMS 起音校准 + 词级 DP 对齐 + 手调第一条样式/节奏锚点",
    "Windows 素材 = 4K 原片 + 540P 代理（E:\\代理），导出回源 4K",
    "时域亮度均衡（关键帧锚点在视频图层片段）",
    "录屏 + 智能变焦、网页动效转视频",
    "export_watcher.py：Windows 5.9 及以下 UI 自动导出",
]

KOUBO_CAPABILITIES = [
    "60 条口播硬规则 + 顶层 5 问复盘闭环",
    "词级字幕对齐（首字起音 +0.15s，金标准胶囊样式）",
    "15 条 QC 红线硬闸门（FAIL 即 exit 1）",
    "草稿模板继承与素材引用零悬空校验",
    "原声零压缩、空镜 LUT 77% 自适应、调节层按最上层可见归属",
    "零 token 导出接力看门狗",
]


def candidate_roots(explicit: str | None = None) -> list[str]:
    roots: list[str] = []
    if explicit:
        roots.append(os.path.abspath(explicit))
    env_root = os.getenv("JY_SKILL_ROOT", "").strip()
    if env_root:
        roots.append(env_root)
    cwd = os.getcwd()
    for base in (cwd, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
        for rel in (
            ".agent/skills",
            ".trae/skills",
            ".claude/skills",
            "skills",
            ".workbuddy/skills",
        ):
            roots.append(os.path.join(base, rel, BASE_NAME))
    # 去重保序
    seen: set[str] = set()
    out: list[str] = []
    for r in roots:
        key = os.path.normcase(os.path.abspath(r))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def probe(explicit: str | None = None) -> dict:
    found = None
    for root in candidate_roots(explicit):
        wrapper = os.path.join(root, "scripts", "jy_wrapper.py")
        if os.path.isfile(wrapper):
            found = {
                "installed": True,
                "root": os.path.abspath(root),
                "wrapper": os.path.abspath(wrapper),
                "skill_md": os.path.isfile(os.path.join(root, "SKILL.md")),
            }
            break
    if found is None:
        found = {"installed": False, "root": None, "wrapper": None, "skill_md": False}
    found.update(
        {
            "base_repo": BASE_REPO,
            "base_version": BASE_VERSION,
            "base_license": BASE_LICENSE,
            "base_capabilities": BASE_CAPABILITIES,
            "koubo_capabilities": KOUBO_CAPABILITIES,
            "architecture": "两层延续关系，互不强制依赖；基座层负责通用操作，口播专精层负责判断与验收",
            "scope": "仅适用于「说话的人 + 画外空镜 + 逐字字幕」这一类口播；其他类型请基于基座层自行开发规则层",
            "tuning": "达到更好效果需按自身画面与声音做轻微自我调整，不硬套固定口径",
        }
    )
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="探测通用剪映基座层并输出两层能力分工")
    parser.add_argument("--probe", action="store_true", help="执行探测（默认动作）")
    parser.add_argument("--root", default=None, help="显式指定基座层根目录")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()

    result = probe(args.root)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "已安装" if result["installed"] else "未安装"
        print(f"基座层（{BASE_REPO}）：{status}")
        if result["installed"]:
            print(f"  路径：{result['root']}")
        print("\n基座层能力（通用操作）：")
        for c in BASE_CAPABILITIES:
            print(f"  - {c}")
        print("\n口播专精层能力（本仓库，零依赖可独立运行）：")
        for c in KOUBO_CAPABILITIES:
            print(f"  - {c}")
        print(f"\n{result['architecture']}")
        print(f"适用边界：{result['scope']}")
        print(f"微调提示：{result['tuning']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
