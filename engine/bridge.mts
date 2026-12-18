/**
 * 引擎桥：把 stzb-battle-sim 当「只读计算器」用（一个长驻 Node 进程）
 * ---------------------------------------------------------------------------
 * 协议：stdin/stdout 各一行 JSON。请求带 `id`，响应回同一个 `id`。
 *   { id, cmd: 'ping' }                          → 引擎/Node/武将/战法数量
 *   { id, cmd: 'catalog' }                       → 武将全表 + 可学战法 + 二级兵种（给 UI/校验用）
 *   { id, cmd: 'simulate', mine, enemy, runs }    → （M3）胜率
 *   { id, cmd: 'quit' }
 *
 * 引擎路径由 Python 侧通过 STZB_ENGINE_PATH 传入（默认 `../率土之滨/stzb-battle-sim`）。
 * 本文件**只 import 引擎、不改引擎**；战法等级的等级化在 ./skillLevels.ts 里做。
 */
import { createInterface } from 'node:readline';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { byFeatureId, matchesGearCode, registerGear } from './gear.ts';
import { registerStepDefense } from './timing.ts';
import { maxSkillLevel, applySkillLevels, baseSkillId, hasAnchors, hasChainRefs, LEVEL1_RATIO } from './skillLevels.ts';

const ENGINE = process.env.STZB_ENGINE_PATH ?? '';

type Req = { id: number | string; cmd: string; [key: string]: unknown };
type Res = { id: number | string; ok: boolean; data?: unknown; error?: string };

let loaded: Record<string, any> | null = null;

async function load(rel: string): Promise<any> {
  return import(pathToFileURL(path.join(ENGINE, rel)).href);
}

async function modules(): Promise<Record<string, any>> {
  if (loaded) return loaded;
  if (!ENGINE) throw new Error('缺少环境变量 STZB_ENGINE_PATH（由 Python 侧注入）');
  const heroes = await load('web/heroes.ts');
  const skills = await load('src/data/skills.ts');
  const secondary = await load('src/engine/secondaryTroop.ts');
  const battleSim = await load('web/battleSim.ts');
  registerGear(await load('src/data/treasures.ts'));
  registerStepDefense(skills.SKILL_REGISTRY, battleSim.DEFAULT_ENV.maxRounds);
  // 截图与官方 skill_extra.json 200881。先锁定两名敌将，降属性另取敌军全体。
  skills.SKILL_REGISTRY.mianhe_xinxi = {
    id: 'mianhe_xinxi', name: '面和心阋', type: 'command', phase: 'prep',
    settleOnFirstRound: true, retainAfterDeath: true, range: 5, triggerRate: 1,
    targetMode: 'group', groupCount: 2, targetSide: 'enemy',
    tags: ['siege', 'debuff_attack', 'debuff_defense', 'debuff_strategy'],
    output: [
      { kind: 'inflict_status', targetSide: 'self', status: { type: 'siege', duration: 3 } },
      { kind: 'inflict_status', status: { type: 'siege', duration: 3 } },
      ...['attack_buff', 'defense_buff', 'strategy_buff'].map(type => ({
        kind: 'inflict_status', targetSide: 'enemy', targetMode: 'all',
        status: { type, amount: -25, percent: true, duration: 3 },
      })),
    ],
  };
  loaded = { heroes, skills, secondary, battleSim };
  return loaded;
}

function heroRow(h: any, female = false, defaultStat: string | null = null) {
  return {
    id: h.id,
    name: h.name,
    faction: h.faction,
    troopType: h.troopType,
    cost: h.cost,
    attackRange: h.attackRange,
    mainSkillId: h.mainSkillId ?? null,
    mainSkillName: h.mainSkillName ?? '',
    /** 四维成长值：没有引擎预设时，加点默认取最高的一项 */
    growth: {
      attack: h.growthAttack,
      defense: h.growthDefense,
      strategy: h.growthStrategy,
      speed: h.growthSpeed,
    },
    /** 引擎里标过的默认加点方向（`DEFAULT_POINT_STAT`，只有少数将），没有则 null */
    defaultStat,
    /** 女性每 10 级 15 点自由属性，男性 10 点（见引擎 `freePointBudget`） */
    female,
  };
}

