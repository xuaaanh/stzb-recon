/** 宝物阶段与词条池共用网易图鉴快照（PLAN §9）。仅在桥进程中注册引擎能结算的效果。 */
import gear from '../stzb_auto/static/gear.json' with { type: 'json' };

export const byFeatureId: Record<number, string[]> = gear.affixGroups;
const variants: Record<number, Record<number, number[]>> = gear.variants;

export function matchesGearCode(code: number, group: number, name: string) {
  const prefix = Math.floor(code / 100);
  return Math.floor(prefix / 100) === group && byFeatureId[group]?.[prefix % 100 - 1] === name
    && !!variants[prefix]?.[code % 100];
}

const items = new Map(gear.treasures.map(t => [t.id, t]));
// 原引擎按稀世宝物 id 单独分派第二效果，前置阶段不能直接套用同名机制。
const special = new Set([1030, 1105, 1042, 1063, 1060, 1126, 1132, 1135]);

export function registerGear(data: any) {
  for (const row of gear.treasures) {
    if (row.policyTag) continue;
    const {id, name, featureGroup: affixGroup} = row;
    const affixPool = byFeatureId[affixGroup];
    const existing = data.TREASURES_BY_ID[id];
    if (existing) {
      Object.assign(existing, {affixGroup, affixPool});
      continue;
    }
    const next = items.get(row.nextGearId);
    const finalId = next?.nextGearId || next?.id;
    if (!finalId) throw Error('缺少稀世宝物 ' + name);
    const names = row.skillName.split('；');
    if (names.length === 2 && special.has(finalId)) continue;
    const final = data.TREASURES_BY_ID[finalId];
    if (!final || !names.every((n,i) => final.effects[i]?.name === n && final.effects[i].slot === i+1))
      throw Error('宝物进阶链已变更，请复核 ' + name);
    const item = {id, name, type: row.type, affixGroup, affixPool,
                  effects: final.effects.slice(0,names.length), maxLevel: names.length*5};
    data.TREASURES_BY_ID[id] = item;
    data.TREASURES.push(item);
  }
}
