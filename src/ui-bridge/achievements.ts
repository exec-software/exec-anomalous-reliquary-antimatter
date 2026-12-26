import type { AchievementTile, AchievementsAPI, AchievementsView } from '../api/achievements';
import { emitAchievementChange, invoke, subscribe } from './transport';

interface RecordedAchievements {
  view: AchievementsView;
  unlocked: AchievementTile[];
}

let pending: Promise<unknown> = Promise.resolve();

export const achievementsBridge: AchievementsAPI = {
  view: () => invoke('achievements:view'),
  record: (counter, amount = 1) => {
    // Keep notifications and snapshots in the same order as the durable updates.
    const next = pending.then(async () => {
      const reply = await invoke<RecordedAchievements>('achievements:record', counter, amount);
      emitAchievementChange(reply.view, reply.unlocked);
      return reply.view;
    });
    pending = next.catch(() => undefined);
    return next;
  },
  onChanged: (callback) => subscribe('achievements:changed', callback),
  onUnlocked: (callback) => subscribe('achievements:unlocked', callback),
};
