import { useEffect, useState } from 'react';
import { Alert, Empty, Spin } from 'antd';
import { useNavigate } from 'react-router-dom';
import { getFavorites, getPresentation, type IFavoriteOutfit } from '../../features/outfit-generation/api/presentation.api';
import GenerationResults from '../../features/outfit-generation/components/GenerationResults/GenerationResults';
import type { OutfitResultsLayout } from '../../features/outfit-generation/types';
import AppBottomNav from '../../shared/ui/AppBottomNav/AppBottomNav';
import AppHeader from '../../shared/ui/AppHeader/AppHeader';
import Button from '../../shared/ui/Button/Button';
import { useLanguage } from '../../shared/i18n/LanguageContext';
import styles from '../GenerationResultsPage/GenerationResultsPage.module.css';

export default function FavoritesPage() {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const [favorites, setFavorites] = useState<IFavoriteOutfit[]>([]);
  const [layout, setLayout] = useState<OutfitResultsLayout>('collage');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(false);
      try {
        const [saved, presentation] = await Promise.all([getFavorites(), getPresentation()]);
        if (active) { setFavorites(saved); setLayout(presentation.layout); }
      } catch {
        if (active) setError(true);
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => { active = false; };
  }, [retry]);

  return (
    <div className={styles.page}>
      <AppHeader title={t('Избранное')} showBack wide />
      <main className={styles.content}>
        <div className={styles.intro}>
          <h1>{t('Избранное')}</h1>
          <p>{t('Все сохранённые образы в одном месте.')}</p>
        </div>
        {loading ? <div className={styles.state}><Spin size="large" /></div>
          : error ? <Alert type="error" showIcon message={t('Не удалось загрузить избранное.')}
            action={<button type="button" className={styles.retry} onClick={() => setRetry(value => value + 1)}>{t('Повторить')}</button>} />
          : favorites.length === 0 ? <Empty description={t('У вас пока нет сохранённых образов.')}>
            <Button title={t('Подобрать образы')} onClick={() => navigate('/outfit-generation')} />
          </Empty> : <GenerationResults
            entries={favorites.map(favorite => ({ outfit: favorite.outfit, shoeSize: favorite.shoe_size }))}
            layout={layout} favoriteIds={new Set(favorites.map(favorite => favorite.outfit.id))}
            onFavoriteChange={(id, saved) => { if (!saved) setFavorites(previous => previous.filter(favorite => favorite.outfit.id !== id)); }}
          />}
      </main>
      <AppBottomNav />
    </div>
  );
}
