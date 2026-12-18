/**
 * 战法等级 → 数值（两端插值）+ 桥内「变体战法」注册
 * ---------------------------------------------------------------------------
 * 引擎（stzb-battle-sim）的 SKILL_REGISTRY 只存**满级**数值，且原仓库只读、不让我们改。
 * 所以等级化全部在这里完成 —— 引擎只当「只读的数值库 + runBattle 计算函数」用：
 *
 *   1. **只加一个比例常量** `LEVEL1_RATIO`：1 级数值 = 满级 × 它。
 *      **默认 1（等价满级，与直接调引擎逐位一致）**；设成 0.5 即启用「1 级是满级一半」的实测口径：
 *        STZB_LEVEL1_RATIO=0.5 python -m stzb_auto …      （环境变量）
 *      0.5 不是猜的：引擎自带的官方数据 `scripts/skill_extra.json`（647 个战法同时有
 *      `desc` 与 `desc(level1)`）逐数字比对 —— 改变的数字 100% 正好是 0.5 倍（1008 个），
 *      不变的是距离/回合/次数/目标数（1029 个）；另有 78 个「XX%的几率」是各自的特殊曲线，
 *      不参与缩放（几率类本来就不该动，见第 3 条）。
 *   2. 中间等级两端线性插值：
 *        v(L) = v1 + (v10 − v1) × (L − 1) / 9   ，其中 v1 = v10 × LEVEL1_RATIO
 *      两端是官方数据，中间是插值（PLAN §8 风险 2），输出里要标明。
 *   3. 只有「数值」参与缩放（`output[].rate`、`status.rate`、`status.amount`）；
 *      `triggerRate`（发动率）、`duration`、`range`、`groupCount`、`chance`（几率）、
 *      `growthRate`（受属性影响的成长率）**一律不动**。
 *   4. 等级 < 10 且该战法有可缩放字段时，往 SKILL_REGISTRY **新增**一个键 `id@L`（只增不改），
 *      并把该单位四个战法槽里的 id 换成变体 id。引擎每场都
 *      `new Map(Object.entries(SKILL_REGISTRY))`，所以运行时新增的变体当即可见。
 *   5. 满级不造变体 ⇒ 与直接调引擎逐位一致。
 *
 * 事件里的战法 id 会带 `@L`，展示层用 baseSkillId() 还原名字。
 *
 * 战法链（`chainSkillPickGroups` / `chainSkills`）：子战法跟着父战法**同级**走。
 * 依据是引擎注释里写明的官方口径 ——「每个战法的效果与原战法在同等级下效果相同」
 * （`action.ts` `runChainSkillPickGroups`）。做法：造变体时把链里的 id 一起换成 `子战法@L`，
 * 并递归保证子变体存在；子战法自己没有可缩放字段时保留原 id（没什么可缩的）。
 * 现有数据只有河内世泽（2 组 × 4）与连环计（3 步），子战法都不再带链；仍加了环检测兜底。
 */

export interface LevelCurve {
  /** 1 级数值 */
  v1: number;
  /** 10 级（满级）数值 */
  v10: number;
}

export const LEVEL_MIN = 1;
export const LEVEL_MAX = 10; // 原始战法表的基准等级
// 官网 skillCategory=DIANCANG。普通子战法只在典藏战法链内继承高等级。
export const CLASSICS = new Set([
  'heneishize', 'taoyuanjieyi', 'xiaoxiong', 'fengyiting',
  'sishuiguan', 'renzhonglvbu', 'dingzujiangdong', 'danqijiuzhu',
  'dangyangqiao', 'weizhen_xiaoyao', 'zhengshi_zhibian', 'huoshaolianying',
  'dingjunshan', 'qiqin_qizong',
]);
export const maxSkillLevel = (id: string) => CLASSICS.has(id) ? 15 : LEVEL_MAX;

