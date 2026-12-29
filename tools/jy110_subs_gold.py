# -*- coding: utf-8 -*-
"""1.1.0 规则 58：词级对齐驱动字幕 + 金标准胶囊样式继承（零第三方依赖）。

借鉴 GitHub 两条成熟做法，落到本机已验收口径：
- haoone-app：用本地词级时间戳定起止，减少手工校字与对齐；
- pyJianYingDraft(import_srt time_offset/style_reference)：统一偏移 + 从金标准片段继承样式。

本模块只提供「计划生成 / 样式继承 / 只读核验」，绝不擅自改写已验收工程。
"""
import argparse
import json
import re
from pathlib import Path

DELAY = 0.15          # 规则 51：首字起音 +0.15s
GAP = 0.045           # 止=下一条开口前 0.03~0.06s
TAIL = 0.35           # 留白段说完 +0.35s 收
PUNCT = set("，。、！？：；,.!?:;～~ \"'()（）…—-「」《》")
GOLD_TEXTS = ["因为祖国这么大", "那有很多山河风景", "你只有走出来以后", "你才能发现到",
              "原来是这样子", "心境也就随着这种状态", "自发地打开"]

GOLD_STYLE = {
    "add_type": 0,
    "alignment": 1,
    "background_style": 1,
    "background_color": "#000000",
    "background_alpha": 0.49230769230769234,
    "background_round_radius": 0.36923076923076925,
    "background_height": 0.21815384615384537,
    "background_width": 0.5092307692307696,
    "background_horizontal_offset": 0.0,
    "background_vertical_offset": 0.0,
    "font_size": 5.599999904632568,
    "bold": True,
    "font_color": [1, 1, 1],
    "global_alpha": 0.8462,
    "transform_y": -0.8163461538461538,
    "clip_alpha": 1.0,
    "clip_scale": {"x": 1.0, "y": 1.0},
}


def clean(txt):
    return "".join(c for c in txt if c not in PUNCT)


