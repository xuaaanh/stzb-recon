"""宝物换算（PLAN §9）。末两位为协议档号。来源为本地《宝物系统调研》§8.3
和 https://m.9917wan.com/news/121365/ 。公开资料未公布协议序号，按各族有效档
从低到高编号为待核假设。保留档表中的重复值并标出争议。缺档不插值。
"""
STEPS = {
    (5, 15): (5, 6, 7, 8, 9, 10, 10, 10, 13, 15),
    (10, 20): (10, 11, 12, 13, 14, 15, 16, 17, 18, 20),
    (10, 30): (10, 12, 14, 16, 18, 20, 22, 24, 26, 30),
    (3, 9): (3, 4, 5, 6, 7, 8, 9),
    (6, 20): (6, 8, 10, 12, 14, 16, 18, 20),
    (5, 8): (5, 6, 7, 8),
    (1, 4): (1, 2, 3, 4),
    (1, 5): (1, 2, 3, 4, 5),
    (2, 6): (2, 3, 4, 5, 6),
}


def mapped(name, grade, definition):
    bounds = (definition.get("min"), definition.get("max"))
    steps = STEPS.get(bounds, ())
    value = steps[grade-1] if 1 <= grade <= len(steps) else None
    disputed = bounds == (5, 15) and grade in (7, 8)
    unit = "count" if name == "惑言" else definition.get("unit")
    return dict(name=name, grade=grade, value=value, unit=unit,
                mapping="未收录" if value is None else "档表存疑" if disputed else "档表推定")


def label(affix):
    value = affix.get("value")
    if "grade" not in affix:
        return f"{affix['name']}{value}"
    suffix = {"percent": "%", "point": "点", "round": "回合", "count": "次"}.get(affix.get("unit"), "")
    effect = "待核" if value is None else f"{value}{suffix}"
    mark = "存疑" if affix.get("mapping") == "档表存疑" else "推定" if value is not None else ""
    return f"{affix['name']}{effect}（{affix['grade']}档{mark}）"
