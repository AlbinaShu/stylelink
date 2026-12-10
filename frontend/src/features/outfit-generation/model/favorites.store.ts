import { create } from 'zustand';
import { useAuthStore } from '../../auth/model/auth.store';
import { getFavoriteIds, removeFavorite, saveFavorite } from '../api/presentation.api';

export const FAVORITES_CHANGED_KEY = 'stylelink-favorites-changed';

interface FavoritesState {
  ids: ReadonlySet<string>;
  pending: ReadonlySet<string>;
  ready: boolean;
  error: boolean;
  revision: number;
  load: () => Promise<void>;
  change: (id: string, saved: boolean) => Promise<boolean>;
}

let epoch = 0;
let loading: { epoch: number; promise: Promise<void> } | null = null;

export const useFavoritesStore = create<FavoritesState>((set, get) => ({
  ids: new Set(), pending: new Set(), ready: false, error: false, revision: 0,
  load: () => {
    if (!useAuthStore.getState().accessToken) return Promise.resolve();
    if (loading?.epoch === epoch) return loading.promise;
    const requestEpoch = epoch;
    const revision = get().revision;
    const promise = (async () => {
      try {
        const ids = await getFavoriteIds();
        // A slow read must not undo a later save/remove or cross an account change.
        if (epoch === requestEpoch && revision === get().revision) {
          const changed = ids.length !== get().ids.size || ids.some(id => !get().ids.has(id));
          set({ ids: new Set(ids), ready: true, error: false, revision: revision + (changed ? 1 : 0) });
        }
      } catch {
        if (epoch === requestEpoch) set({ error: true });
      } finally {
        if (loading?.epoch === requestEpoch) loading = null;
      }
    })();
    loading = { epoch: requestEpoch, promise };
    return promise;
  },
  change: async (id, saved) => {
    if (!get().ready || get().pending.has(id) || get().ids.has(id) === saved) return false;
    const requestEpoch = epoch;
    set({ pending: new Set(get().pending).add(id) });
    try {
      if (saved) await saveFavorite(id); else await removeFavorite(id);
      if (epoch !== requestEpoch) return false;
      const ids = new Set(get().ids);
      if (saved) ids.add(id); else ids.delete(id);
      set({ ids, revision: get().revision + 1, error: false });
      // Other tabs refresh from the server; no personal outfit data is stored here.
      try { localStorage.setItem(FAVORITES_CHANGED_KEY, `${Date.now()}-${Math.random()}`); } catch { /* Storage may be disabled. */ }
      return true;
    } catch (error) {
      if (epoch !== requestEpoch) return false;
      throw error;
    } finally {
      if (epoch === requestEpoch) {
        const pending = new Set(get().pending);
        pending.delete(id);
        set({ pending });
      }
    }
  },
}));

useAuthStore.subscribe((state, previous) => {
  if (state.accessToken === previous.accessToken) return;
  epoch += 1;
  loading = null;
  useFavoritesStore.setState({ ids: new Set(), pending: new Set(), ready: false, error: false, revision: 0 });
});
