/**
 * 战法等级：本桥逻辑的单元测试（跑在 tsx 里，由 `tests/test_skilllevels.py` 调用两次）。
 *
 * 不碰引擎源码：只 import 引擎的 SKILL_REGISTRY 当数据，和我们的 engine/skillLevels.ts。
 * 断言失败直接抛错 → 进程退出码非 0。
 *
 * 两种模式（由 `STZB_LEVEL1_RATIO` 决定，脚本自己判断）：
 *   · 默认 `ratio = 1`  → 等价满级：**不造变体**，L1/L7/L10 与引擎逐位一致（当前口径）
 *   · `ratio = 0.5`     → 启用官方实测口径：L1 减半、L7 插值、战法链跟着降级
 */
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { registerStepDefense } from '../../engine/timing.ts';
import {
  CLASSICS, LEVEL1_RATIO,
  applySkillLevels,
  baseSkillId,
  levelAnchorsOf,
  scalableFields,
  valueAt,
} from '../../engine/skillLevels.ts';

const ENGINE = process.env.STZB_ENGINE_PATH ?? '';
if (!ENGINE) throw new Error('缺少 STZB_ENGINE_PATH');

const { SKILL_REGISTRY } = (await import(
  pathToFileURL(path.join(ENGINE, 'src/data/skills.ts')).href
)) as { SKILL_REGISTRY: Record<string, any> };

const registry = SKILL_REGISTRY;
registerStepDefense(registry, 8);
const SCALED = LEVEL1_RATIO < 1;
const problems: string[] = [];
function check(ok: boolean, message: string): void {
  if (!ok) problems.push(message);
}
function near(a: number, b: number, eps = 1e-9): boolean {
  return Math.abs(a - b) < eps;
}

// 只让敌方快将打慢速前锋。必须在每回合第一击前叠层，不能等自己行动再叠。
const { buildGeneral } = await import(pathToFileURL(path.join(ENGINE, 'web/heroes.ts')).href);
const { runBattle } = await import(pathToFileURL(path.join(ENGINE, 'src/engine/combat.ts')).href);
const solo = (id: string, speed: number, passiveSkillIds: string[]) => ({
  ...buildGeneral(id, [], {}, '前锋', 0, 45, 120),
  passiveSkillIds, commandSkillIds: [], activeSkillIds: [], pursuitSkillIds: [],
  speed, attack: 30, maxTroops: 10000,
});
const defender = solo('h769', 10, ['bubu_weiyin']);
defender.skillLevels = {bubu_weiyin: 1};
applySkillLevels([defender], registry);
const battle = runBattle({myTeam:[defender], enemyTeam:[solo('h27', 250, [])],
  seed: 371, maxRounds: 3, facilities: false});
const rates = battle.events.filter((e:any) => e.type==='attack_hit' && e.targetId===defender.id)
  .map((e:any) => e.modifiers.reduce.find((m:any) => baseSkillId(m.skillId)==='bubu_weiyin')?.rate);
check(rates.length===3 && rates.every((v:number,i:number)=>near(v, (2+i)*0.11*LEVEL1_RATIO)),
  '步步为营每回合先于快将生效，实际减伤 '+JSON.stringify(rates));

// ---- 1. 比例常量 ------------------------------------------------------------
check(LEVEL1_RATIO > 0 && LEVEL1_RATIO <= 1, `LEVEL1_RATIO 应在 (0,1]，实际 ${LEVEL1_RATIO}`);

// ---- 2. 抓字段：只抓数值，不抓发动率/持续/距离/几率/成长率 ----------------------
const FORBIDDEN = ['triggerRate', 'growthRate', 'duration', 'range', 'chance', 'groupCount', 'count'];
const defs = Object.entries(registry).filter(([id]) => !id.includes('@'));
const entries = defs.map(([id, def]) => ({ id, fields: scalableFields(def) }));
const anchored = entries.filter((entry) => entry.fields.length > 0);
check(
  anchored.length > 300,
  `可缩放的战法应远多于 300 个，实际 ${anchored.length}/${entries.length}`,
);
for (const entry of entries) {
  for (const field of entry.fields) {
    const leaf = field.path.split('.').filter((part) => !/^\d+$/.test(part)).pop() ?? '';
    check(!FORBIDDEN.includes(leaf), `${entry.id} 的 ${field.path} 不该参与缩放（${leaf}）`);
  }
}

// ---- 3. 插值机制本身：与比例无关，永远要成立 ----------------------------------
const curve = { v1: 76.5, v10: 153 };
check(near(valueAt(curve, 1), 76.5), '两端插值：1 级应取 v1');
check(near(valueAt(curve, 10), 153), '两端插值：10 级应取 v10');
check(near(valueAt(curve, 7), 127.5), '两端插值：7 级应为 (76.5+153)/2');
check(near(valueAt({ v1: 153, v10: 153 }, 3), 153), '两端相同时任意等级恒等于该值');