async function cmdPing(): Promise<unknown> {
  const { heroes, skills } = await modules();
  return {
    ok: true,
    node: process.version,
    engine: ENGINE,
    heroes: heroes.SLOTTED_HEROES.length,
    skills: Object.keys(skills.SKILL_REGISTRY).length,
  };
}

async function cmdCatalog(): Promise<unknown> {
  const { heroes, skills, secondary } = await modules();
  const treasures = await load('src/data/treasures.ts');
  const mainIds: Set<string> = heroes.MAIN_SKILL_IDS;
  const learnable = Object.values(skills.SKILL_REGISTRY as Record<string, any>)
    .filter((s) => s && !mainIds.has(s.id) && !String(s.id).includes('@'))
    .map((s) => ({ id: s.id, name: s.name, type: s.type, maxLevel: maxSkillLevel(s.id) }))
    .sort((a, b) => String(a.name).localeCompare(String(b.name), 'zh'));
  return {
    heroes: (heroes.SLOTTED_HEROES as any[]).map((h) =>
      heroRow(h, heroes.isFemale(h.id), heroes.DEFAULT_POINT_STAT?.[h.id] ?? null)),
    /** 主战法也一并给出，供「游戏战报里的战法槽 1」回查 */
    mainSkills: Object.values(skills.SKILL_REGISTRY as Record<string, any>)
      .filter((s) => s && mainIds.has(s.id) && !String(s.id).includes('@'))
      .map((s) => ({ id: s.id, name: s.name, type: s.type }))
      .sort((a, b) => String(a.name).localeCompare(String(b.name), 'zh')),
    skills: learnable,
    troops: Object.keys(secondary.SECONDARY_TROOPS ?? {}),
    troopTraits: Object.fromEntries(
      Object.entries(secondary.SECONDARY_TROOPS).map(([name, troop]: [string, any]) =>
        [name, secondary.FAMILY_TRAITS[troop.family] ?? []]),
    ),
    /** 引擎可结算的宝物：id / 名字 / 词条组 / 可锻造词条 */
    treasures: (treasures.TREASURES as any[]).map((t) => ({
      id: t.id,
      name: t.name,
      type: t.type,
      affixGroup: t.affixGroup,
      affixPool: t.affixPool ?? [],
      maxLevel: t.maxLevel ?? 10,
      effects: t.effects.map((effect: any) => effect.name),
    })),
    /** 词条分组：组号 → [词条名]（序号从 1 起） */
    affixGroups: byFeatureId,
    /** 词条区间：名字 → { min, max, unit } */
    affixes: Object.fromEntries(
      Object.entries(treasures.AFFIXES as Record<string, any>).map(([name, def]) => [
        name,
        { min: def.min, max: def.max, unit: def.unit },
      ]),
    ),
    /** 战法等级：等级 <10 时会真的变的战法 id（判据见 skillLevels.ts） */
    levelAnchored: Object.values(skills.SKILL_REGISTRY as Record<string, any>)
      .filter((s) => s && !String(s.id).includes('@') && (LEVEL1_RATIO < 1 || s.id === 'mianhe_xinxi')
        && (hasAnchors(s, baseSkillId(String(s.id))) || hasChainRefs(s)))
      .map((s) => s.id)
      .sort(),
    /** 1 级 = 满级 × 这个比例（只有一个数字，改它即改全局口径） */
    level1Ratio: LEVEL1_RATIO,
  };
}

