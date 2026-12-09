import { useEffect, useRef, useState } from 'react';
import { CloseOutlined } from '@ant-design/icons';
import { message } from 'antd';
import type { IResultOutfit, OutfitResultsLayout } from '../../types';
import { removeFavorite, saveFavorite } from '../../api/presentation.api';
import { useLanguage } from '../../../../shared/i18n/LanguageContext';
import GenerationResultCard from '../GenerationResultCard/GenerationResultCard';
import GenerationResultProduct from '../GenerationResultProduct/GenerationResultProduct';
import styles from './GenerationResults.module.css';

interface IGenerationResultsProps {
  entries: IResultOutfit[];
  layout: OutfitResultsLayout;
  favoriteIds: ReadonlySet<string>;
  onFavoriteChange: (outfitId: string, saved: boolean) => void;
}

export default function GenerationResults({ entries, layout, favoriteIds, onFavoriteChange }: IGenerationResultsProps) {
  const { t } = useLanguage();
  const [selectedItem, setSelectedItem] = useState<string | null>(null);
  const [openedItems, setOpenedItems] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState<Set<string>>(new Set());
  const inFlight = useRef(new Set<string>());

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

  async function toggleFavorite(id: string) {
    if (inFlight.current.has(id)) return;
    inFlight.current.add(id);
    setPending(previous => new Set(previous).add(id));
    const saved = favoriteIds.has(id);
    try {
      if (saved) await removeFavorite(id);
      else await saveFavorite(id);
      onFavoriteChange(id, !saved);
    } catch {
      void message.error(t('Не удалось изменить избранное. Попробуйте ещё раз.'));
    } finally {
      inFlight.current.delete(id);
      setPending(previous => { const next = new Set(previous); next.delete(id); return next; });
    }
  }

  return (
    <div className={styles.results}>
      <div className={styles.grid}>
        {entries.map(({ outfit }, index) => (
          <GenerationResultCard key={outfit.id} outfit={outfit} number={index + 1}
            layout={layout} selectedItemId={selectedItem} saved={favoriteIds.has(outfit.id)}
            saving={pending.has(outfit.id)} onSelectItem={selectItem}
            onToggleFavorite={() => { void toggleFavorite(outfit.id); }} />
        ))}
      </div>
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
