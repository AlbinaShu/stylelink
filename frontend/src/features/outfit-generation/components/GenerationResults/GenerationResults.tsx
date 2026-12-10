import { useEffect, useState } from 'react';
import { CloseOutlined } from '@ant-design/icons';
import { Alert } from 'antd';
import type { IResultOutfit, OutfitResultsLayout } from '../../types';
import { useFavoriteActions, useFavorites } from '../../hooks/useFavorites';
import { useLanguage } from '../../../../shared/i18n/LanguageContext';
import GenerationResultCard from '../GenerationResultCard/GenerationResultCard';
import GenerationResultProduct from '../GenerationResultProduct/GenerationResultProduct';
import styles from './GenerationResults.module.css';

interface IGenerationResultsProps {
  entries: IResultOutfit[];
  layout: OutfitResultsLayout;
  onOpenOutfit?: (id: string) => void;
  savedDates?: Record<string, string | null>;
  showItemList?: boolean;
}

export default function GenerationResults({ entries, layout, onOpenOutfit, savedDates, showItemList }: IGenerationResultsProps) {
  const { t } = useLanguage();
  const [selectedItem, setSelectedItem] = useState<string | null>(null);
  const [openedItems, setOpenedItems] = useState<Set<string>>(new Set());
  const favorites = useFavorites();
  const changeFavorite = useFavoriteActions();

  useEffect(() => {
    if (!selectedItem) return;
    const detail = document.getElementById(`detail-${selectedItem}`);
    if (detail) detail.scrollIntoView({ block: 'start', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
  }, [selectedItem]);

  function closeDetail(id: string) {
    setSelectedItem(null);
    const preview = document.getElementById(`preview-${id}`);
    preview?.focus({ preventScroll: true });
    preview?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  function selectItem(id: string) {
    if (selectedItem === id) { closeDetail(id); return; }
    setOpenedItems(previous => new Set(previous).add(id));
    setSelectedItem(id);
  }

  return (
    <div className={styles.results}>
      {favorites.error && <Alert type="warning" showIcon title={t('Не удалось загрузить избранное.')}
        action={<button type="button" className={styles.close} onClick={() => { void favorites.load(); }}>{t('Повторить')}</button>} />}
      <div className={`${styles.grid} ${onOpenOutfit ? styles.collection : ''}`}>
        {entries.map(({ outfit }, index) => (
          <GenerationResultCard key={outfit.id} outfit={outfit} number={index + 1}
            layout={layout} selectedItemId={selectedItem} saved={favorites.ids.has(outfit.id)}
            saving={favorites.pending.has(outfit.id)} favoriteReady={favorites.ready} onSelectItem={selectItem}
            savedAt={savedDates?.[outfit.id]}
            onOpenOutfit={onOpenOutfit ? () => onOpenOutfit(outfit.id) : undefined}
            onToggleFavorite={() => { void changeFavorite(outfit.id, !favorites.ids.has(outfit.id)); }} />
        ))}
      </div>
      {showItemList && <nav className={styles.itemList} aria-label={t('Вещи в образе')}>
        <h2>{t('Вещи в образе')}</h2>
        <p>{t('Выберите вещь, чтобы посмотреть размеры, рекомендации и ссылку на магазин.')}</p>
        {entries.flatMap(({ outfit }) => outfit.items.map(item => <button key={item.id} type="button"
          aria-expanded={selectedItem === item.id} aria-controls={openedItems.has(item.id) ? `detail-${item.id}` : undefined}
          onClick={() => selectItem(item.id)}>{item.name}</button>))}
      </nav>}
      {entries.flatMap(({ outfit, shoeSize }) => outfit.items.filter(item => openedItems.has(item.id)).map(item => (
        <section key={item.id} className={styles.detailPanel} id={`detail-${item.id}`}
          hidden={selectedItem !== item.id} aria-label={t('Информация о товаре: {name}', { name: item.name })}>
          <div className={styles.detailHeading}>
            <h2>{t('Выбранная вещь')}</h2>
            <button type="button" className={styles.close} onClick={() => closeDetail(item.id)}>
              {t('Свернуть')} <CloseOutlined />
            </button>
          </div>
          <GenerationResultProduct item={item} outfitId={outfit.id} shoeSize={shoeSize} expanded />
        </section>
      )))}
    </div>
  );
}