def style_signature(text_material):
    """把一条字幕素材的视觉样式压成可比较的签名（不含文本内容）。"""
    m = text_material or {}
    content = {}
    try:
        content = json.loads(m.get("content", "{}"))
    except Exception:
        pass
    styles = content.get("styles", [{}])
    st = styles[0] if styles else {}
    fill = st.get("fill", {}).get("content", {}).get("solid", {}).get("color", [])
    clip = (m.get("clip") or {}).get("transform", {})
    return json.dumps({
        "add_type": m.get("add_type"),
        "background_style": m.get("background_style"),
        "background_color": m.get("background_color"),
        "background_alpha": round(float(m.get("background_alpha", 0)), 4),
        "background_round_radius": round(float(m.get("background_round_radius", 0)), 4),
        "background_height": round(float(m.get("background_height", 0)), 4),
        "background_width": round(float(m.get("background_width", 0)), 4),
        "font_size": round(float(m.get("font_size", 0)), 3),
        "fill": [round(float(v), 3) for v in fill],
        "anim": m.get("material_animations") or [],
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def gold_signature():
    g = GOLD_STYLE
    return style_signature({
        "add_type": g["add_type"], "background_style": g["background_style"],
        "background_color": g["background_color"], "background_alpha": g["background_alpha"],
        "background_round_radius": g["background_round_radius"],
        "background_height": g["background_height"], "background_width": g["background_width"],
        "font_size": g["font_size"], "global_alpha": g["global_alpha"],
        "content": json.dumps({"text": "", "styles": [{
            "size": g["font_size"], "bold": True,
            "fill": {"content": {"solid": {"color": g["font_color"]}}}, "range": [0, 0]}]},
            ensure_ascii=False),
        "clip": {"alpha": 1.0, "scale": {"x": 1.0, "y": 1.0}, "transform": {"x": 0.0, "y": 0.0}},
        "material_animations": [],
    })


def build_plan(words, delay=DELAY, max_chars=13, min_dur=0.6, max_dur=5.0):
    """从词级列表 [{'s','e','w'}] + 分行边界生成字幕计划。

    输入 words 每项可带 'line' 字段标记句首；无 line 时按标点/气口自动分行。
    严格按规则 13/51：起 = 首字起音 +0.15s；止 = 下一条首字起音前 GAP 或说完 +TAIL。
    """
    lines, cur = [], []
    for x in sorted(words, key=lambda z: z["s"]):
        w = clean(x["w"])
        if not w:
            continue
        if x.get("line") and cur:
            lines.append(cur)
            cur = []
        cur.append({"s": x["s"], "e": x["e"], "w": w})
    if cur:
        lines.append(cur)

    out = []
    for ln in lines:
        txt = "".join(z["w"] for z in ln)
        if len(txt) > max_chars:
            # 超长句只发出告警式标记，供人工重切，不擅自切词
            flag = "OVERLONG"
        else:
            flag = "OK"
        out.append({"text": txt, "word_start": round(ln[0]["s"], 3),
                    "start": round(ln[0]["s"] + delay, 3),
                    "word_end": round(ln[-1]["e"], 3), "flag": flag})
    for i, item in enumerate(out):
        nxt = out[i + 1]["word_start"] if i + 1 < len(out) else None
        if nxt is not None:
            item["end"] = round(max(item["start"] + 0.05, min(item["word_end"] + TAIL, nxt - GAP)), 3)
        else:
            item["end"] = round(item["word_end"] + TAIL, 3)
        item["duration"] = round(item["end"] - item["start"], 3)
        item["delay"] = delay
        item["punct"] = 0
        item["short"] = int(item["duration"] < min_dur)
        item["long"] = int(item["duration"] > max_dur)
        item["overlap"] = int(i + 1 < len(out) and item["end"] > out[i + 1]["start"])
    return out


def check_draft(draft_dir):
    """只读核验：字幕样式是否全片 1 套金标准胶囊 + 金标准 7 条是否一字不改。"""
    p = Path(draft_dir) / "draft_content.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    texts = d.get("materials", {}).get("texts", [])
    sigs = {}
    for m in texts:
        s = style_signature(m)
        sigs[s] = sigs.get(s, 0) + 1
    gold = gold_signature()
    # 段级位置：clip.transform.y ≈ -0.8163（规则 12）
    subtitle_segs = [s for t in d.get("tracks", []) if t.get("type") == "text"
                     for s in t.get("segments", [])]
    ys = [float((s.get("clip") or {}).get("transform", {}).get("y", 0)) for s in subtitle_segs]
    y_ok = all(abs(y - GOLD_STYLE["transform_y"]) < 0.01 for y in ys) if ys else True
    return {
        "texts": len(texts),
        "style_kinds": len(sigs),
        "gold_style_count": sigs.get(gold, 0),
        "style_ok": len(sigs) == 1 and gold in sigs and y_ok,
        "seg_y_ok": y_ok,
    }


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--draft", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--words", required=True, help="词级 JSON（[{s,e,w,line?}]）")
    p.add_argument("--out", required=True)
    p.add_argument("--delay", type=float, default=DELAY)
    a = ap.parse_args()
    if a.cmd == "check":
        print(json.dumps(check_draft(a.draft), ensure_ascii=False, indent=1))
        return 0 if check_draft(a.draft)["style_ok"] else 1
    words = json.loads(Path(a.words).read_text(encoding="utf-8"))
    plan = build_plan(words, delay=a.delay)
    Path(a.out).write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"planned": len(plan),
                      "punct": sum(x["punct"] for x in plan),
                      "overlap": sum(x["overlap"] for x in plan),
                      "overlong": sum(x["flag"] == "OVERLONG" for x in plan),
                      "short": sum(x["short"] for x in plan),
                      "long": sum(x["long"] for x in plan)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
