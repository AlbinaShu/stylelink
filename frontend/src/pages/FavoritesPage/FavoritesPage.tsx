import { useEffect, useState } from 'react';
import { Alert, Empty, Input, Pagination, Select, Spin } from 'antd';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { getFavoritesPage, getPresentation, type FavoritesSort, type IFavoritesPage } from '../../features/outfit-generation/api/presentation.api';
import { useFavorites } from '../../features/outfit-generation/hooks/useFavorites';
import GenerationResults from '../../features/outfit-generation/components/GenerationResults/GenerationResults';
import type { OutfitResultsLayout } from '../../features/outfit-generation/types';
import AppBottomNav from '../../shared/ui/AppBottomNav/AppBottomNav';
import AppHeader from '../../shared/ui/AppHeader/AppHeader';
import Button from '../../shared/ui/Button/Button';
import { useLanguage } from '../../shared/i18n/LanguageContext';
import styles from './FavoritesPage.module.css';

const SORTS: FavoritesSort[] = ['newest', 'oldest', 'price_asc', 'price_desc'];

export default function FavoritesPage() {
  const { t } = useLanguage();
  const navigate = useNavigate();
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const requestedPage = Number(params.get('page'));
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
  const q = (params.get('q') ?? '').slice(0, 150);
  const sort = SORTS.includes(params.get('sort') as FavoritesSort) ? params.get('sort') as FavoritesSort : 'newest';
  const favorites = useFavorites();
  const [result, setResult] = useState<IFavoritesPage | null>(null);
  const [layout, setLayout] = useState<OutfitResultsLayout>('collage');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);

  function update(values: Record<string, string>) {
    setParams(previous => {
      const next = new URLSearchParams(previous);
      for (const [key, value] of Object.entries(values)) {
        if (value) next.set(key, value); else next.delete(key);
      }
      return next;
    });
  }

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      setLoading(true);
      setError(false);
      try {
        const [saved, presentation] = await Promise.all([
          getFavoritesPage(page, q, sort, controller.signal), getPresentation(controller.signal),
        ]);
        if (controller.signal.aborted) return;
        if (page > 1 && page > Math.max(1, saved.pages)) {
          setParams(previous => { const next = new URLSearchParams(previous); next.set('page', String(Math.max(1, saved.pages))); return next; }, { replace: true });
          return;
        }
        setResult(saved);
        setLayout(presentation.layout);
      } catch {
        if (!controller.signal.aborted) setError(true);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void load();
    return () => controller.abort();
  }, [page, q, sort, favorites.revision, retry, setParams]);

  return (
    <div className={styles.page}>
      <AppHeader title={t('Избранное')} showBack backTo="/profile" wide />
      <main className={styles.content}>
        <div className={styles.intro}>
          <div className={styles.heading}><h1>{t('Избранные образы')}</h1>
            {result && <span className={styles.count} aria-live="polite">{t('Сохранено: {count}', { count: result.total_all })}</span>}
          </div>
          <p>{t('Сохраните понравившийся образ, чтобы вернуться к вещам, размерам и ссылкам на магазины.')}</p>
        </div>
        {(result?.total_all !== 0 || q) && <div className={styles.toolbar}>
          <Input.Search key={q} defaultValue={q} allowClear maxLength={150} size="large"
            placeholder={t('Поиск по названию образа или вещи')} aria-label={t('Поиск по избранному')}
            onSearch={value => update({ q: value.trim(), page: '' })} />
          <Select value={sort} size="large" aria-label={t('Порядок образов')}
            options={[
              { value: 'newest', label: t('Сначала новые') }, { value: 'oldest', label: t('Сначала старые') },
              { value: 'price_asc', label: t('Сначала дешевле') }, { value: 'price_desc', label: t('Сначала дороже') },
            ]} onChange={(value: FavoritesSort) => update({ sort: value, page: '' })} />
        </div>}
        {loading ? <div className={styles.state} role="status" aria-label={t('Загружаем избранное')}><Spin size="large" /></div>
          : error ? <Alert type="error" showIcon title={t('Не удалось загрузить избранное.')}
            action={<button type="button" className={styles.retry} onClick={() => setRetry(value => value + 1)}>{t('Повторить')}</button>} />
          : result?.total_all === 0 ? <div className={styles.empty}><Empty description={t('У вас пока нет сохранённых образов.')}>
            <p>{t('Нажмите «Сохранить образ» в результатах подбора. Он появится здесь.')}</p>
            <Button title={t('Подобрать образы')} onClick={() => navigate('/outfit-generation')} />
          </Empty></div> : result?.total === 0 ? <div className={styles.empty}><Empty description={t('По этому запросу ничего не найдено.')}>
            <Button title={t('Сбросить поиск')} onClick={() => update({ q: '', page: '' })} />
          </Empty></div> : result && <>
            <GenerationResults entries={result.items.filter(item => !favorites.ready || favorites.ids.has(item.outfit.id))
              .map(favorite => ({ outfit: favorite.outfit, shoeSize: favorite.shoe_size }))}
              layout={layout} savedDates={Object.fromEntries(result.items.map(item => [item.outfit.id, item.saved_at]))}
              onOpenOutfit={id => navigate(`/favorites/${id}`, { state: { favoritesSearch: location.search } })} />
            {result.pages > 1 && <div className={styles.pagination}><Pagination current={page} total={result.total}
              pageSize={result.page_size} showSizeChanger={false} onChange={value => {
                update({ page: String(value) }); window.scrollTo({ top: 0, behavior: 'instant' });
              }} /></div>}
          </>}
      </main>
      <AppBottomNav />
    </div>
  );
}