// ---- 4. 驱虎吞狼：默认满级 / 或 1 级减半 --------------------------------------
const quhu = 'quhu_tunlang';
const quhuAnchors = levelAnchorsOf(registry[quhu], quhu);
check(Boolean(quhuAnchors['output.0.rate']), '驱虎吞狼应登记 output.0.rate');
check(near(quhuAnchors['output.0.rate']?.v10 ?? 0, 153), '驱虎吞狼满级伤害率应为 153');
check(
  near(quhuAnchors['output.0.rate']?.v1 ?? 0, 153 * LEVEL1_RATIO),
  `驱虎吞狼 1 级应为 ${153 * LEVEL1_RATIO}，实际 ${quhuAnchors['output.0.rate']?.v1}`,
);
check(!quhuAnchors['output.1.status.duration'], '驱虎吞狼的持续时间不该被登记（不随等级）');

function unit(skillId: string, level: number) {
  return {
    id: 't',
    activeSkillIds: [skillId],
    passiveSkillIds: [] as string[],
    commandSkillIds: [] as string[],
    pursuitSkillIds: [] as string[],
    skillLevels: { [skillId]: level },
  } as any;
}

const before = JSON.stringify(registry[quhu]);
const at1 = unit(quhu, 1);
const made1 = applySkillLevels([at1], registry);
const at7 = unit(quhu, 7);
applySkillLevels([at7], registry);
const at10 = unit(quhu, 10);
const made10 = applySkillLevels([at10], registry);

check(made10.length === 0, `满级不该造变体，实际 ${made10.length} 个`);
check(at10.activeSkillIds[0] === quhu, `满级不该换 id，实际 ${at10.activeSkillIds[0]}`);
check(JSON.stringify(registry[quhu]) === before, '原条目不能被改写（只能新增键）');

let mode = 'parity';
if (SCALED) {
  mode = 'scaled';
  check(at1.activeSkillIds[0] === `${quhu}@1`, `1 级应换成变体，实际 ${at1.activeSkillIds[0]}`);
  check(at7.activeSkillIds[0] === `${quhu}@7`, `7 级应换成变体，实际 ${at7.activeSkillIds[0]}`);
  check(made1.includes(`${quhu}@1`), '1 级变体应被登记');
  const v1 = registry[`${quhu}@1`];
  const v7 = registry[`${quhu}@7`];
  check(near(v1.output[0].rate, 76.5), `1 级 rate 应为 76.5，实际 ${v1.output[0].rate}`);
  check(near(v7.output[0].rate, 127.5), `7 级 rate 应为 127.5，实际 ${v7.output[0].rate}`);
  check(near(v1.triggerRate, 0.3), `发动率不该变，实际 ${v1.triggerRate}`);
  check(near(v1.range, 5), `距离不该变，实际 ${v1.range}`);
  check(v1.output[1].status.duration === 2, '持续时间不该变');
  check(v1.id === `${quhu}@1`, '变体自己的 id 应带 @1');
  check(baseSkillId(v1.id) === quhu, 'baseSkillId 应还原原 id');
} else {
  // 默认满级：不造变体、不改 id、不登记任何 @ 键
  check(at1.activeSkillIds[0] === quhu, `默认模式不该换 id，实际 ${at1.activeSkillIds[0]}`);
  check(at7.activeSkillIds[0] === quhu, `默认模式不该换 id，实际 ${at7.activeSkillIds[0]}`);
  check(made1.length === 0, `默认模式不该造变体，实际 ${made1.length} 个`);
  check(!Object.keys(registry).some((id) => id.startsWith(`${quhu}@`)), '默认模式不该出现 @ 键');
}

// ---- 5. L1..L10 的曲线（用驱虎吞狼的锚点）------------------------------------
const values = Array.from({ length: 10 }, (_, i) =>
  valueAt({ v1: 153 * LEVEL1_RATIO, v10: 153 }, i + 1),
);
check(near(values[0], 153 * LEVEL1_RATIO), `1 级 ${values[0]}`);
check(near(values[9], 153), `10 级 ${values[9]}`);
for (let i = 1; i < values.length; i += 1) {
  check(values[i] >= values[i - 1], `第 ${i + 1} 级不该低于第 ${i} 级`);
}

// ---- 6. 属性增减量（amount）同一比例 ------------------------------------------
const sample = anchored.find((entry) =>
  entry.fields.some((field) => field.path.includes('status.amount')),
);
if (sample) {
  const field = sample.fields.find((item) => item.path.includes('status.amount'))!;
  const anchors = levelAnchorsOf(registry[sample.id], sample.id);
  check(
    near(anchors[field.path].v1, field.v10 * LEVEL1_RATIO),
    `${sample.id} 的 ${field.path} 1 级应为满级 × ${LEVEL1_RATIO}`,
  );
}

