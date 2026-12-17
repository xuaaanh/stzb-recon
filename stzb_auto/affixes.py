"""宝物图鉴与协议词条（PLAN §9）。来源与快照格式见 tools/gear_snapshot.py。

网易 gear_feature 的完整 id 决定 quality 和 advance。末两位仅是编码后缀。
gear_feature_extra 只给区间。实效参考本地《宝物系统调研》§8.3 和
https://m.9917wan.com/news/121365/ ，按已知阶梯推定，缺失处不插值。
"""
import json
from pathlib import Path

BOOK = json.loads(Path(__file__).with_name("static").joinpath("gear.json").read_text(encoding="utf-8"))

# 下标从后缀 01 开始。常规词条 09、10 的 quality 都为 9，11 才有满级标记。
# 社区表缺十四档，原表 5~15 的 07、08 重复 10，仍提示存疑。
STEPS = {
    (5, 15): (5, 6, 7, 8, 9, 10, 10, 10, 13),
    (10, 20): (10, 11, 12, 13, 14, 15, 16, 17, 18),
    (10, 30): (10, 12, 14, 16, 18, 20, 22, 24, 26),
    (3, 9): (3, 4, 5, 6, 7, 8),
    (6, 20): (6, 8, 10, None, 12, None, 14, 16, 18),
    (1, 5): (1, 2, 3, 4),
    (2, 6): (2, 3, 4, 5),
    (3, 7): (3, 4, 5, 6),
}


def _variant(name, code, quality, advance):
    definition = BOOK["affixes"][name]
    lo, hi = definition["min"], definition["max"]
    suffix = code % 100
    if advance:
        value = hi
    elif name in ("清毅", "惑言", "识破"):
        # 三组清毅 (707/1505/1605) 和 303 的后缀完全不同，按品质档对齐。
        # 追加的品质档 3、4、8 没有可靠实效，不能误认为满级或用相邻档替代。
        value = {2: lo, 5: lo + 1, 9: lo + 2}.get(quality)
    else:
        steps = STEPS.get((lo, hi), ())
        value = steps[suffix - 1] if 1 <= suffix <= len(steps) else None
    disputed = (lo, hi) == (5, 15) and suffix in (7, 8)
    mapping = "实效待核" if value is None else "档表存疑" if disputed else "档表推定"
    # grade 是旧档案保留的原始后缀。展示用 quality 和 advance。
    return dict(name=name, code=code, group=code // 10000, index=code // 100 % 100,
                suffix=suffix, grade=suffix, quality=quality, advance=advance,
                value=value, mapping=mapping, unit=definition["unit"], range=[lo, hi],
                value_in_range=value is not None and lo <= value <= hi)


def _variants():
    result = {}
    for key, variants in BOOK["variants"].items():
        prefix = int(key)
        group, index = divmod(prefix, 100)
        name = BOOK["affixGroups"][str(group)][index - 1]
        for suffix, (quality, advance) in variants.items():
            code = prefix * 100 + int(suffix)
            result[code] = _variant(name, code, quality, advance)
    return result


VARIANTS = _variants()


def catalog(data, *, export=False):
    """旧缓存与新导出使用同一图鉴，保留引擎实际支持的范围，重复加载不扩大能力。"""
    supported = {t["id"]: t for t in data.get("treasures", ()) if t.get("supported", True)}
    engine = data.get("affixes") or {}
    groups = BOOK["affixGroups"]
    treasures = []
    for row in BOOK["treasures"]:
        item = supported.get(row["id"])
        effects = (row["policyName"] or row["skillName"]).split("；")
        treasures.append(dict(row, affixGroup=row["featureGroup"], affixPool=list(groups[str(row["featureGroup"])]),
                              effects=effects, supported=bool(item) and not row["policyTag"],
                              maxLevel=item["maxLevel"] if item and "maxLevel" in item else
                              (5 if row["quality"] == "精品" else 10)))
    definitions = {name: dict(d, supported=name in engine and engine[name].get("supported", True))
                   for name, d in BOOK["affixes"].items()}
    result = dict(data, treasures=treasures, affixGroups=groups, affixes=definitions)
    if export:
        result["affixGrades"] = {str(code): dict(row) for code, row in VARIANTS.items()}
    return result


def grade_label(affix):
    if affix.get("advance"):
        return "满级"
    if "quality" in affix and affix["quality"] is None:
        return f"未知编码 {affix['code']}"
    return f"{affix.get('quality', affix.get('grade'))}档"


def label(affix):
    value = affix.get("value")
    if "grade" not in affix:
        if BOOK["affixes"].get(affix["name"], {}).get("unit") == "count":
            return affix["name"] + ("待核" if value is None else f"{value}次")
        return f"{affix['name']}{value}"
    suffix = {"percent": "%", "point": "点", "round": "回合", "count": "次"}.get(affix.get("unit"), "")
    effect = "待核" if value is None else f"{value}{suffix}"
    mark = "存疑" if affix.get("mapping") == "档表存疑" else "推定" if value is not None else ""
    return f"{affix['name']}{effect}（{grade_label(affix)}{mark}）"
