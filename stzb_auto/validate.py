"""模拟前的严格校验：缺武将 / 缺战法 / 缺宝物，一次列全，不修正（PLAN §4.5、§4.6）。

两层校验的理由：

  · 这里（Python 侧）负责**人话**：缺在第几个将、第几个槽、下一步怎么办，而且一次报全；
  · 桥里（`engine/bridge.mts`）还要再查一遍 —— 引擎的 `buildGeneral` / `attachSkills`
    对未知 id 是**静默丢掉**的，不能让它兜底。

错误（会拦住模拟）只有「引擎根本算不了」的项目：
    缺武将 / 缺战法 / 缺宝物 / 词条不属于这件宝物 / 兵种引擎没有 / 队伍不是三将
    学习战法超过 2 个 / 同一个战法填了两遍 / 主战法重复填 / 加点方向无效

警告（照样算，但要把话说清楚）只针对**引擎会静默改掉**的输入：
    等级超出引擎 40~50（按边界算）、红度超出 0~5、战法等级超出 1~10（典藏 1~15）、
    词条数值不在官方区间（照原值算）。

口径来源：PLAN §4.5 的表格（缺/异常时怎么办）与 §4.6（未知 id 必须整批报错）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import points, profiles

POSITIONS = ("大营", "中军", "前锋")

#: 引擎 `buildGeneral` 的等级边界（超出会被静默夹到边界）
ENGINE_LEVEL_RANGE = (40, 50)
#: 红度边界（引擎同样会夹）
REDNESS_RANGE = (0, 5)
#: 战法等级边界（`skillLevels.clampLevel`）
SKILL_LEVEL_RANGE = (1, 10)
#: 一个将最多几条学习战法（主战法由引擎自动挂）
MAX_LEARNED_SKILLS = 2


@dataclass(frozen=True)
class Issue:
    """一条校验结果。`kind` 只用于分类，`text` 是给人看的整句。"""

    kind: str
    text: str


@dataclass
class Report:
    """一支队伍的校验结果：`errors` 拦住模拟，`warnings` 只是提醒。"""

    label: str
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def lines(self) -> list[str]:
        """打印用：`[不可模拟] 标签` + 逐条；警告单独起一行一个「注意：」。"""
        out: list[str] = []
        if self.errors:
            out.append(f"[不可模拟] {self.label}")
            out += [f"  {issue.text}" for issue in self.errors]
        out += [f"  注意：{issue.text}" for issue in self.warnings]
        return out


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------

def _number(value) -> int | None:
    """能当整数用的才算数（`"41"` 也认；`None` / 小数 / 空串不认）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _named(value, ident=None) -> str:
    """`程昱(100787)` / `h9999` —— 名字和 id 相同时不重复写。"""
    text = str(value if value is not None else "—")
    if ident is None or str(ident) == text:
        return text
    return f"{text}({ident})"


# --------------------------------------------------------------------------
# 一个将 / 一支队伍
# --------------------------------------------------------------------------

def _check_level(slot: dict, where: str, report: Report) -> None:
    level = _number(slot.get("level"))
    if level is None:
        report.warnings.append(Issue("level", f"{where} 没填等级，引擎按 40 算"))
        return
    low, high = ENGINE_LEVEL_RANGE
    if not low <= level <= high:
        clamped = min(high, max(low, level))
        report.warnings.append(
            Issue("level", f"{where} 等级 {level} 超出引擎范围 {low}~{high}（引擎按 {clamped} 算）"))


def _check_redness(slot: dict, where: str, report: Report) -> None:
    redness = slot.get("redness")
    if redness is None:
        return
    value = _number(redness)
    low, high = REDNESS_RANGE
    if value is None:
        report.errors.append(Issue("redness", f"红度：{where} 红度不是整数（{redness!r}）"))
    elif not low <= value <= high:
        clamped = min(high, max(low, value))
        report.warnings.append(
            Issue("redness", f"{where} 红度 {value} 超出 {low}~{high}（引擎按 {clamped} 算）"))


def _check_troop(slot: dict, where: str, tables: profiles.Tables, report: Report) -> None:
    troop = slot.get("secondaryTroop")
    traits = slot.get("traits") or []
    if traits and tables.troop_traits:
        allowed = tables.troop_traits.get(troop, [])
        if (not isinstance(traits, list) or len(traits) > 2
                or any(t not in allowed for t in traits) or len(set(traits)) != len(traits)):
            report.errors.append(Issue("troop", f"{where} 请选择至多两个不同的本兵种特性"))
    if not troop:
        return  # 不填 = 用武将基础兵种，合法
    if not tables.troop(troop):
        report.errors.append(Issue(
            "troop", f"兵种定不下来：{troop} ← {where}（引擎 46 个二级兵种里没有）"))


