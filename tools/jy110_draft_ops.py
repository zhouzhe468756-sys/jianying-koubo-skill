# -*- coding: utf-8 -*-
"""1.1.0 规则 60：工程操作原语（模板继承 / 按段替换 / 音量包络），零第三方依赖。

借鉴 pyJianYingDraft 的模板复制、按段替换素材、音量关键帧 API 思路，
但用本机零依赖 Python 实现，不安装可能触发 SmartScreen 的二进制、不改 Python 3.13 兼容性。
所有写操作只作用于新建草稿，绝不碰已验收工程。
"""
import argparse
import json
import shutil
import time
from pathlib import Path

DUCK = 0.06
AMBIENT = 0.67
FADE_IN = 0.60
FADE_OUT = 0.50


def load(draft_dir):
    return json.loads((Path(draft_dir) / "draft_content.json").read_text(encoding="utf-8"))


def save(draft_dir, data, retries=5):
    """防 WinError 5 的原子写（剪映打开时可能短暂锁文件）。"""
    p = Path(draft_dir) / "draft_content.json"
    tmp = p.with_suffix(".json.jy110.tmp")
    for i in range(retries):
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            tmp.replace(p)
            return True
        except OSError:
            if i == retries - 1:
                raise
            time.sleep(0.4)
    return False


def clone_template(tpl_dir, dst_dir):
    """完整继承金标准母版的 materials / draft_meta_info / .agency，不修改母版。"""
    src, dst = Path(tpl_dir), Path(dst_dir)
    if dst.exists():
        raise FileExistsError(f"目标已存在，拒绝覆盖：{dst}")
    shutil.copytree(src, dst)
    for bak in dst.glob("*.bak*"):
        bak.unlink()
    return dst


def all_ids(data):
    return {m.get("id") for v in data.get("materials", {}).values()
            if isinstance(v, list) for m in v if isinstance(m, dict) and m.get("id")}


def verify_refs(data):
    ids = all_ids(data)
    bad = []
    for ti, t in enumerate(data.get("tracks", [])):
        for si, s in enumerate(t.get("segments", [])):
            for r in [s.get("material_id")] + (s.get("extra_material_refs") or []):
                if r is not None and r not in ids:
                    bad.append({"track": ti, "seg": si, "ref": r})
    return bad


def replace_segment_material(data, track_idx, seg_idx, material_id, extra_refs=None):
    """按段显式替换素材与引用，写后立即做零悬空校验（规则 38）。"""
    seg = data["tracks"][track_idx]["segments"][seg_idx]
    ids = all_ids(data)
    for r in [material_id] + (extra_refs or []):
        if r not in ids:
            raise KeyError(f"素材池不存在 {r}，拒绝写入（防 V2 悬空事故）")
    seg["material_id"] = material_id
    seg["extra_material_refs"] = list(extra_refs or [])
    bad = verify_refs(data)
    if bad:
        raise RuntimeError(f"写入后出现悬空引用 {bad[:3]}，已中止")
    return seg


def plan_volume_envelope(voice_intervals, base=AMBIENT, duck=DUCK,
                         fade_in=FADE_IN, fade_out=FADE_OUT):
    """为一段空镜生成符合规则 27/46 的音量关键帧点表 [(秒, 音量)]。

    voice_intervals: 与本空镜重叠的人声区间 [(start, end)]（时间线绝对秒）。
    无人说话 = base；人声前 fade_in 渐压到 duck，人声结束 fade_out 渐升回 base；
    句间停顿 ≤0.6s 保持压低不反复起伏；所有值限制在 [0,1]。
    """
    pts = []
    voices = []
    for a, b in sorted(voice_intervals):
        if b <= a:
            continue
        if voices and a - voices[-1][1] <= 0.6:
            voices[-1] = (voices[-1][0], b)
        else:
            voices.append((a, b))
    for a, b in voices:
        pts.extend([(round(a - fade_in, 3), base), (round(a, 3), duck),
                    (round(b, 3), duck), (round(b + fade_out, 3), base)])
    # 去重并按时间排序，夹逼到 [0,1]
    seen, out = set(), []
    for t, v in sorted(pts):
        if t not in seen:
            seen.add(t)
            out.append([t, round(max(0.0, min(1.0, v)), 4)])
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--draft", required=True)
    c = sub.add_parser("clone")
    c.add_argument("--tpl", required=True)
    c.add_argument("--dst", required=True)
    e = sub.add_parser("envelope")
    e.add_argument("--intervals", required=True, help="JSON: [[start,end], ...]")
    e.add_argument("--out")
    a = ap.parse_args()
    if a.cmd == "verify":
        bad = verify_refs(load(a.draft))
        print(json.dumps({"ok": not bad, "dangling": len(bad), "sample": bad[:5]}, ensure_ascii=False))
        return 0 if not bad else 1
    if a.cmd == "clone":
        dst = clone_template(a.tpl, a.dst)
        print(json.dumps({"cloned": str(dst)}, ensure_ascii=False))
        return 0
    pts = plan_volume_envelope(json.loads(Path(a.intervals).read_text(encoding="utf-8")))
    if a.out:
        Path(a.out).write_text(json.dumps(pts, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"points": len(pts), "values": sorted({p[1] for p in pts})}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