// ---- 7. 战法链：子战法跟父战法同级（官方「每个战法的效果与原战法在同等级下效果相同」）----
const huanBase = JSON.stringify(registry.heneishize);
const huan = unit('heneishize', 3);
applySkillLevels([huan], registry);
if (SCALED) {
  const huanVariant = registry['heneishize@3'];
  check(Boolean(huanVariant), '河内世泽 3 级应造出变体');
  const firstGroup = huanVariant?.chainSkillPickGroups?.[0]?.skillIds ?? [];
  check(firstGroup[0] === 'luolei@3', `河内世泽第 1 组首个应为 luolei@3，实际 ${firstGroup[0]}`);
  check(firstGroup.includes('kuidi@3'), '河内世泽第 1 组其余子战法也应带 @3');
  const luolei3 = registry['luolei@3'];
  check(Boolean(luolei3), '落雷 3 级变体应存在');
  const expected = 148 * LEVEL1_RATIO + ((148 - 148 * LEVEL1_RATIO) * 2) / 9;
  check(
    near(luolei3?.output?.[0]?.rate ?? 0, expected),
    `落雷 3 级伤害率应为 ${expected}，实际 ${luolei3?.output?.[0]?.rate}`,
  );
  const lian = unit('lianhuanji', 5);
  applySkillLevels([lian], registry);
  const steps = (registry['lianhuanji@5']?.chainSkills ?? []).map((step: any) => step.skillId);
  check(steps.some((id: string) => id.endsWith('@5')), `连环计链上的战法应带 @5，实际 ${steps}`);
  check(
    (registry.heneishize.chainSkillPickGroups[0].skillIds as string[]).every((id) => !id.includes('@')),
    '河内世泽原条目的链 id 不能被改写',
  );
} else {
  check(huan.activeSkillIds[0] === 'heneishize', '默认模式河内世泽不该换 id');
  check(!registry['heneishize@3'], '默认模式不该造河内世泽变体');
  check(huanBase === JSON.stringify(registry.heneishize), '默认模式原条目也不该动');
}

for (const level of [11, 12, 13, 14, 15]) {
  const generals = [...CLASSICS].map(id => unit(id, level));
  applySkillLevels(generals, registry);
  for (const id of CLASSICS) {
    const variant = registry[id + '@' + level];
    check(!!variant, id + ' 未生成典藏变体');
    if (!['heneishize', 'dangyangqiao'].includes(id)) {
      check(variant.triggerRate === registry[id].triggerRate, id + ' 固定发动率被更改');
    }
  }
  const parent = registry['heneishize@' + level];
  check(near(parent.triggerRate, [0.361, 0.372, 0.383, 0.394, 0.405][level - 11]), '河内世泽发动率');
  const children = parent.chainSkillPickGroups.flatMap((g: any) => g.skillIds);
  check(children.length === 8 && children.every((id: string) => id.endsWith('@' + level)), '子战法等级');
  check(near(registry['luolei@' + level].output[0].rate, 148 * (level + 8) / 18), '落雷伤害率');
}
check(near(registry['dangyangqiao@15'].triggerRate, 0.483), '当阳桥发动率');
check(registry['renzhonglvbu@15'].output[2].status.amount === -2, '人中吕布射程');
check(registry['zhengshi_zhibian@15'].enemyDamageThreshold.count === 15, '正始之变门槛');
const normal = unit('luolei', 15), over = unit('heneishize', 16);
applySkillLevels([normal, over], registry);
check(normal.activeSkillIds[0] === 'luolei' && over.activeSkillIds[0] === 'heneishize@15', '等级上限');
check(huanBase === JSON.stringify(registry.heneishize), '典藏升级污染十级原表');

if (problems.length > 0) {
  console.error(`✗ ${problems.length} 项不通过（mode=${mode}, ratio=${LEVEL1_RATIO}）：`);
  for (const problem of problems) console.error(`  · ${problem}`);
  process.exit(1);
}

console.log(
  JSON.stringify({
    ok: true,
    mode,
    level1Ratio: LEVEL1_RATIO,
    skills: entries.length,
    anchored: anchored.length,
    fields: entries.reduce((sum, entry) => sum + entry.fields.length, 0),
    sample: {
      id: quhu,
      v1: quhuAnchors['output.0.rate']?.v1,
      v7: valueAt(quhuAnchors['output.0.rate'], 7),
      v10: registry[quhu].output[0].rate,
      idAtLevel1: at1.activeSkillIds[0],
    },
    chain: SCALED
      ? {
          parent: 'heneishize@3',
          children: registry['heneishize@3'].chainSkillPickGroups[0].skillIds,
          luoleiRate: registry['luolei@3'].output[0].rate,
        }
      : null,
  }),
);