def _check_skills(slot: dict, where: str, hero: dict | None,
                  tables: profiles.Tables, report: Report) -> None:
    skills = slot.get("skills") or []
    if not isinstance(skills, list):
        report.errors.append(Issue("skill", f"缺战法：{where} 的 skills 要写成列表"))
        return
    if len(skills) > MAX_LEARNED_SKILLS:
        report.errors.append(Issue(
            "skill", f"队伍结构：{where} 填了 {len(skills)} 个学习战法；"
                     f"一个将只有「主战法 + {MAX_LEARNED_SKILLS} 个学习战法」，多的请删掉"))
    seen: set[str] = set()
    for number, skill in enumerate(skills, start=1):
        if not isinstance(skill, dict) or not (skill.get("id") or skill.get("name")
                                               or skill.get("gameId")):
            report.errors.append(Issue("skill", f"缺战法：{where} 第{number}槽没填战法 id"))
            continue
        if not skill.get("id"):
            # 战报里有、引擎没有的战法：保留名字与游戏 id，报错时才定位得到（PLAN §4.5）
            label = _named(skill.get("name"), skill.get("gameId"))
            report.errors.append(Issue(
                "skill", f"缺战法：{label} ← {where} 第{number}槽（引擎战法表里没有）"))
            continue
        skill_id = str(skill["id"])
        if "@" in skill_id:
            report.errors.append(Issue(
                "skill", f"缺战法：{skill_id} ← {where} 第{number}槽（等级写在 level 字段，"
                         f"不要拼在 id 里）"))
            continue
        definition = tables.skill(skill_id)
        if not definition:
            report.errors.append(Issue(
                "skill", f"缺战法：{skill_id} ← {where} 第{number}槽（引擎战法表里没有）"))
            continue
        if hero is not None and skill_id == str(hero.get("mainSkillId")):
            report.errors.append(Issue(
                "skill", f"主战法重复：{_named(skill.get('name') or skill_id, skill_id)}"
                         f" ← {where} 第{number}槽（引擎自动挂主战法，别重复填）"))
            continue
        if skill_id in seen:
            report.errors.append(Issue(
                "skill", f"战法重复：{where} 第{number}槽又填了一遍 {skill_id}"))
        seen.add(skill_id)
        level = skill.get("level", 10)
        value = _number(level)
        low, high = 1, definition.get("maxLevel", 10)
        if value is None:
            report.warnings.append(Issue(
                "skill", f"{where} 第{number}槽没填战法等级，引擎按 10 级算"))
        elif not low <= value <= high:
            clamped = min(high, max(low, value))
            report.warnings.append(Issue(
                "skill", f"{where} 第{number}槽战法等级 {value} 超出 {low}~{high}"
                         f"（引擎按 {clamped} 级算）"))

    main_level = slot.get("mainSkillLevel")
    if main_level is not None:
        value = _number(main_level)
        low, high = SKILL_LEVEL_RANGE
        if value is None:
            report.warnings.append(Issue(
                "skill", f"{where} 的主战法等级不是整数（{main_level!r}），引擎按 {high} 级算"))
        elif not low <= value <= high:
            clamped = min(high, max(low, value))
            report.warnings.append(Issue(
                "skill", f"{where} 主战法等级 {value} 超出 {low}~{high}（引擎按 {clamped} 级算）"))


