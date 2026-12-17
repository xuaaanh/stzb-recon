"""实战推荐（PLAN §9）。读取全库双方三将同位对局，沿用回测净损，未直接读取协议下标。"""
import json
from collections import defaultdict

from . import backtest


def lineup(heroes, tables):
    return tuple(tables.resolve_hero(h["hero_id"])["engine"] for h in heroes)


def rank(rows):
    return sorted(rows, key=lambda r: (-r["winRate"], -(
        r["exchange"] if r["exchange"] is not None else
        float("inf") if r["enemyDead"] else 0), -r["runs"], r["mine"]))


class Matchups:
    def __init__(self, db, tables):
        self.tables = tables
        self.games = defaultdict(list)
        rows = db.db.execute("""
            SELECT r.result, a.heroes_json, d.heroes_json,
                   r.attack_hp, r.defend_hp
            FROM reports r
            JOIN lineup_obs a ON a.battle_id=r.battle_id AND a.side='attack'
            JOIN lineup_obs d ON d.battle_id=r.battle_id AND d.side='defend'
            WHERE r.attack_name<>r.defend_name
            AND r.attack_name<>'' AND r.defend_name<>''
        """)
        for result, left, right, ahp, dhp in rows:
            a, d = json.loads(left), json.loads(right)
            try:
                own, enemy = backtest.losses(a), backtest.losses(d)
            except ValueError:
                continue
            if any(hp and sum(h["troops"] for h in side) != hp
                   for hp, side in ((ahp, a), (dhp, d))):
                continue
            if not a[0]["remaining"] and not d[0]["remaining"]:
                continue
            outcome = int(not d[0]["remaining"]) - int(not a[0]["remaining"])
            if {0: -1, 1: 1, 2: 1, 6: 0}.get(result) != outcome:
                continue
            attack, defend = lineup(a, tables), lineup(d, tables)
            if not all(attack) or not all(defend):
                continue
            self.games[attack, defend].append((outcome, own, enemy))
            # 镜像对局无法从阵容区分双方，固定按攻方计一次。
            if attack != defend:
                self.games[defend, attack].append((-outcome, enemy, own))

    def compare(self, mine, heroes):
        """按大营、中军、前锋有序匹配。只统计当前对局，不限定两边玩家或攻守。"""
        target = lineup(heroes, self.tables)
        exact, missing = [], []
        for team in mine:
            key = tuple(s.get("heroId") for s in team["slots"])
            sample = self.games.get((key, target), ())
            if not sample:
                missing.append(team["name"])
                continue
            n = len(sample)
            win = sum(g[0] == 1 for g in sample)
            loss = sum(g[0] == -1 for g in sample)
            own = sum(g[1] for g in sample)
            enemy = sum(g[2] for g in sample)
            exact.append(dict(mine=team["name"], runs=n, winRate=win/n, win=win, loss=loss,
                              draw=n-win-loss, ownDead=own,
                              enemyDead=enemy, exchange=backtest.ratio(enemy, own)))
        return {"exact": rank(exact), "missing": missing}
