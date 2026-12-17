"""从三个网易公开 JSON 生成离线宝物图鉴（PLAN §9）。只读本地输入。

下载 https://g0.gph.netease.com/ngsocial/community/stzb/cfg/{文件名}.json?gameid=g10
到同一目录后执行 python tools/gear_snapshot.py 目录。档位按完整 id 对齐，不能按列表顺序。
"""
import json
import re
import sys
from pathlib import Path


def snapshot(folder):
    def read(name):
        return json.loads((folder / f"{name}.json").read_text(encoding="utf-8-sig"))

    items = read("gear_id")
    rows = read("gear_feature")
    groups = read("gear_feature_extra")
    ids = {r["id"] for r in items}
    codes = {r["id"]: r for r in rows}
    if len(ids) != len(items) or len(codes) != len(rows) or not items:
        raise ValueError("宝物或词条编码重复，或图鉴为空")
    definitions, pools, features = {}, {}, {}
    for group in sorted(groups, key=lambda r: r["groupId"]):
        g = group["groupId"]
        pool = pools[g] = []
        for info in sorted(group["featureInfo"], key=lambda r: r["featureId"]):
            name, desc = info["effectName"], info["effectDesc"]
            prefix = g * 100 + len(pool) + 1
            if info["featureId"] != prefix * 100 + 1 or prefix in features:
                raise ValueError(f"词条序号异常 {info}")
            pool.append(name)
            lo, pct, hi = re.findall(r"#(\d+)(%?)[~-](\d+)%?#", desc)[0]
            unit = ("percent" if pct else "count" if name in ("惑言", "善战")
                    else "round" if "#回合" in desc else "point")
            definition = dict(min=int(lo), max=int(hi), unit=unit, desc=desc)
            if definitions.setdefault(name, definition) != definition:
                raise ValueError(f"同名词条描述不一致 {name}")
            # 明确保留末两位（含跳号）、quality 和 advance，不假设满级一定排在最后。
            variants = {}
            for code in sorted(k for k in codes if k // 100 == prefix):
                row = codes.pop(code)
                if row["name"] != name or row["gear_type"] != g or row["advance"] not in (0, 1):
                    raise ValueError(f"词条与组不符 {row}")
                variants[code % 100] = [row["quality"], row["advance"]]
            if not variants or sum(pair[1] for pair in variants.values()) != 1:
                raise ValueError(f"满级标记异常 {prefix}")
            features[prefix] = variants
    if codes:
        raise ValueError(f"孤立词条 {list(codes)}")
    for item in items:
        item["name"] = item["name"].strip()
        if item["featureGroup"] not in pools or item["nextGearId"] not in ids | {0}:
            raise ValueError(f"缺少进阶或词条组 {item['id']}")
    return dict(treasures=sorted(items, key=lambda r: r["id"]), affixGroups=pools,
                affixes=definitions, variants=features)


if __name__ == "__main__":
    data = snapshot(Path(sys.argv[1]))
    # 每件宝物、每组词条单独占一行，方便更新时对照差异。
    def encode(obj):
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

    blocks = []
    for key, value in data.items():
        if isinstance(value, list):
            lines = [encode(v) for v in value]
            left, right = "[", "]"
        else:
            lines = [encode(str(k)) + ": " + encode(v) for k, v in value.items()]
            left, right = "{", "}"
        blocks.append(f'  "{key}": {left}\n    ' + ",\n    ".join(lines) + "\n  " + right)
    target = Path(__file__).resolve().parents[1] / "stzb_auto/static/gear.json"
    target.write_text("{\n" + ",\n".join(blocks) + "\n}\n", encoding="utf-8")