// 觉醒后每级增加十级效果的 1/18，不受低等级兼容模式影响。
function awaken(def: any, level: number): void {
  const factor = (level + 8) / 18;
  for (const { path, v10 } of scalableFields(def)) {
    // 人中吕布固定射程和减伤，定军山固定标记及满概率，七擒七纵固定大幅减伤。
    if (def.id === 'renzhonglvbu' && path.includes('.status.')) continue;
    if (def.id === 'dingjunshan' || (def.id === 'qiqin_qizong' && path.endsWith('.rate'))) continue;
    patchPath(def, path, v10 * factor);
  }
  function scaleCoefficients(node: any): void {
    if (!node || typeof node !== 'object') return;
    if (typeof node.growthRate === 'number') node.growthRate *= factor;
    if (typeof node.snipeChance === 'number') node.snipeChance = Math.min(1, node.snipeChance * factor);
    for (const value of Object.values(node)) scaleCoefficients(value);
  }
  scaleCoefficients(def);
  if (def.id === 'xiaoxiong') def.roundStartRepeat.output[0].chance = Math.min(1, 0.9 * factor);
  if (def.id === 'qiqin_qizong') def.instanceGuard.rate *= factor;
  // 1 级均为 25%，10 级分别为 35% 和 40%。按千分位向下截断。
  if (def.id === 'heneishize' || def.id === 'dangyangqiao') {
    const delta = def.id === 'heneishize' ? 100 : 150;
    def.triggerRate = (250 + Math.floor(delta * (level - 1) / 9)) / 1000;
  }
}
export const VARIANT_SEP = '@';

/**
 * 1 级数值 = 满级 × 这个比例。
 *
 * 默认 **1**：等价满级 ⇒ 不产生任何变体 ⇒ 与直接调引擎逐位一致（当前口径）。
 * 设成 **0.5**：启用官方实测口径（desc / desc(level1) 核对过），中间等级按两端插值。
 * 由 `STZB_LEVEL1_RATIO` 覆盖（0 < x ≤ 1）。
 */
export const LEVEL1_RATIO = ratioFromEnv();

function ratioFromEnv(): number {
  const raw =
    typeof process !== 'undefined' && process.env ? process.env.STZB_LEVEL1_RATIO : undefined;
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 && value <= 1 ? value : 1;
}

/**
 * 手工覆盖（一般用不上）：`{ 战法 id: { 字段路径: 1级数值 } }`。
 * 只在个别战法与「减半」不符时写；满级值仍从定义里读。
 */
export const SKILL_LEVEL1_OVERRIDES: Record<string, Record<string, number>> = {
  mianhe_xinxi: {
    'output.2.status.amount': -12.5,
    'output.3.status.amount': -12.5,
    'output.4.status.amount': -12.5,
  },
};

/** 参与等级缩放的字段名（伤害率/恢复率/减伤率/属性增减量…） */
const VALUE_KEYS = new Set(['rate', 'amount']);

/** `huoji@7` → `huoji`；不是变体原样返回。 */
export function baseSkillId(id: string): string {
  const at = id.lastIndexOf(VARIANT_SEP);
  return at > 0 ? id.slice(0, at) : id;
}

export function isVariant(id: string): boolean {
  return id.includes(VARIANT_SEP);
}

export function clampLevel(level?: number, id = ''): number {
  if (typeof level !== 'number' || !Number.isFinite(level)) return LEVEL_MAX;
  return Math.min(maxSkillLevel(id), Math.max(LEVEL_MIN, Math.round(level)));
}

/** 线性插值；两端相同 ⇒ 恒等于该值。 */
export function valueAt(curve: LevelCurve, level: number): number {
  const l = clampLevel(level);
  if (curve.v1 === curve.v10) return curve.v10;
  return curve.v1 + ((curve.v10 - curve.v1) * (l - LEVEL_MIN)) / (LEVEL_MAX - LEVEL_MIN);
}

function join(path: string, key: string): string {
  return path ? `${path}.${key}` : key;
}

function isStatusNode(node: any): boolean {
  return (
    Boolean(node) &&
    typeof node === 'object' &&
    typeof node.type === 'string' &&
    ('duration' in node || 'rate' in node || 'amount' in node)
  );
}

/** 只有 `output`（战法效果）与 `status`（状态）里的 rate/amount 算「数值」 */
type Ctx = 'root' | 'output' | 'status';

function scalableAt(ctx: Ctx, key: string): boolean {
  if (!VALUE_KEYS.has(key)) return false;
  if (ctx === 'status') return true; // status.rate / status.amount 都随等级
  return ctx === 'output' && key === 'rate'; // output.rate 是伤害率/恢复率；chance/growthRate 不算
}

