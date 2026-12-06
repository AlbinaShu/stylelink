import { useEffect, useRef, useState } from 'react';
import type { Product } from '../../features/onboarding/model/results';
import { MISSING_SOURCE, money, safeProductUrl } from '../../features/onboarding/model/flow';
import { sendBuyClick, sendSizeChanged } from '../../features/experiment-events/api/experiment-events.api';
import { getSessionId } from '../../shared/utils/session';
import styles from './ResultsPage.module.css';

export function ProductImage({ product }: { product: Product }) {
  const [failed, setFailed] = useState(false);
  if (product.crop) {
    const { src, scale, x, y } = product.crop;
    return <span className={styles.crop}><img src={src} alt="Иллюстрация товара из макета" style={{ width: `${scale * 100}%`, height: `${scale * 100}%`, left: `${x * 100}%`, top: `${y * 100}%` }} /></span>;
  }
  const src = safeProductUrl(product.image);
  if (!src || failed) return <span className={styles.noImage}>{MISSING_SOURCE}</span>;
  return <img className={styles.productImage} src={src} alt={product.name} onError={() => setFailed(true)} />;
}

interface Props {
  product: Product;
  outfitId: string;
  measurements: { chest?: number | string | null; waist?: number | string | null; hips?: number | string | null };
  onClose: () => void;
}

