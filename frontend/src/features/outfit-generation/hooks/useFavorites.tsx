import { useEffect } from 'react';
import { message } from 'antd';
import { useNavigate } from 'react-router-dom';
import { useAuthStore } from '../../auth/model/auth.store';
import { useLanguage } from '../../../shared/i18n/LanguageContext';
import { FAVORITES_CHANGED_KEY, useFavoritesStore } from '../model/favorites.store';
import styles from './useFavorites.module.css';

export function useFavorites() {
  const token = useAuthStore(state => state.accessToken);
  const favorites = useFavoritesStore();
  const load = favorites.load;
  useEffect(() => {
    void load();
    const refresh = () => { void load(); };
    const onStorage = (event: StorageEvent) => {
      if (event.key === FAVORITES_CHANGED_KEY) refresh();
    };
    window.addEventListener('focus', refresh);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener('focus', refresh);
      window.removeEventListener('storage', onStorage);
    };
  }, [token, load]);
  return favorites;
}

export function useFavoriteActions() {
  const { t } = useLanguage();
  const navigate = useNavigate();
  async function change(id: string, saved: boolean) {
    try {
      if (!await useFavoritesStore.getState().change(id, saved)) return;
      const key = `favorite-${id}`;
      void message.success({ key, duration: saved ? 4 : 7, content: <span>
        {t(saved ? 'Образ сохранён в избранное.' : 'Образ удалён из избранного.')} {' '}
        <button type="button" className={styles.toastAction} onClick={() => {
          message.destroy(key);
          if (saved) navigate('/favorites'); else void change(id, true);
        }}>{t(saved ? 'Открыть избранное' : 'Вернуть')}</button>
      </span> });
    } catch {
      void message.error(t('Не удалось изменить избранное. Попробуйте ещё раз.'));
    }
  }
  return change;
}