export interface ScaledField {
  /** 形如 `output.0.rate`、`output.1.status.amount`，可直接交给 patchPath */
  path: string;
  /** 满级数值 */
  v10: number;
}

/** 找出一个战法定义里所有「随等级变化」的数值字段。 */
export function scalableFields(def: any): ScaledField[] {
  const found: ScaledField[] = [];
  const visit = (node: any, path: string, ctx: Ctx): void => {
    if (Array.isArray(node)) {
      node.forEach((item, index) => visit(item, join(path, String(index)), ctx));
      return;
    }
    if (!node || typeof node !== 'object') return;
    const local: Ctx =
      typeof node.kind === 'string' ? 'output' : isStatusNode(node) ? 'status' : ctx;
    for (const key of Object.keys(node)) {
      const value = (node as any)[key];
      const next: Ctx = key === 'status' ? 'status' : local;
      if (scalableAt(next, key)) {
        if (typeof value === 'number') {
          found.push({ path: join(path, key), v10: value });
          continue;
        }
        if (Array.isArray(value) && value.every((item) => typeof item === 'number')) {
          // 同一字段给多个数值（如 rate[]）时逐个登记
          value.forEach((item, index) =>
            found.push({ path: `${join(path, key)}.${index}`, v10: item as number }),
          );
          continue;
        }
      }
      visit(value, join(path, key), next);
    }
  };
  visit(def, '', 'root');
  return found;
}

/** 一个战法的锚点表（`{ 路径: { v1, v10 } }`）；手工覆盖优先。 */
export function levelAnchorsOf(def: any, id?: string): Record<string, LevelCurve> {
  const anchors: Record<string, LevelCurve> = {};
  for (const field of scalableFields(def)) {
    if (!Number.isFinite(field.v10)) continue;
    anchors[field.path] = { v1: field.v10 * LEVEL1_RATIO, v10: field.v10 };
  }
  const overrides = id ? SKILL_LEVEL1_OVERRIDES[id] : undefined;
  if (overrides) {
    for (const [path, v1] of Object.entries(overrides)) {
      const v10 = anchors[path]?.v10;
      if (typeof v10 === 'number') anchors[path] = { v1, v10 };
    }
  }
  return anchors;
}

/** 这个战法等级 <10 时数值会不会真的变（有可缩放字段，且两端不同）。 */
export function hasAnchors(def: any, id?: string): boolean {
  return Object.values(levelAnchorsOf(def, id)).some((curve) => curve.v1 !== curve.v10);
}

/** 这个战法会不会委派别的战法（河内世泽 / 连环计）；链上的子战法也要跟着降级。 */
export function hasChainRefs(def: any): boolean {
  const groups = Array.isArray(def?.chainSkillPickGroups) ? def.chainSkillPickGroups : [];
  const steps = Array.isArray(def?.chainSkills) ? def.chainSkills : [];
  return groups.some((group: any) => Array.isArray(group?.skillIds) && group.skillIds.length > 0)
    || steps.some((step: any) => typeof step?.skillId === 'string');
}

function cloneDeep<T>(value: T): T {
  if (Array.isArray(value)) return value.map((item) => cloneDeep(item)) as unknown as T;
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(value as Record<string, unknown>)) {
      out[key] = cloneDeep((value as Record<string, unknown>)[key]);
    }
    return out as T;
  }
  return value;
}

/** 按 `a.b.0.c` 写值；路径不存在/不是数值时跳过（锚点写错不至于炸战斗）。 */
function patchPath(target: unknown, path: string, value: number): boolean {
  const keys = path.split('.');
  let cursor: any = target;
  for (let i = 0; i < keys.length - 1; i += 1) {
    if (cursor == null || typeof cursor !== 'object') return false;
    cursor = cursor[keys[i]];
  }
  const last = keys[keys.length - 1];
  if (cursor == null || typeof cursor !== 'object' || typeof cursor[last] !== 'number') return false;
  cursor[last] = value;
  return true;
}

const ANCHOR_CACHE = new Map<string, Record<string, LevelCurve>>();

/**
 * 把变体里的战法链改写成同等级的子变体（就地改写），返回是否真的动了。
 * `chainSkillPickGroups[].skillIds[]`（随机战法组）与 `chainSkills[].skillId`（依次发动）两种形态。
 */
