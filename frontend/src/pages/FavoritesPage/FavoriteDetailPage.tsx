import { useEffect, useState } from 'react';
import { Alert, Empty, Spin } from 'antd';
import { isAxiosError } from 'axios';
import { Link, useLocation, useParams } from 'react-router-dom';
import { getFavorite, getPresentation, type IFavoriteOutfit, type IPresentation } from '../../features/outfit-generation/api/presentation.api';
import GenerationResults from '../../features/outfit-generation/components/GenerationResults/GenerationResults';
import { useLanguage } from '../../shared/i18n/LanguageContext';
import AppHeader from '../../shared/ui/AppHeader/AppHeader';
import AppBottomNav from '../../shared/ui/AppBottomNav/AppBottomNav';
import styles from './FavoritesPage.module.css';

export default function FavoriteDetailPage() {
  const { outfitId } = useParams<{ outfitId: string }>();
  const location = useLocation();
  const { t } = useLanguage();
  const [favorite, setFavorite] = useState<IFavoriteOutfit | null>(null);
  const [presentation, setPresentation] = useState<IPresentation | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<'missing' | 'network' | null>(null);
  const [retry, setRetry] = useState(0);
  const search = typeof location.state?.favoritesSearch === 'string' && location.state.favoritesSearch.startsWith('?')
    ? location.state.favoritesSearch : '';

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const [saved, mode] = await Promise.all([getFavorite(outfitId!, controller.signal), getPresentation(controller.signal)]);
        if (!controller.signal.aborted) { setFavorite(saved); setPresentation(mode); }
      } catch (reason) {
        if (!controller.signal.aborted) setError(isAxiosError(reason) && reason.response?.status === 404 ? 'missing' : 'network');
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    if (outfitId) void load();
    return () => controller.abort();
  }, [outfitId, retry]);

  return <div className={styles.page}>
    <AppHeader title={t('Просмотр образа')} showBack backTo={`/favorites${search}`} wide />
    <main className={styles.content}>
      {loading ? <div className={styles.state}><Spin size="large" /></div>
        : error === 'missing' ? <div className={styles.empty}><Empty description={t('Образ не найден или недоступен.')}>
          <Link to="/favorites">{t('К избранным образам')}</Link>
        </Empty></div> : error ? <Alert type="error" showIcon title={t('Не удалось загрузить образ.')}
          action={<button type="button" className={styles.retry} onClick={() => setRetry(value => value + 1)}>{t('Повторить')}</button>} />
          : favorite && presentation && <>
            <div className={styles.intro}><div className={styles.heading}><h1>{t('Ваш образ')}</h1></div>
              <p>{t('Все вещи и рекомендации из первоначального подбора.')}</p></div>
            <div className={styles.context}>
              {favorite.generation.prompt && <p>{favorite.generation.prompt}</p>}
              {favorite.generation.city && <p>{favorite.generation.city}</p>}
              <Link to={`/outfit-generation/${favorite.generation_id}/results`}>{t('Открыть исходную подборку')}</Link>
            </div>
            <p className={styles.note}>{t('Цены, размеры и рекомендации сохранены на момент подбора. Актуальное наличие и стоимость проверьте в магазине.')}</p>
            <GenerationResults key={favorite.outfit.id} entries={[{ outfit: favorite.outfit, shoeSize: favorite.shoe_size }]}
              layout={presentation.layout} showItemList />
          </>}
    </main>
    <AppBottomNav />
  </div>;
}
