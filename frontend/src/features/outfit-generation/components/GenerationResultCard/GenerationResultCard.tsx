import { useEffect, useRef, useState } from 'react';
import { CheckOutlined, HeartOutlined, LoadingOutlined, PictureOutlined } from '@ant-design/icons';
import Button from '../../../../shared/ui/Button/Button';
import { useLanguage } from '../../../../shared/i18n/LanguageContext';
import { getOutfitCollage, type IOutfitCollage } from '../../api/presentation.api';
import type { IOutfit, IOutfitItem, OutfitResultsLayout } from '../../types';
import styles from './GenerationResultCard.module.css';

interface IGenerationResultCardProps {
  outfit: IOutfit;
  number: number;
  layout: OutfitResultsLayout;
  selectedItemId: string | null;
  saved: boolean;
  saving: boolean;
  onSelectItem: (id: string) => void;
  onToggleFavorite: () => void;
}

const OCCASION_LABELS: Record<string, string> = {
  office: 'Офис', date: 'Свидание', walk: 'Прогулка',
  event: 'Мероприятие', travel: 'Путешествие',
};
const STYLE_LABELS: Record<string, string> = {
  business: 'Деловой', casual: 'Кэжуал', sport: 'Спортивный', romantic: 'Романтический',
};

function PreviewItem({ item, selected, onSelect }: {
  item: IOutfitItem; selected: boolean; onSelect: () => void;
}) {
  const { t } = useLanguage();
  const [failed, setFailed] = useState<string | null>(null);
  return (
    <button type="button" id={`preview-${item.id}`}
      className={`${styles.item} ${selected ? styles.selected : ''}`}
      onClick={onSelect} aria-label={t('Информация о товаре: {name}', { name: item.name })}
      aria-expanded={selected} aria-controls={selected ? `detail-${item.id}` : undefined}
      title={item.name}>
      {item.image && item.image !== failed ? (
        <img key={item.image} src={item.image} alt="" decoding="async" onError={() => setFailed(item.image)} />
      ) : <span className={styles.placeholder} aria-hidden="true"><PictureOutlined /></span>}
      <span className={styles.hotspot} aria-hidden="true" />
    </button>
  );
}

function CollagePreview({ outfit, selectedItemId, onSelectItem }:
  Pick<IGenerationResultCardProps, 'outfit' | 'selectedItemId' | 'onSelectItem'>) {
  const { t } = useLanguage();
  const previewRef = useRef<HTMLDivElement>(null);
  const [collage, setCollage] = useState<IOutfitCollage | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    const preview = previewRef.current;
    if (!preview) return;

    const controller = new AbortController();
    let timer: number | undefined;
    let interval = 3500;
    async function refreshCollage() {
      try {
        const result = await getOutfitCollage(outfit.id, controller.signal);
        if (controller.signal.aborted) return;
        if (result.image) {
          setCollage(result);
        } else if (result.pending) {
          timer = window.setTimeout(refreshCollage, interval);
          interval = Math.min(interval + 1000, 10000);
        } else {
          setUnavailable(true);
        }
      } catch {
        if (!controller.signal.aborted) setUnavailable(true);
      }
    }

    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      observer.disconnect();
      void refreshCollage();
    });
    observer.observe(preview);
    return () => {
      observer.disconnect();
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [outfit.id]);

  const visible = loaded && !unavailable;
  const unplaced = unavailable ? outfit.items : visible ? outfit.items.filter(item => !collage?.slots[item.id]) : [];

  return (
    <>
      <div ref={previewRef} className={`${styles.preview} ${styles.collage}`} aria-busy={!visible && !unavailable}>
        {collage?.image && !unavailable && <img className={`${styles.collagePhoto} ${visible ? styles.visible : ''}`}
          src={collage.image} alt="" decoding="async" onLoad={() => setLoaded(true)} onError={() => setUnavailable(true)} />}
        {!visible && <div className={styles.collageStatus} role="status">
          {unavailable ? <PictureOutlined aria-hidden="true" /> : <LoadingOutlined aria-hidden="true" />}
          {unavailable ? t('Коллаж недоступен') : t('Готовим коллаж…')}
        </div>}
        {visible && outfit.items.map(item => {
          const slot = collage?.slots[item.id];
          if (!slot) return null;
          const [left, top, right, bottom] = slot;
          const selected = selectedItemId === item.id;
          return <button type="button" key={item.id} id={`preview-${item.id}`}
            className={`${styles.collageSlot} ${selected ? styles.selected : ''}`}
            style={{ left: `${left}%`, top: `${top}%`, width: `${right - left}%`, height: `${bottom - top}%` }}
            aria-label={t('Информация о товаре: {name}', { name: item.name })}
            aria-expanded={selected} aria-controls={selected ? `detail-${item.id}` : undefined}
            title={item.name} onClick={() => onSelectItem(item.id)}>
            <span className={styles.hotspot} aria-hidden="true" />
          </button>;
        })}
      </div>
      {unplaced.length > 0 && <div className={styles.productLinks}>
        {unplaced.map(item => <button type="button" key={item.id} id={`preview-${item.id}`}
          aria-expanded={selectedItemId === item.id}
          aria-controls={selectedItemId === item.id ? `detail-${item.id}` : undefined}
          onClick={() => onSelectItem(item.id)}>{item.name}</button>)}
      </div>}
    </>
  );
}

export default function GenerationResultCard({
  outfit, number, layout, selectedItemId, saved, saving, onSelectItem, onToggleFavorite,
}: IGenerationResultCardProps) {
  const { language, t } = useLanguage();
  const titleNumber = /^Образ (\d+)$/.exec(outfit.title)?.[1];
  const title = titleNumber ? t('Образ {number}', { number: titleNumber }) : outfit.title;
  const meta = [outfit.occasion ? t(OCCASION_LABELS[outfit.occasion] ?? outfit.occasion) : null,
    outfit.style ? t(STYLE_LABELS[outfit.style] ?? outfit.style) : null].filter(Boolean).join(' · ');

  return (
    <article className={styles.card}>
      {layout === 'collage' ? <CollagePreview outfit={outfit} selectedItemId={selectedItemId} onSelectItem={onSelectItem} />
        : <div className={`${styles.preview} ${styles.cards}`}
        data-count={Math.min(outfit.items.length, 7)}>
        {outfit.items.map(item => (
          <PreviewItem key={item.id} item={item} selected={selectedItemId === item.id}
            onSelect={() => onSelectItem(item.id)} />
        ))}
      </div>}
      <div className={styles.summary}>
        <h2 className={styles.title}>{titleNumber ? title : `${number}. ${title}`}</h2>
        <p className={styles.totalPrice}>{Math.round(outfit.total_price).toLocaleString(language === 'en' ? 'en-US' : 'ru-RU')} ₽</p>
        {meta && <p className={styles.meta}>{meta}</p>}
        {outfit.ai_explanation && <p className={styles.description}>{outfit.ai_explanation}</p>}
        <Button block className={`${styles.save} ${saved ? styles.saved : ''}`}
          title={saved ? t('В избранном · Удалить') : t('Сохранить образ')}
          icon={saved ? <CheckOutlined /> : <HeartOutlined />}
          onClick={onToggleFavorite} isLoading={saving} isDisabled={saving} />
      </div>
    </article>
  );
}