def _check_treasure(slot: dict, where: str, tables: profiles.Tables, report: Report) -> None:
    gear = slot.get("treasure")
    if not gear:
        return
    if not isinstance(gear, dict):
        report.errors.append(Issue("treasure", f"缺宝物：{where} 的 treasure 要写成对象"))
        return
    treasure_id = gear.get("treasureId")
    if treasure_id is None:
        report.errors.append(Issue("treasure", f"缺宝物：{where} 没写 treasureId"))
        return
    try:
        treasure = tables.treasure(int(treasure_id))
    except (TypeError, ValueError):
        treasure = None
    if not treasure:
        report.errors.append(Issue(
            "treasure", f"缺宝物：{treasure_id} ← {where}（当前引擎表里没有）"))
        return

    if not treasure.get("supported", True):
        reason = "内政宝物不参与战斗" if treasure.get("policyTag") else "引擎尚未支持该阶段的固有效果"
        report.errors.append(Issue("treasure", f"{where} 的{treasure['name']}仅供查阅，{reason}"))
        return
    limit = treasure.get("maxLevel", 10)
    level = _number(gear.get("level", limit))
    if level is None or not 0 <= level <= limit:
        report.errors.append(Issue("treasure", f"{where} 的{treasure['name']}等级应为 0~{limit}"))

    affix = gear.get("affix")
    if not affix and not gear.get("code"):
        return
    if not isinstance(affix, dict):
        report.errors.append(Issue("treasure", f"{where} 的词条编码 {gear.get('code')} 未解出，请重新选择词条"))
        return
    name = str(affix.get("name") or "")
    pool = list(treasure.get("affixPool") or [])
    if not name:
        report.errors.append(Issue("treasure", f"宝物词条：{where} 的 {treasure['name']} 没写词条名"))
        return
    bounds = tables.affix(name)
    if bounds is None:
        report.errors.append(Issue(
            "treasure", f"宝物词条：引擎词条表里没有「{name}」← {where}"))
        return
    if pool and name not in pool:
        report.errors.append(Issue(
            "treasure", f"宝物词条：「{name}」不属于 {treasure['name']} ← {where}"
                       f"（可选：{'、'.join(pool)}）"))
        return
    if not bounds.get("supported", True):
        report.errors.append(Issue("treasure", f"{where} 的「{name}」仅供查阅，引擎尚未支持该词条"))
        return
    if gear.get("code"):
        decoded = tables.decode_affix(gear["code"])
        expected = decoded["affix"]
        if not expected or expected["value"] is None:
            report.errors.append(Issue("treasure", f"{where} 的{decoded['note']}，请编辑宝物填写实效"))
            return
        if (expected["group"] != treasure["affixGroup"] or expected["name"] != name
                or expected["value"] != affix.get("value")):
            report.errors.append(Issue("treasure",
                f"{where} 的编码 {gear['code']} 与{treasure['name']}的词条或实效不符，请重新选择"))
            return
    if "grade" in affix and affix.get("value") is None:
        report.errors.append(Issue("treasure", f"{where} 的「{name}」实效待核，请编辑宝物填写实效"))
        return
    if affix.get("mapping") == "档表存疑":
        report.warnings.append(Issue("treasure",
            f"{where} 的「{name}」第 {affix['grade']} 档档表存疑，暂按表中 {affix['value']}% 计算"))
    value = _number(affix.get("value"))
    if value is None:
        report.errors.append(Issue(
            "treasure", f"宝物词条：{where} 的「{name}」没写数值（value）"))
        return
    low, high = bounds.get("min"), bounds.get("max")
    if low is not None and high is not None and not float(low) <= value <= float(high):
        if bounds.get("unit") == "count":
            report.errors.append(Issue("treasure", f"{where} 的「{name}」次数须为 {low}～{high} 次"))
            return
        report.warnings.append(Issue(
            "treasure", f"{where} 的「{name}」数值 {value} 不在官方区间 {low}~{high}"
                        f"（手动数值按原值计算）"))


def _check_troops(slot: dict, where: str, report: Report) -> None:
    troops = slot.get("troops")
    if troops is None:
        return
    value = _number(troops)
    if value is None or value <= 0:
        report.errors.append(Issue("troops", f"兵力：{where} 的兵力要写正整数（{troops!r}）"))


def check_slot(slot, index: int, tables: profiles.Tables, report: Report) -> None:
    if not isinstance(slot, dict):
        report.errors.append(Issue("slot", f"{POSITIONS[index]}：这个位置不是对象"))
        return
    where = POSITIONS[index]
    hero_id = slot.get("heroId")
    hero = tables.hero(hero_id)
    if not hero_id:
        label = _named(slot.get("heroName"), slot.get("heroGameId"))
        if label == "—":
            report.errors.append(Issue("hero", f"缺武将：{where} 没填 heroId"))
        else:
            report.errors.append(Issue(
                "hero", f"缺武将：{label} ← {where}（引擎武将表里没有）"))
    elif hero is None:
        report.errors.append(Issue("hero", f"缺武将：{hero_id} ← {where}（引擎武将表里没有）"))
    _check_level(slot, where, report)
    _check_redness(slot, where, report)
    if slot.get("pointStat") not in (None, "") and slot["pointStat"] not in points.STATS:
        report.errors.append(Issue("points", f"{where} 加点方向无效，请选择自动、攻击、防御、谋略或速度"))
    _check_troop(slot, where, tables, report)
    _check_skills(slot, where, hero, tables, report)
    _check_treasure(slot, where, tables, report)
    _check_troops(slot, where, report)


def validate_team(team: dict, tables: profiles.Tables, label: str | None = None) -> Report:
    """一支队伍（引擎 id 口径，PLAN §4.7）→ `Report`。"""
    report = Report(str(label or team.get("name") or "队伍"))
    slots = team.get("slots")
    if not isinstance(slots, list) or len(slots) != 3:
        count = len(slots) if isinstance(slots, list) else 0
        report.errors.append(Issue(
            "slot", f"队伍要 3 个将（大营/中军/前锋），现在 {count} 个"))
        return report
    for index in range(3):
        check_slot(slots[index], index, tables, report)
    return report