function rewriteChains(
  target: any,
  level: number,
  registry: Record<string, any>,
  registered: string[],
  visiting: Set<string>,
): boolean {
  let touched = false;
  const groups = Array.isArray(target?.chainSkillPickGroups) ? target.chainSkillPickGroups : [];
  for (const group of groups) {
    if (!Array.isArray(group?.skillIds)) continue;
    group.skillIds = group.skillIds.map((subId: string) => {
      const sub = createVariant(subId, level, registry, registered, visiting);
      if (sub) touched = true;
      return sub ?? subId;
    });
  }
  const steps = Array.isArray(target?.chainSkills) ? target.chainSkills : [];
  for (const step of steps) {
    if (typeof step?.skillId !== 'string') continue;
    const sub = createVariant(step.skillId, level, registry, registered, visiting);
    if (sub) {
      step.skillId = sub;
      touched = true;
    }
  }
  return touched;
}

/** 造（或复用）`id@level` 变体；不值当造时返回 null。 */
function createVariant(
  id: string,
  level: number,
  registry: Record<string, any>,
  registered: string[],
  visiting: Set<string>,
): string | null {
  if (level === LEVEL_MAX) return null; // 满级不动 → 与直接调引擎逐位一致
  const variant = `${id}${VARIANT_SEP}${level}`;
  if (registry[variant]) return variant;
  const base = registry[id];
  if (!base) return null;
  if (visiting.has(variant)) return null; // 链成环时兜底（现有数据没有）
  const paths = Object.entries(anchorsFor(registry, id)).filter(([, curve]) => curve.v1 !== curve.v10);
  if (level < LEVEL_MAX && paths.length === 0 && !hasChainRefs(base)) return null;

  const patched = cloneDeep(base);
  let touched = level > LEVEL_MAX;
  if (touched) awaken(patched, level);
  else for (const [path, curve] of paths) {
    if (patchPath(patched, path, valueAt(curve, level))) touched = true;
  }
  visiting.add(variant);
  const chained = rewriteChains(patched, level, registry, registered, visiting);
  visiting.delete(variant);
  if (!touched && !chained) return null;

  patched.id = variant;
  patched.level1Ratio = LEVEL1_RATIO;
  registry[variant] = patched;
  registered.push(variant);
  return variant;
}

function anchorsFor(registry: Record<string, any>, id: string): Record<string, LevelCurve> {
  const hit = ANCHOR_CACHE.get(id);
  if (hit) return hit;
  const def = registry[id];
  const anchors = def ? levelAnchorsOf(def, id) : {};
  ANCHOR_CACHE.set(id, anchors);
  return anchors;
}

/**
 * 把一个单位的战法等级落地：为每个「非满级 + 可缩放」的战法注册 `id@L` 变体，
 * 并把该单位四个槽位（含 mainSkillId）里的 id 换成变体 id。
 *
 * @param generals   待处理的武将（会被就地改写战法 id）
 * @param registry   SKILL_REGISTRY（引擎的注册表对象，只新增键、不覆盖已有条目）
 * @param levelOf    取「某武将某战法的等级」，缺省读 `general.skillLevels`
 * @returns 实际注册的变体 id 列表（便于日志/排查）
 */
export function applySkillLevels(
  generals: Array<{ skillLevels?: Record<string, number>; mainSkillId?: string } & Record<string, any>>,
  registry: Record<string, any>,
  levelOf?: (general: any, skillId: string) => number,
): string[] {
  const KEYS = ['activeSkillIds', 'passiveSkillIds', 'commandSkillIds', 'pursuitSkillIds'] as const;
  const levelFor = levelOf ?? ((g: any, id: string) => g.skillLevels?.[id]);
  const registered: string[] = [];
  const visiting = new Set<string>();
  const variantOf = (id: string, level: number): string | null =>
    createVariant(id, clampLevel(level, id), registry, registered, visiting);

  for (const general of generals) {
    for (const key of KEYS) {
      const ids: string[] = Array.isArray(general[key]) ? general[key] : [];
      if (ids.length === 0) continue;
      general[key] = ids.map((id) => variantOf(id, levelFor(general, id)) ?? id);
    }
    if (general.mainSkillId) {
      general.mainSkillId =
        variantOf(general.mainSkillId, levelFor(general, general.mainSkillId)) ?? general.mainSkillId;
    }
  }
  return registered;
}