async function cmdSimulate(req: Req): Promise<unknown> {
  const { heroes, skills, secondary, battleSim } = await modules();
  const treasures = await load('src/data/treasures.ts');
  const secondaryDefs = (secondary.SECONDARY_TROOPS ?? {}) as Record<string, unknown>;
  const registry = skills.SKILL_REGISTRY as Record<string, any>;
  const mineSlots = (req.mine as any)?.slots ?? [];
  const enemySlots = (req.enemy as any)?.slots ?? [];

  // 引擎的 buildGeneral / attachSkills 对未知 id 是静默丢的（PLAN §4.6），所以先整批查一遍。
  const positions = ['大营', '中军', '前锋'] as const;
  const checkTeam = (slots: unknown, label: string): string[] => {
    const problems: string[] = [];
    if (!Array.isArray(slots) || slots.length !== 3) {
      problems.push(`${label}：要 3 个将（大营/中军/前锋），收到 ${Array.isArray(slots) ? slots.length : 0} 个`);
      return problems;
    }
    slots.forEach((slot: any, index: number) => {
      const where = `${label}${positions[index]}`;
      if (!slot || typeof slot !== 'object') {
        problems.push(`${where}：不是对象`);
        return;
      }
      if (!slot.heroId) problems.push(`缺武将：${where} 没填 heroId`);
      else if (!heroes.HERO_RECORDS[slot.heroId]) problems.push(`缺武将：${slot.heroId} ← ${where}`);
      const skillList = Array.isArray(slot.skills) ? slot.skills : [];
      skillList.forEach((skill: any, i: number) => {
        if (!skill || !skill.id) problems.push(`缺战法：${where} 第${i + 1}槽没填 id`);
        else if (!registry[skill.id]) problems.push(`缺战法：${skill.id} ← ${where} 第${i + 1}槽`);
      });
      if (slot.treasure) {
        const def = treasures.TREASURES_BY_ID[slot.treasure.treasureId];
        if (!def) problems.push(`缺宝物：${slot.treasure.treasureId} ← ${where}`);
        else if (slot.treasure.affix && !(def.affixPool ?? []).includes(slot.treasure.affix.name)) {
          problems.push(`宝物词条：${slot.treasure.affix.name} 不属于 ${def.name} ← ${where}`);
        } else if (slot.treasure.affix && !Object.hasOwn(treasures.AFFIXES, slot.treasure.affix.name)) {
          problems.push(`宝物词条：引擎尚未支持 ${slot.treasure.affix.name} ← ${where}`);
        } else if (slot.treasure.code && (!slot.treasure.affix ||
                   !matchesGearCode(slot.treasure.code, def.affixGroup, slot.treasure.affix.name) ||
                   !Number.isFinite(slot.treasure.affix.value))) {
          problems.push(`宝物词条编码或实效无效 ← ${where}`);
        }
      }
      if (slot.secondaryTroop && !secondaryDefs[slot.secondaryTroop]) {
        problems.push(`兵种定不下来：${slot.secondaryTroop} ← ${where}`);
      }
      if (slot.troops !== undefined && !(Number(slot.troops) > 0)) {
        problems.push(`兵力：${where} 要正整数（收到 ${slot.troops}）`);
      }
    });
    return problems;
  };
  const problems = [...checkTeam(mineSlots, '我方'), ...checkTeam(enemySlots, '敌方')];
  if (problems.length) {
    throw new Error(`模拟参数有问题（${problems.length} 项）：\n${problems.map((p) => `  ${p}`).join('\n')}`);
  }

  const build = (slots: any[], morale: number) =>
    // slots 顺序固定：大营 / 中军 / 前锋
    slots.map((slot, index) => {
      // 数值统一转成 number：JSON 里写成字符串也照常算（Python 侧已校验过类型）
      const redness = Number.isFinite(Number(slot.redness)) ? Number(slot.redness) : 0;
      const level = Number.isFinite(Number(slot.level)) ? Number(slot.level) : 40;
      // 加点：没填就用引擎的默认口径（全加主属性），展示层标「假设」（PLAN §4.5）
      const add = slot.add ?? heroes.defaultFreePoints(slot.heroId, redness, level);
      const general = heroes.buildGeneral(
        slot.heroId,
        (slot.skills ?? []).map((s: any) => s.id),
        add,
        positions[index] ?? '中军',
        redness,
        level,
        Number(slot.morale ?? morale ?? 120),
        slot.secondaryTroop ?? undefined,
        slot.traits ?? undefined,
        slot.treasure ?? null,
      );
      general.skillLevels = Object.fromEntries(
        (slot.skills ?? []).map((s: any) => [s.id, Number(s.level ?? 10)]),
      );
      // 主战法由引擎自动挂，但它的等级同样要进插值（PLAN §4.9：主战法也不例外）
      if (general.mainSkillId && slot.mainSkillLevel != null) {
        general.skillLevels[general.mainSkillId] = Number(slot.mainSkillLevel);
      }
      if (slot.troops) general.maxTroops = Number(slot.troops);
      return general;
    });
  const mine = build(mineSlots, (req.mine as any).morale);
  const enemy = build(enemySlots, (req.enemy as any).morale);
  // 「不完全相同」含两种阵营。引擎 teamFactionDistinct 要求三种，故直接按部署名单判断。
  for (const team of [mine, enemy]) {
    if (new Set(team.map(g => g.faction)).size === 1) {
      for (const g of team) g.commandSkillIds = g.commandSkillIds.filter((id: string) => id !== 'mianhe_xinxi');
    }
  }
  const variants = applySkillLevels([...mine, ...enemy], registry);
  const runs = Number(req.runs ?? 300);
  if (!Number.isInteger(runs) || runs < 1 || runs > 2000) {
    throw new Error(`场次要在 1~2000 之间（收到 ${req.runs}）`);
  }
  const seed = Number(req.seed ?? 20261127);
  if (!Number.isFinite(seed)) throw new Error(`种子不是数字（收到 ${req.seed}）`);
  // runBatch 会按剩余兵力二次裁定平局。固定与轮换攻守都直接统计引擎原始战果。
  const combat = await load('src/engine/combat.ts');
  const {myTeam, enemyTeam} = combat.ensureUniqueUnitIds(mine, enemy);
  const sum = (v: number[]) => v.reduce((a,b) => a+b,0);
  const mineStart = sum(myTeam.map((g:any) => g.maxTroops));
  const enemyStart = sum(enemyTeam.map((g:any) => g.maxTroops));
  const samples: number[][] = [];
  const fixed = req.cmd === 'backtest';
  const start = performance.now();
  let win = 0, loss = 0, rounds = 0, advantage = 0;
  for (let i = 0; i < runs; i++) {
    const swap = !fixed && i % 2 === 1;
    const r = combat.runBattle({
      myTeam: swap ? enemyTeam : myTeam, enemyTeam: swap ? myTeam : enemyTeam,
      maxRounds: battleSim.DEFAULT_ENV.maxRounds, seed: seed + i,
    });
    const outcome = (r.result === 'win' ? 1 : r.result === 'loss' ? -1 : 0) * (swap ? -1 : 1);
    const diff = 100 * (sum(swap ? r.finalEnemyTroops : r.finalMyTroops) / mineStart
                       - sum(swap ? r.finalMyTroops : r.finalEnemyTroops) / enemyStart);
    if (fixed) {
      samples.push([outcome, sum(r.finalMyDead), sum(r.finalEnemyDead), r.rounds, diff]);
      continue;
    }
    if (outcome === 1) win++;
    if (outcome === -1) loss++;
    rounds += r.rounds;
    advantage += diff;
  }
  if (fixed) return {samples};
  const winRate = win / runs;
  return {
    runs, winRate, win, loss, draw: runs - win - loss,
    halfWidth: 1.96 * Math.sqrt(winRate * (1 - winRate) / runs),
    troopAdvantage: advantage / runs,
    avgRounds: rounds / runs,
    ms: performance.now() - start,
    variants,
  };
}

