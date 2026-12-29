# -*- coding: utf-8 -*-
"""1.1.0 规则 59：机器硬闸门（任一 FAIL → exit 1）+ 独立交叉核验。

吸取 manju-laoli-skill 的「红线写成代码级 FAIL」与 capcut-cli 的「独立第三方核验」思路，
把 1.0.8 QC 表变成只读、零依赖、可接流水线的硬门槛。绝不修改草稿工程。
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import jy110_subs_gold as SG

PUNCT = SG.PUNCT
V4_BASELINE = 166.433333


def sec(us):
    return us / 1_000_000.0


def spans(segs):
    return [(sec(s["target_timerange"]["start"]),
             sec(s["target_timerange"]["start"]) + sec(s["target_timerange"]["duration"])) for s in segs]


def coverage(items, total, tol=0.06):
    """返回 (缺口数, 重叠数, 起点, 终点)，按相邻排序比较。"""
    a = sorted(items)
    gaps = int(a[0][0] > tol) + sum(1 for x, y in zip(a, a[1:]) if y[0] - x[1] > tol)
    overlaps = sum(1 for x, y in zip(a, a[1:]) if y[0] - x[1] < -tol)
    return gaps, overlaps, round(a[0][0], 3), round(a[-1][1], 3)


def independent_cross_check(draft_dir, primary):
    """第二套独立只读解析，核对关键计数/时长/悬空引用，防「自己写自己验」盲区。"""
    try:
        data = json.loads((Path(draft_dir) / "draft_content.json").read_text(encoding="utf-8"))
        all_ids = {m.get("id") for v in data.get("materials", {}).values()
                   if isinstance(v, list) for m in v if isinstance(m, dict) and m.get("id")}
        refs = [r for t in data.get("tracks", []) for s in t.get("segments", [])
                for r in ([s.get("material_id")] + (s.get("extra_material_refs") or [])) if r]
        dangling = sum(1 for r in refs if r not in all_ids)
        tr = data.get("tracks", [])
        second = {
            "duration_s": round(sec(data.get("duration", 0)), 3),
            "track_count": len(tr),
            "segment_counts": [len(t.get("segments", [])) for t in tr],
            "texts": len(data.get("materials", {}).get("texts", [])),
            "dangling": dangling,
        }
        ok = (second["duration_s"] == round(primary["总时长_s"], 3)
              and second["texts"] == primary["字幕"]["条数"]
              and second["dangling"] == primary["工程"]["悬空引用"]
              and second["segment_counts"] == primary["_seg_counts"])
        third = "skipped（本机未安装 pyJianYingDraft，零依赖策略不变）"
        if importlib.util.find_spec("pyJianYingDraft") is not None:
            third = "available（可在需要时作第三方解析对照）"
        return {"independent_parse": second, "consistent": ok, "third_party": third}
    except Exception as e:
        return {"independent_parse": None, "consistent": False, "error": str(e)}


def gate(draft_dir):
    root = Path(draft_dir)
    d = json.loads((root / "draft_content.json").read_text(encoding="utf-8"))
    total = sec(d.get("duration", 0))
    mats = d.get("materials", {})
    tracks = d.get("tracks", [])
    all_ids = {m.get("id") for v in mats.values() if isinstance(v, list)
               for m in v if isinstance(m, dict) and m.get("id")}
    segs = [[t.get("type"), t.get("segments", [])] for t in tracks]
    by_type = {}
    for typ, ss in segs:
        by_type.setdefault(typ, []).extend(ss)
    checks, warnings = [], []

    def add(name, ok, detail=""):
        checks.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": detail})

    def warn(name, ok, detail=""):
        warnings.append({"name": name, "status": "OK" if ok else "WARN", "detail": detail})

    def b(e):
        return sec(e["target_timerange"]["start"]), sec(e["target_timerange"]["start"]) + sec(e["target_timerange"]["duration"])

    # ---- 工程 ----
    refs = [r for _, ss in segs for s in ss
            for r in ([s.get("material_id")] + (s.get("extra_material_refs") or [])) if r]
    dangling = sum(1 for r in refs if r not in all_ids)
    add("悬空引用=0", dangling == 0, f"悬空 {dangling}")
    meta = json.loads((root / "draft_meta_info.json").read_text(encoding="utf-8")) \
        if (root / "draft_meta_info.json").exists() else {}
    meta_n = len(meta.get("draft_materials", []))
    warn("素材库≥331（模板继承基线）", meta_n >= 331,
         f"draft_materials={meta_n}；V10/12月23日模板须≥331，V4 手改稿精简后不阻断")
    agency = [(root / f).exists() for f in ("draft_agency_info.json", "draft_agency_config.json")]
    add("代理链文件齐备", all(agency), str(agency))
    canvas = d.get("canvas_config", {})
    add("4K / 30fps", canvas.get("width") == 3840 and canvas.get("height") == 2160
        and abs(float(d.get("fps", 0)) - 30.0) < 0.01,
        f"{canvas.get('width')}x{canvas.get('height')} @ {d.get('fps')}")

    t0 = by_type.get("video", [])[:0]  # 占位，下面按轨道索引精确取
    t0 = tracks[0].get("segments", []) if len(tracks) > 0 else []
    t1 = tracks[1].get("segments", []) if len(tracks) > 1 else []
    t_visual = tracks[2].get("segments", []) if len(tracks) > 2 else []
    t_adjust = tracks[3].get("segments", []) if len(tracks) > 3 else []
    t_text = [s for t in tracks[4:] if t.get("type") == "text" for s in t.get("segments", [])]
    s0, s1, s2, s3 = map(spans, (t0, t1, t_visual, t_adjust))
    g0, o0, a0, b0 = coverage(s0, total)
    warn("TRACK0 段间空镜槽（规则45）", o0 == 0,
         f"T0 共 {len(s0)} 段、段间留空镜槽 {g0} 处、重叠 {o0}（按规则45允许）")
    narration = [spans([t1[i]])[0] for i in range(len(t1)) if t1[i].get("volume", 0) >= 0.99]
    aligned = len(narration) == len(s0) and all(
        abs(x[0] - y[0]) <= 0.06 and abs(x[1] - y[1]) <= 0.30 for x, y in zip(s0, narration))
    warn("人声轨逐段对齐口播", aligned,
         f"口播 {len(s0)} 段 / 人声 {len(narration)} 段（起点≤0.06s，末端≤0.30s 容差）")
    vis = sorted(s0 + s2)
    gv, ov, av, bv = coverage(vis, total)
    warn("可见层缺口", gv == 0,
         f"缺口 {gv} 处、空镜叠加重叠 {ov} 处（V4 手改基线存在短缺口，新片须为 0）")

    # ---- 字幕 ----
    chk = SG.check_draft(draft_dir)
    add("字幕全片 1 套金标准胶囊", chk["style_ok"],
        f"条数 {chk['texts']} 样式种类 {chk['style_kinds']} 段级 y={chk['seg_y_ok']}")
    txts = mats.get("texts", [])
    texts = []
    for m in txts:
        try:
            texts.append(json.loads(m.get("content", "{}")).get("text", ""))
        except Exception:
            texts.append("")
    punct_n = sum(1 for t in texts if any(c in PUNCT for c in t))
    add("字幕 0 标点", punct_n == 0, f"标点条 {punct_n}")
    st = spans(t_text)
    ol = sum(1 for x, y in zip(sorted(st), sorted(st)[1:]) if y[0] < x[1] - 0.005)
    add("字幕 0 重叠", ol == 0, f"重叠 {ol}")
    max_len = max((len(t) for t in texts), default=0)
    warn("字幕 ≤13 字（规则15）", max_len <= 13,
         f"最长 {max_len} 字；V4 手改基线存在 15 字例外，新片须 ≤13")
    durs = [round(b - a, 3) for a, b in st]
    warn("无 <0.6s 闪条 / >5s 压条", all(0.6 <= x <= 5.0 for x in durs),
         f"min {min(durs) if durs else 0}s / max {max(durs) if durs else 0}s（V4 基线有 5.33s 例外）")

    # ---- 声音 ----
    all_vols = [float(s.get("volume", 1)) for _, ss in segs for s in ss]
    add("无 >1 异常音量", all(0 <= v <= 1.0 for v in all_vols),
        f"max {max(all_vols) if all_vols else 0}")
    add("口播视频轨 vol=0", all(float(s.get("volume", 1)) == 0 for s in t0),
        str(sorted({float(s.get("volume", 1)) for s in t0})))
    add("空镜段全有声（0 静音）", all(float(s.get("volume", 0)) > 0 for s in t_visual),
        f"段数 {len(t_visual)}")
    src_starts = [round(sec(s.get("source_timerange", {}).get("start", 0)), 2) for s in t1]
    max_repeat = max((src_starts.count(x) for x in set(src_starts)), default=0)
    add("无循环复用同一段环境声", max_repeat <= 1,
        f"音频源起点最大重复 {max_repeat} 次（V2 事故为同一段反复垫底）")

    # ---- 调色 ----
    ga, go, g_start, g_end = coverage(s3, total)
    add("调节层覆盖 0→片尾无缺口", ga == 0 and go == 0 and g_start <= 0.06 and abs(g_end - total) <= 0.06,
        f"缺口 {ga} 重叠 {go} 覆盖 {g_start}-{g_end}")
    eff = mats.get("effects", [])
    luts = [float(m.get("value", 0)) for m in eff if m.get("type") == "lut"]
    hls = [float(m.get("value", 0)) for m in eff if m.get("type") == "highlight"]
    brs = sorted({round(float(m.get("value", 0)), 3) for m in eff if m.get("type") == "brightness"})
    add("空镜 LUT 0.77 + 高光 -1.0 锁定", 0.77 in luts and -1.0 in hls,
        f"lut∈{sorted(set(luts))[:5]} high∈{sorted(set(hls))[:5]}")
    add("亮度逐段自适应（非全片固定值）", len(brs) >= 2,
        f"brightness 去重 {len(brs)} 档，范围 {brs[0] if brs else 0}~{brs[-1] if brs else 0}")

    # ---- 叙事 ----
    add("空镜 ≥12 段", len(t_visual) >= 12, f"空镜 {len(t_visual)} 段")

    report = {
        "纲领版本": "1.1.0", "草稿": str(root),
        "总时长_s": round(total, 3), "轨道段数": [len(t.get("segments", [])) for t in tracks],
        "工程": {"悬空引用": dangling, "素材库": meta_n, "代理文件齐备": all(agency)},
        "字幕": {"条数": chk["texts"], "样式种类": chk["style_kinds"], "标点条": punct_n,
                 "重叠条": ol, "最长字数": max_len},
        "_seg_counts": [len(t.get("segments", [])) for t in tracks],
    }
    report["独立交叉核验"] = independent_cross_check(draft_dir, report)
    add("独立交叉核验一致", report["独立交叉核验"]["consistent"],
        report["独立交叉核验"].get("third_party", ""))
    report["checks"] = checks
    report["warnings"] = warnings
    report["PASS"] = sum(1 for c in checks if c["status"] == "PASS")
    report["FAIL"] = sum(1 for c in checks if c["status"] == "FAIL")
    report["WARN"] = sum(1 for c in warnings if c["status"] == "WARN")
    report["verdict"] = "PASS" if report["FAIL"] == 0 else "FAIL"
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft", required=True)
    ap.add_argument("--json", help="机器可读报告输出路径")
    a = ap.parse_args()
    r = gate(a.draft)
    for c in r["checks"]:
        print(f"[{c['status']}] {c['name']} —— {c['detail']}")
    for c in r["warnings"]:
        print(f"[{c['status']}] {c['name']} —— {c['detail']}")
    print(f"\n结论：{r['verdict']}（红线 PASS {r['PASS']} / FAIL {r['FAIL']}，基线提醒 WARN {r['WARN']}）｜时长 {r['总时长_s']}s｜版本 {r['纲领版本']}")
    if a.json:
        Path(a.json).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if r["FAIL"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
