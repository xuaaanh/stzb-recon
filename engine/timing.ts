/** 实战截图：步步为营在第 1 回合「回合前阶段」已刷新到 22%，不等持有者行动。
 * 只在桥进程注册。准备阶段先挂原被动，后续逐回合复用引擎的延迟结算和同源叠加。
 */
export function registerStepDefense(registry: Record<string, any>, rounds: number) {
  const step = registry.bubu_weiyin;
  if (step?.timing !== 'round_start') return;
  registry.bubu_weiyin = {
    ...step, timing: 'battle_start',
    delayedRoundOutputs: Array.from({length: rounds}, (_, i) => ({
      // 引擎延迟段仅支持挑选友军或敌军。锁定友军无需随机抽选，实际效果只给自身。
      afterRounds: i + 1, targetSide: 'ally', targetMode: 'all',
      output: step.output.map((effect: any) => ({...effect, targetSide: 'self'})),
    })),
  };
}