const handlers: Record<string, (req: Req) => Promise<unknown>> = {
  ping: cmdPing,
  catalog: cmdCatalog,
  simulate: cmdSimulate,
  backtest: cmdSimulate,
};

async function handle(line: string): Promise<Res | null> {
  let req: Req;
  try {
    req = JSON.parse(line);
  } catch {
    return { id: 0, ok: false, error: '不是 JSON' };
  }
  if (req.cmd === 'quit') {
    process.stdout.write(`${JSON.stringify({ id: req.id, ok: true, data: { bye: true } })}\n`);
    setTimeout(() => process.exit(0), 30);
    return null;
  }
  const handler = handlers[req.cmd];
  if (!handler) return { id: req.id, ok: false, error: `未知命令：${req.cmd}` };
  try {
    return { id: req.id, ok: true, data: await handler(req) };
  } catch (error) {
    return { id: req.id, ok: false, error: error instanceof Error ? error.message : String(error) };
  }
}

const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
let queue: Promise<void> = Promise.resolve();
rl.on('line', (line) => {
  const text = line.trim();
  if (!text) return;
  queue = queue.then(async () => {
    const res = await handle(text);
    if (res) process.stdout.write(`${JSON.stringify(res)}\n`);
  });
});
rl.on('close', () => process.exit(0));