export default function ProductDetails({ product, outfitId, measurements, onClose }: Props) {
  const [selectedSize, setSelectedSize] = useState(product.availableSizes.includes(product.recommendedSize ?? '') ? product.recommendedSize! : '');
  const [trackingError, setTrackingError] = useState(false);
  const section = useRef<HTMLElement>(null);
  const url = safeProductUrl(product.url);
  const fit = product.fit;
  const insufficient = fit?.status === 'insufficient_evidence';
  const fitTone = fit?.status === 'predicted' && fit.fit_signal === 'true_to_size' ? 'match' : fit?.status === 'predicted' && (fit.fit_signal === 'runs_small' || fit.fit_signal === 'runs_large') ? 'deviation' : 'unknown';
  const fitTitle = insufficient ? 'Недостаточно данных' : fit?.status === 'predicted' && fit.fit_signal ? ({ runs_small: 'Модель маломерит', true_to_size: 'Модель соответствует размерной сетке', runs_large: 'Модель большемерит' }[fit.fit_signal] ?? MISSING_SOURCE) : MISSING_SOURCE;
  const marketplaceId = product.marketplace?.toLowerCase();
  const marketplace = marketplaceId === 'yandex_market' || marketplaceId === 'яндекс маркет' ? 'Яндекс Маркет' : marketplaceId === 'wildberries' ? 'Wildberries' : product.marketplace;
  const marketplaceTone = marketplace === 'Яндекс Маркет' ? 'yandex' : marketplace === 'Wildberries' ? 'wildberries' : 'unknown';
  const buyTitle = marketplace === 'Яндекс Маркет' ? 'Открыть на Яндекс Маркет' : marketplace === 'Wildberries' ? 'Открыть на Wildberries' : 'Открыть товар';
  const confidence = fit?.status === 'predicted' && typeof fit.confidence === 'number' && fit.confidence >= 0 && fit.confidence <= 1 ? `${Math.round(fit.confidence * 100)}%` : MISSING_SOURCE;

  useEffect(() => {
    const handler = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    document.addEventListener('keydown', handler);
    const frame = requestAnimationFrame(() => section.current?.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' }));
    return () => { document.removeEventListener('keydown', handler); cancelAnimationFrame(frame); };
  }, [onClose]);

  const choose = (size: string) => {
    const previous = selectedSize;
    setSelectedSize(size);
    if (!previous || previous === size || !product.productId) return;
    try {
      void sendSizeChanged({ session_id: getSessionId(), timestamp: new Date().toISOString(), product_id: product.productId, outfit_id: outfitId, outfit_item_id: product.id, recommended_size: product.recommendedSize, previous_size: previous, selected_size: size }).catch(() => setTrackingError(true));
    } catch { setTrackingError(true); }
  };
  const buy = () => {
    if (!product.productId || !selectedSize || product.price === null) return;
    try {
      void sendBuyClick({ session_id: getSessionId(), timestamp: new Date().toISOString(), product_id: product.productId, outfit_id: outfitId, recommended_size: product.recommendedSize, selected_size: selectedSize, price: product.price, match: selectedSize === product.recommendedSize }).catch(() => setTrackingError(true));
    } catch { setTrackingError(true); }
  };
  const tableRows = product.availableSizes.length ? product.availableSizes : Array.from({ length: 4 }, () => MISSING_SOURCE);
  return <section id="product-details" ref={section} className={styles.detail} aria-labelledby="product-details-title">
    <div className={styles.detailHeading}><h2 id="product-details-title">Выбранный товар / {product.name}</h2><button className={styles.collapse} type="button" aria-label="Свернуть карточку" onClick={onClose}>Свернуть карточку</button></div>
    <div className={styles.detailGrid}>
      <h3 className={styles.mobileProductName}>{product.name}</h3>
      <div><div className={styles.detailImage}><ProductImage product={product} /></div><div className={styles.productSource}><span className={styles.marketplace} data-marketplace={marketplaceTone}>{marketplace || MISSING_SOURCE}</span><p>Бренд: {product.brand || MISSING_SOURCE}</p><p data-missing-source="seller">Продавец: {MISSING_SOURCE}</p></div><strong className={styles.productPrice}>{money(product.price)}</strong>
        {url ? <a href={url} target="_blank" rel="noopener noreferrer" className={styles.buy} onClick={buy}>{buyTitle}</a> : <p className={styles.buyMissing} data-missing-source="product-url">{MISSING_SOURCE}</p>}
        <p className={styles.productNote}>Стоимость и наличие — на странице товара.</p>
      </div>
      <div>
        <h3 className={styles.sizeHeading}>Рекомендуем размер {product.recommendedSize || MISSING_SOURCE}</h3>
        <p className={styles.measurements}>Ваши параметры: грудь {measurements.chest || MISSING_SOURCE} см · талия {measurements.waist || MISSING_SOURCE} см · бёдра {measurements.hips || MISSING_SOURCE} см</p>
        <div className={styles.sizes} aria-label="Размеры продавца">{product.availableSizes.length ? product.availableSizes.map(size => <button type="button" className={styles.size} key={size} aria-pressed={selectedSize === size} onClick={() => choose(size)}>{size}</button>) : <span data-missing-source="available-sizes">{MISSING_SOURCE}</span>}</div>
        <h4 className={styles.tableHeading}>Таблица размеров продавца</h4>
        <div className={styles.tableScroll} tabIndex={0} role="region" aria-label="Таблица размеров продавца, прокрутка по горизонтали"><table className={styles.table}>
          <thead><tr><th scope="col">RU</th><th scope="col">Грудь, см</th><th scope="col">Талия, см</th><th scope="col">Бёдра, см</th></tr></thead>
          <tbody>{tableRows.map((size, index) => <tr key={`${size}-${index}`} aria-selected={size !== MISSING_SOURCE && size === selectedSize}><td>{size}</td><td>{MISSING_SOURCE}</td><td>{MISSING_SOURCE}</td><td>{MISSING_SOURCE}</td></tr>)}</tbody>
        </table></div>
        <section className={styles.fit} data-fit-tone={fitTone} aria-label="Анализ посадки по отзывам">
          <div className={styles.fitHeader}><h4>{fitTitle}</h4>{!insufficient && <span>Уверенность {confidence}</span>}</div>
          <p className={styles.fitCount}>{typeof fit?.num_fit_reviews === 'number' ? `Анализ ${fit.num_fit_reviews} отзывов о размере и посадке` : typeof fit?.num_reviews === 'number' ? `Проанализировано отзывов: ${fit.num_reviews}` : MISSING_SOURCE}</p>
          <p>{fit?.explanation || MISSING_SOURCE}</p><p data-missing-source="size-rationale">{MISSING_SOURCE}</p>
          <small>{insufficient ? 'Ориентир по таблице. Процент уверенности не показываем.' : 'Уверенность ИИ относится к выводу о размерной сетке, а не к вероятности того, что вещь точно подойдёт.'}</small>
        </section>
      </div>
    </div>
    <small className={styles.detailFooter}>Источник мерок таблицы продавца: {MISSING_SOURCE}{trackingError ? ` · Источник аналитики: ${MISSING_SOURCE}` : ''}</small>
  </section>;
}
