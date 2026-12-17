"""我方队伍：一支一个 JSON（`teams/<名字>.json`），与敌方档案同构。

结构（与 PLAN §4.7 一致；slots 顺序固定为 大营 / 中军 / 前锋）：

    {
      "name": "蜀弓",
      "morale": 120,
      "slots": [
        {"heroId": "h794", "level": 41, "redness": 5,
         "add": {"attack": 0, "defense": 0, "strategy": 50, "speed": 0},
         "secondaryTroop": "长弓兵", "traits": [],
         "skills": [{"id": "heneishize", "level": 10}],
         "treasure": {"treasureId": 1051, "level": 10, "affix": {"name": "筹算", "value": 3}}}
      ]
    }

三件事在这里：

1. **读写**：`load_all` / `load` / `save`（`folder` 可换目录，测试用）。
2. **交互式新建**：`wizard()` —— 按 大营/中军/前锋 依次问，名字对不上就当场给候选重问。
3. **从战报档案转队伍**：`from_archive()` —— 敌方部队只有战报，没有队伍文件。

兵力口径（PLAN §4.8）也在这一层：`apply_troops()`：
    full   满编（去掉每将 troops，让引擎自己按 `等级/红度` 算）
    actual 战报实际（档案里带的 `troops`；缺一个就按满编补并在信息里说明）
    数字   指定总数，按三将满编兵力比例摊（余数按小数部分从大到小分，平局给前面的）
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import paths, points, profiles, protocol
from .vendor import gamedata

POSITIONS = ("大营", "中军", "前锋")
DEFAULT_LEVEL = 40
DEFAULT_MORALE = 120
DEFAULT_TROOP = {"archer": "长弓兵", "infantry": "禁卫", "cavalry": "轻骑兵"}


# --------------------------------------------------------------------------
# 读写
# --------------------------------------------------------------------------

def files(folder: Path | str | None = None) -> list[Path]:
    root = Path(folder or paths.TEAMS_DIR)
    if not root.is_dir():
        return []
    return sorted(root.glob("*.json"))


def refresh_gear(team, tables=None):
    """队伍文件和导入 JSON 共享解码。无原始编码的手填效果保持不变。"""
    for slot in team.get("slots") or []:
        gear = slot.get("treasure") if isinstance(slot, dict) else None
        if not isinstance(gear, dict) or not gear.get("code"):
            continue
        tables = tables or profiles.Tables.load()
        gear.update(tables.decode_affix(gear["code"]))
    source = team.get("source")
    if isinstance(source, dict) and isinstance(source.get("note"), str):
        source["note"] = source["note"].replace("词条末位是协议原值，效果数值未核实。",
                                              "战报词条按档表推定，存疑项请以游戏为准。")
    return tables


def load_all(folder: Path | str | None = None) -> list[dict]:
    teams = []
    tables = None
    for path in files(folder):
        try:
            team = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        tables = refresh_gear(team, tables)
        team.setdefault("name", path.stem)
        team["_path"] = str(path)
        teams.append(team)
    return teams


def load(name: str, folder: Path | str | None = None) -> dict | None:
    for team in load_all(folder):
        if team.get("name") == name or Path(team["_path"]).stem == name:
            return team
    return None


def save(team: dict, folder: Path | str | None = None) -> Path:
    root = Path(folder or paths.TEAMS_DIR)
    root.mkdir(parents=True, exist_ok=True)
    name = str(team.get("name") or "未命名").strip().replace("/", "_").replace("\\", "_")
    team = {key: value for key, value in team.items() if not key.startswith("_")}
    team["name"] = name
    path = root / f"{name}.json"
    _write(path, team)
    return path


def _write(path, team):
    """先写同目录临时文件，避免编辑、同步中断时截断原队伍。"""
    f = NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False)
    tmp = Path(f.name)
    try:
        with f:
            json.dump(team, f, ensure_ascii=False, indent=2)
            f.write("\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def apply_levels(team, levels):
    """只同步武将等级，手填的自由点数不随等级重新分配。"""
    if not isinstance(team, dict) or not isinstance(team.get("slots"), list):
        return False
    changed = False
    for slot in team["slots"]:
        if not isinstance(slot, dict) or not isinstance(slot.get("heroId"), str):
            continue
        level = levels.get(slot.get("heroId"))
        if level is not None and slot.get("level") != level:
            slot["level"] = level
            changed = True
    return changed


def update_files(update):
    """直接读原 JSON，避免把读取时换算的宝物等字段写回。只替换有变化的文件。"""
    updated, failed = [], []
    for path in files():
        if path.is_symlink():
            continue
        try:
            team = json.loads(path.read_text(encoding="utf-8"))
            if not update(team):
                continue
            _write(path, team)
            updated.append(path.stem)
        except (OSError, ValueError):
            failed.append(path.name)
    return updated, failed


def sync_levels(levels):
    return update_files(lambda team: apply_levels(team, levels)) if levels else ([], [])


def describe(team: dict, tables: profiles.Tables | None = None) -> str:
    """一行摘要：`蜀弓  大营 荀彧41(5红) / 中军 司马懿41(0红) / 前锋 曹操41(3红)`

    给了 `tables` 就写武将名（没有就用 heroId）。
    """
    slots = team.get("slots") or []
    parts = []
    for index, slot in enumerate(slots[:3]):
        hero_id = slot.get("heroId") or "?"
        hero = tables.hero(hero_id) if tables and slot.get("heroId") else None
        label = (hero or {}).get("name") or hero_id
        parts.append(f"{POSITIONS[index]} {label}{slot.get('level', '?')}({slot.get('redness', 0)}红)")
    return f"{team.get('name') or '未命名'}  " + " / ".join(parts or ["未配置"])


# --------------------------------------------------------------------------
# 名字 → 引擎 id（向导用）
# --------------------------------------------------------------------------

def _int(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def find_hero(tables: profiles.Tables, token: str) -> tuple[dict | None, str]:
    """名字 / `hXX` / 游戏武将 id → 引擎武将行；对不上时把候选写进第二项。"""
    token = token.strip()
    if not token:
        return None, "没填"
    direct = tables.hero(token)
    if direct:
        return direct, ""
    number = _int(token)
    if number is not None:
        short = tables.hero(f"h{number}")
        if short:
            return short, ""
        if number >= 10000:  # 游戏武将 id，例如 100024
            res = tables.resolve_hero(number)
            if res["engine"]:
                return tables.hero(res["engine"]), res["why"]
            return None, res["why"]
        return None, f"引擎武将表里没有 {token}"
    pool = [hero for hero in tables.heroes if hero.get("name") == token]
    if len(pool) == 1:
        return pool[0], ""
    if not pool:
        return None, f"引擎里没有「{token}」"
    options = "、".join(f"{hero['id']}（{hero.get('mainSkillName') or '无主战法'}）" for hero in pool)
    return None, f"「{token}」有 {len(pool)} 个同名将：{options}；请输入 hXX"


def find_skill(tables: profiles.Tables, token: str) -> tuple[dict | None, str]:
    token = token.strip()
    if not token:
        return None, "没填"
    pool = [skill for skill in tables.skills if skill.get("name") == token or skill.get("id") == token]
    if len(pool) == 1:
        return pool[0], ""
    if not pool:
        for skill in tables.main_skills:
            if skill.get("name") == token or skill.get("id") == token:
                return None, f"「{token}」是主战法（引擎自动挂），不用填"
        return None, f"引擎里没有可学的「{token}」"
    options = "、".join(f"{skill['id']}（{skill.get('type')}）" for skill in pool)
    return None, f"「{token}」有 {len(pool)} 个同名战法：{options}；请输入战法 id"


def find_treasure(tables: profiles.Tables, token: str) -> tuple[dict | None, str]:
    token = token.strip()
    if not token:
        return None, "没填"
    number = _int(token)
    if number is not None:
        found = tables.treasure(number)
        return (found, "") if found else (None, f"引擎宝物表里没有 {number}")
    pool = [item for item in tables.treasures if item.get("name") == token]
    if len(pool) == 1:
        return pool[0], ""
    return None, f"引擎宝物表里没有「{token}」"


# --------------------------------------------------------------------------
# 交互式新建
# --------------------------------------------------------------------------

def _ask_number(ask, tell, prompt: str, default: int, low: int | None = None,
                high: int | None = None) -> int:
    raw = ask(prompt).strip()
    if not raw:
        return default
    value = _int(raw)
    if value is None:
        tell(f"  「{raw}」不是整数，先按 {default} 算。")
        return default
    return value


def _ask_hero(tables: profiles.Tables, ask, tell, position: str) -> dict | None:
    while True:
        token = ask(f"? {position} 武将（名字 / hXX / 游戏 id；q=放弃）: ").strip()
        if not token or token.lower() == "q":
            return None
        hero, why = find_hero(tables, token)
        if hero:
            if why:
                tell(f"  → {hero['name']}（{hero['id']}，{why}）")
            return hero
        tell(f"  {why}")


def _ask_troop(tables: profiles.Tables, ask, tell, hero: dict) -> str | None:
    default = DEFAULT_TROOP.get(str(hero.get("troopType")), "")
    while True:
        prompt = f"? {hero['name']} 的二级兵种"
        prompt += f"（回车={default}）: " if default else "（回车=用基础兵种）: "
        token = ask(prompt).strip()
        if not token:
            return default or None
        if tables.troop(token):
            return token
        tell(f"  引擎没有「{token}」这个二级兵种，换个名字（可在 python -m stzb_auto catalog 里查）。")


def _ask_skills(tables: profiles.Tables, ask, tell) -> list[dict]:
    while True:
        raw = ask("? 学习战法（名字或 id，空格分隔，最多 2 个；回车=不填）: ").strip()
        if not raw:
            return []
        tokens = [piece for piece in raw.replace(",", " ").replace("，", " ").split() if piece]
        skills, problems = [], []
        for token in tokens:
            skill, why = find_skill(tables, token)
            if skill:
                skills.append({"id": skill["id"], "level": 10})
            else:
                problems.append(f"{token}（{why}）")
        if problems:
            tell("  这几个没认出来：" + "、".join(problems) + "；这一步重来。")
            continue
        if len(skills) > 2:
            tell("  最多 2 个学习战法（主战法引擎自动挂），这一步重来。")
            continue
        return skills


def _ask_treasure(tables: profiles.Tables, ask, tell, hero: dict) -> dict | None:
    while True:
        token = ask(f"? {hero['name']} 的宝物（名字 / id；回车=不带）: ").strip()
        if not token:
            return None
        gear, why = find_treasure(tables, token)
        if not gear:
            tell(f"  {why}")
            continue
        if not gear.get("supported", True):
            tell(f"  {gear['name']}仅供查阅，引擎尚未支持，请换一件宝物")
            continue
        limit = gear.get("maxLevel", 10)
        level = _ask_number(ask, tell, f"?   宝物等级（回车={limit}）: ", limit, 0, limit)
        treasure = {"treasureId": gear["id"], "level": level}
        pool = [n for n in gear.get("affixPool", []) if (tables.affix(n) or {}).get("supported", True)]
        while True:
            name = ask(f"?   锻造词条（{'、'.join(pool)}；回车=不锻）: ").strip()
            if not name:
                return treasure
            if name not in pool:
                tell(f"  {gear['name']} 只能出这些词条：{'、'.join(pool)}")
                continue
            bounds = tables.affix(name) or {}
            default = bounds.get("max") or 0
            value = _ask_number(ask, tell, f"?   词条数值（{name} 官方 {bounds.get('min')}~{bounds.get('max')}；"
                                           f"回车={default}）: ", int(default))
            treasure["affix"] = {"name": name, "value": value}
            return treasure


def ask_team(tables: profiles.Tables, ask=input, tell=print,
             name: str | None = None, folder: Path | str | None = None,
             save_it: bool = True, ask_points: bool = True) -> dict | None:
    """按 大营/中军/前锋 问出一支队伍；中途 `q` 放弃（返回 None）。

    `ask_points=False` 用于「手输对手」：加点交给模拟时的统一询问（会写缓存），
    不在这里问第二遍。
    """
    if name is None:
        name = ask("? 队伍名（回车=未命名；q=放弃）: ").strip() or "未命名"
    if name.lower() == "q":
        return None
    slots = []
    for position in POSITIONS:
        tell(f"  —— {position} ——")
        hero = _ask_hero(tables, ask, tell, position)
        if hero is None:
            tell("  没选武将，这支队伍先不建。")
            return None
        level = _ask_number(ask, tell, f"?   等级（回车={DEFAULT_LEVEL}）: ", DEFAULT_LEVEL)
        redness = _ask_number(ask, tell, "?   红度 0~5（回车=0）: ", 0)
        add = points.ask_slot_add(ask, tell, hero, level, redness) if ask_points else None
        troop = _ask_troop(tables, ask, tell, hero)
        skills = _ask_skills(tables, ask, tell)
        main_level = _ask_number(ask, tell, "?   主战法等级（回车=10）: ", 10)
        treasure = _ask_treasure(tables, ask, tell, hero)
        slot = {"heroId": hero["id"], "level": level, "redness": redness,
                "skills": skills, "mainSkillLevel": main_level}
        if add is not None:
            slot["add"] = add
        if troop:
            slot["secondaryTroop"] = troop
        if treasure:
            slot["treasure"] = treasure
        slots.append(slot)
    morale = _ask_number(ask, tell, f"? 队伍士气（回车={DEFAULT_MORALE}）: ", DEFAULT_MORALE)
    team = {"name": name, "morale": morale, "slots": slots}

    from . import validate

    report = validate.validate_team(team, tables)
    if report.lines():
        for line in report.lines():
            tell(line)
    if not report.ok:
        again = ask("? 有问题，仍然保存？（y/N）: ").strip().lower()
        if again not in ("y", "yes", "是"):
            return None
    if save_it:
        path = save(team, folder)
        tell(f"  已保存 {path}")
    return team


def wizard(tables: profiles.Tables | None = None, ask=input, tell=print,
           folder: Path | str | None = None) -> dict | None:
    """`python -m stzb_auto team` 的入口。"""
    tables = tables or profiles.Tables.load()
    team = ask_team(tables, ask=ask, tell=tell, folder=folder)
    if team is not None:
        tell("  " + describe(team, tables))
    return team


# --------------------------------------------------------------------------
# 战报档案 → 队伍（敌方）
# --------------------------------------------------------------------------

def from_archive(heroes: list[dict], tables: profiles.Tables, name: str, *,
                 observed_only=False) -> tuple[dict, list[str]]:
    """一侧战报档案（`protocol.heroes`）→ 引擎口径队伍 + 说明。

    主战法：战报的三个槽里包含主战法，而引擎的 `buildGeneral` 会自动挂主战法 ——
    所以这里按**游戏武将表**的主战法 id 把它剔掉，剩下最多 2 个学习战法。
    个别战报的槽位里找不到主战法（守方行序问题，见 STATUS G2）时只取前 2 个并写明丢了哪个，
    宁可标出来，不悄悄多挂一个战法。
    """
    slots: list[dict] = []
    notes: list[str] = []
    for index, hero in enumerate(heroes[:3]):
        where = POSITIONS[index]
        res = profiles.resolve_hero_row(hero, tables)
        known = gamedata.hero(hero.get("hero_id"))
        main_game = known[6] if known and len(known) > 6 else None
        engine_main = (tables.hero(res["hero"]) or {}).get("mainSkillId") if res["hero"] else None
        skills: list[dict] = []
        main_level = None
        for skill, engine_id in zip(hero.get("skills") or [], res["skills"]):
            if main_game and skill.get("id") == main_game:
                main_level = skill.get("level")
                continue
            if engine_main and engine_id == engine_main:
                main_level = skill.get("level")
                continue
            if not engine_id:
                # 引擎没有这个战法：保留名字与游戏 id，校验时能定位（PLAN §4.5）
                skills.append({"name": skill.get("name") or str(skill.get("id")),
                               "gameId": skill.get("id"), "level": skill.get("level", 10)})
                continue
            skills.append({"id": engine_id, "level": skill.get("level", 10)})
        if len(skills) > 2:
            dropped = skills[2:]
            skills = skills[:2]
            notes.append(f"{where} {hero.get('name')}：战报槽位里没有主战法，只取前 2 个学习战法"
                         f"（丢掉 {'、'.join(str(item.get('id') or item.get('name')) for item in dropped)}）")
        slot = {"heroId": res["hero"], "level": hero.get("level"), "redness": hero.get("redness", 0)}
        # 同步旧队时不要把模拟用的默认满级、空战法或假设红度写回。
        if not observed_only:
            slot.update(skills=skills, mainSkillLevel=10 if main_level is None else main_level)
        else:
            if hero.get("redness_src") == "假设" or "redness" not in hero:
                slot.pop("redness")
            if main_level is not None:
                slot["mainSkillLevel"] = main_level
                slot["skills"] = skills
        if not res["hero"]:
            slot["heroName"] = hero.get("name")
            slot["heroGameId"] = hero.get("hero_id")
        if res["troop"]:
            slot["secondaryTroop"] = res["troop"]
            # 档案仅透传明确记录的特性，进阶标记 advance 无法识别具体特性。
            if isinstance(hero.get("traits"), list):
                slot["traits"] = list(hero["traits"])
        else:
            reason = next((gap["why"] for gap in res["gaps"] if gap["kind"] == "unit"), "")
            notes.append(f"{where} {hero.get('name')}：兵种定不下来（{reason or '未知'}），按基础兵种算")
        gear = hero.get("gear")
        if gear:
            treasure = {"treasureId": gear["id"], "level": gear.get("level", 0)}
            if gear.get("code"):
                treasure["code"] = gear["code"]
                treasure.update(tables.decode_affix(gear["code"]))
            elif gear.get("affix"):
                treasure["affix"] = dict(gear["affix"])
            slot["treasure"] = treasure
        if hero.get("troops"):
            slot["troops"] = hero["troops"]
        slots.append(slot)
    return {"name": name, "morale": DEFAULT_MORALE, "slots": slots}, notes


# --------------------------------------------------------------------------
# 兵力口径
# --------------------------------------------------------------------------

def _capacity(slot: dict) -> int:
    """引擎 `troopCapacity`（PLAN §2.1）；等级/红度按引擎的夹边界口径。"""
    level = _int(slot.get("level")) or DEFAULT_LEVEL
    redness = _int(slot.get("redness")) or 0
    level = min(50, max(40, level))
    redness = min(5, max(0, redness))
    return protocol.troop_capacity(level, redness)


def _split_total(total: int, caps: list[int]) -> list[int]:
    """把总兵力按满编比例摊到三将；余数按小数部分从大到小分（平局给前面的）。"""
    weights = [cap if cap > 0 else 0 for cap in caps] or [1, 1, 1]
    weight_sum = sum(weights) or len(weights)
    raw = [total * weight / weight_sum for weight in weights]
    numbers = [int(value) for value in raw]
    rest = total - sum(numbers)
    order = sorted(range(len(weights)), key=lambda i: (-(raw[i] - numbers[i]), i))
    for index in order[:max(0, rest)]:
        numbers[index] += 1
    return numbers


def apply_troops(team: dict, mode: str = "full", total: int | None = None) -> tuple[dict, dict]:
    """按 PLAN §4.8 决定三个将各带多少兵；返回 `(新队伍, 说明)`。

    `mode="full"` 时**不写** `troops` —— 满编由引擎按 `等级/红度` 自己算，我们不重复实现。
    """
    out = copy.deepcopy(team)
    slots = out.get("slots") or []
    caps = [_capacity(slot) for slot in slots]
    if total is not None:
        if total <= 0:
            raise ValueError(f"总兵力要正整数（收到 {total}）")
        numbers = _split_total(int(total), caps)
        for slot, number in zip(slots, numbers):
            slot["troops"] = number
        return out, {"mode": "total", "troops": numbers,
                     "text": f"总兵力 {total}（按满编比例摊：{'/'.join(map(str, numbers))}）"}
    if mode == "full":
        for slot in slots:
            slot.pop("troops", None)
        return out, {"mode": "full", "troops": caps,
                     "text": f"满编 {'/'.join(map(str, caps))}（引擎公式）"}
    if mode != "actual":
        raise ValueError(f"未知的兵力口径：{mode}（只能是 full / actual / 数字）")

    numbers: list[int] = []
    notes: list[str] = []
    for index, (slot, cap) in enumerate(zip(slots, caps)):
        value = _int(slot.get("troops"))
        if value and value > 0:
            numbers.append(value)
        else:
            slot.pop("troops", None)
            numbers.append(cap)
            notes.append(f"{POSITIONS[index]} 没有战报兵力，按满编 {cap} 算")
    text = f"战报实际 {'/'.join(map(str, numbers))}"
    if notes:
        text += "（" + "；".join(notes) + "）"
    return out, {"mode": "actual", "troops": numbers, "text": text}
