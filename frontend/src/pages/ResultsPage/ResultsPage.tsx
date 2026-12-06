import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useAuth } from '../../features/auth/hooks/useAuth';
import { getGeneration, getGenerationOutfits } from '../../features/outfit-generation/api/generation.api';
import type { IGeneration } from '../../features/outfit-generation/types';
import { MISSING_SOURCE, experimentVariant, money, readMeasurements, readPreferences } from '../../features/onboarding/model/flow';
import { normalizeOutfits, referenceOutfits } from '../../features/onboarding/model/results';
import type { Outfit, Product } from '../../features/onboarding/model/results';
import { sendRecommendationView, sendTooltipOpen } from '../../features/experiment-events/api/experiment-events.api';
import { getDeviceType, getSessionId } from '../../shared/utils/session';
import Button from '../../shared/ui/Button/Button';
import GenerationWaiting from '../../shared/ui/GenerationWaiting/GenerationWaiting';
import shell from '../../shared/ui/PublicHeader/PublicHeader.module.css';
import ProductDetails, { ProductImage } from './ProductDetails';
import styles from './ResultsPage.module.css';

const statusLabels: Record<string, string> = { created: 'Запрос принят', generating_queries: 'Подбираем поисковые запросы', searching_products: 'Ищем подходящие вещи', forming_outfits: 'Собираем образы', collecting_fit_data: 'Собираем отзывы о посадке', predicting_fit: 'Подбираем размеры' };
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const mobileQuery = '(max-width: 760px)';
const isMobile = () => window.matchMedia(mobileQuery).matches;
const subscribeMobile = (listener: () => void) => {
  const query = window.matchMedia(mobileQuery);
  query.addEventListener('change', listener);
  return () => query.removeEventListener('change', listener);
};

export default function ResultsPage() {
  const { generationId } = useParams<{ generationId: string }>();
  const [params] = useSearchParams();
  const entryVariant = params.get('variant') === 'B' ? 'B' : 'A';
  const auth = useAuth();
  const mobile = useSyncExternalStore(subscribeMobile, isMobile, () => false);
  const [generation, setGeneration] = useState<IGeneration | null>(null);
  const [outfits, setOutfits] = useState<Outfit[]>(generationId ? [] : referenceOutfits);
  const [phase, setPhase] = useState(generationId ? 'loading' : 'reference');
  const [message, setMessage] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [selection, setSelection] = useState<{ outfitId: string; itemId: string } | null>(null);
  const [saveStatus, setSaveStatus] = useState<string | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const tracked = useRef(new Set<string>());
  const view = experimentVariant('results', params.get('view'), generation?.user_id || 'browser');
  const measurements = generation ? { chest: generation.chest, waist: generation.waist, hips: generation.hips } : readMeasurements();
  const draft = readPreferences();
  const budget = generation?.budget ?? (draft.budget ? Number(draft.budget.replace(/\s/g, '').replace(',', '.')) : null);
  const height = generation?.height ?? readMeasurements().height;
  const marketplaces = [...new Set(outfits.flatMap(outfit => outfit.items.map(item => item.marketplace).filter(Boolean)))].join(' · ');

  useEffect(() => {
    if (!generationId) { setOutfits(referenceOutfits()); setPhase('reference'); return; }
    setOutfits([]); setGeneration(null); setSelection(null); setMessage('');
    if (!auth.isLoggedIn || !uuid.test(generationId)) { setPhase('error'); setMessage(MISSING_SOURCE); return; }
    let cancelled = false;
    let timer: number | undefined;
    const controller = new AbortController();
    const poll = async () => {
      try {
        const data = await getGeneration(generationId, controller.signal);
        if (cancelled) return;
        if (!data || typeof data.status !== 'string' || !data.id) throw new Error('missing_generation');
        setGeneration(data);
        if (data.status === 'failed') { setPhase('failed'); setMessage('Не удалось подобрать образы. Попробуйте изменить условия.'); return; }
        if (data.status === 'completed') {
          const response = await getGenerationOutfits(generationId, controller.signal);
          if (cancelled) return;
          setOutfits(normalizeOutfits(response)); setPhase('completed'); return;
        }
        if (!(data.status in statusLabels)) { setPhase('error'); setMessage(MISSING_SOURCE); return; }
        setPhase('loading'); setMessage(statusLabels[data.status]);
        timer = window.setTimeout(() => void poll(), 2500);
      } catch { if (!cancelled) { setPhase('error'); setMessage(MISSING_SOURCE); } }
    };
    setPhase('loading'); void poll();
    return () => { cancelled = true; controller.abort(); clearTimeout(timer); };
  }, [generationId, auth.isLoggedIn, refresh]);

  useEffect(() => {
    if (!generationId || phase !== 'completed' || tracked.current.has(generationId)) return;
    const items = outfits.flatMap(outfit => outfit.items.filter(item => item.productId).map(item => ({ product_id: item.productId!, outfit_id: outfit.id, outfit_item_id: item.id, initial_selected_size: item.recommendedSize, explanation_visible: false })));
    if (!items.length) return;
    tracked.current.add(generationId);
    try { void sendRecommendationView({ session_id: getSessionId(), timestamp: new Date().toISOString(), device_type: getDeviceType(), outfitItems: items }).catch(() => { /* Rendering must work if analytics is unavailable. */ }); } catch { /* Storage unavailable. */ }
  }, [generationId, phase, outfits]);

  const close = useCallback(() => { setSelection(null); requestAnimationFrame(() => trigger.current?.focus()); }, []);
  const open = (outfit: Outfit, product: Product, button: HTMLButtonElement) => {
    if (selection?.itemId === product.id) return;
    trigger.current = button;
    setSelection({ outfitId: outfit.id, itemId: product.id });
    if (product.productId) {
      try { void sendTooltipOpen({ session_id: getSessionId(), timestamp: new Date().toISOString(), product_id: product.productId, outfit_id: outfit.id, outfit_item_id: product.id, tooltip_type: 'product-details', explanation_text: product.fit?.explanation ?? null }).catch(() => {}); } catch { /* Storage unavailable. */ }
    }
  };
  const details = (outfit: Outfit) => {
    const product = outfit.items.find(item => item.id === selection?.itemId);
    return selection?.outfitId === outfit.id && product ? <ProductDetails key={product.id} product={product} outfitId={outfit.id} measurements={measurements} onClose={close} /> : null;
  };
  const save = (outfit: Outfit) => <><Button title="Сохранить образ" size="lg" block onClick={() => setSaveStatus(outfit.id)} />{saveStatus === outfit.id && <p role="status" className={styles.note} data-missing-source="favorites">{MISSING_SOURCE}</p>}</>;
  const chosenOutfit = outfits.find(outfit => outfit.id === selection?.outfitId);
  const title = outfits.length === 3 ? 'Три образа под ваш запрос' : phase === 'completed' && outfits.length ? `${outfits.length} образов под ваш запрос` : 'Образы под ваш запрос';

  if (generationId && phase === 'loading') return <GenerationWaiting variant={entryVariant} />;

  return <div id="top" className={shell.page} data-results-view={view}>
    <header className={styles.header}><div className={`${shell.container} ${styles.headerInner}`}><Link className={shell.brand} to={`/?variant=${entryVariant}`}>AI StyleLink</Link><Link to="/profile" className={styles.headerLink}>Меню</Link></div></header>
    <main id="main-content" className={`${shell.container} ${styles.main}`}>
      <div className={styles.progress}><span className={styles.tag}>Ваша подборка</span>{(phase === 'completed' || phase === 'reference') && <span className={styles.step} aria-current="step">Шаг 3 из 3 · Готово</span>}</div><h1>{title}</h1>
      <p className={styles.intro}>Нажмите на вещь, чтобы узнать цену и размер, посмотреть таблицу и пояснения ИИ.</p>
      <div className={styles.tags}><span className={styles.tag}>{budget !== null ? `До ${money(budget)} каждый` : MISSING_SOURCE}</span><span className={styles.tag}>{height ? `${height} см` : MISSING_SOURCE} · {draft.fit || MISSING_SOURCE}</span><span className={styles.tag}>{marketplaces || MISSING_SOURCE}</span></div>
      {generationId && phase !== 'completed' && <section className={styles.status} role="status" aria-live="polite"><p>{message || 'Загружаем подборку…'}</p><div className={styles.actions}>{phase === 'error' && auth.isLoggedIn && <button type="button" onClick={() => setRefresh(value => value + 1)}>Повторить</button>}{!auth.isLoggedIn && <Link to={`/account?mode=login&variant=${entryVariant}&returnTo=${encodeURIComponent(`/results/${generationId}?variant=${entryVariant}&view=${view}`)}`}>Войти</Link>}<Link to={`/preferences?variant=${entryVariant}`}>Изменить условия</Link></div></section>}
      {phase === 'completed' && !outfits.length && <p className={styles.status}>По вашему запросу пока нет подходящих образов. Попробуйте изменить условия.</p>}
      {outfits.length > 0 && <p className={styles.swipeHint}>{outfits.length} {outfits.length === 1 ? 'образ' : outfits.length < 5 ? 'образа' : 'образов'} · листайте влево и вправо</p>}
      {view === 'A' ? <>
        <div className={styles.collages}>{outfits.map((outfit, outfitIndex) => <article className={styles.outfit} key={outfit.id}>
          <div className={`${styles.board} ${outfit.items.length > 4 ? styles.extendedBoard : ''}`}>{outfit.items.map((product, productIndex) => <button type="button" className={styles.boardItem} key={product.id} aria-label={`Подробнее: образ ${outfitIndex + 1}, товар ${productIndex + 1}`} aria-expanded={selection?.itemId === product.id} aria-controls="product-details" onClick={event => open(outfit, product, event.currentTarget)}><ProductImage product={product} /><span className={styles.dot} /></button>)}</div>
          <h2>{outfitIndex + 1}. {outfit.title}</h2><strong className={styles.price}>{money(outfit.totalPrice)}</strong><p className={styles.outfitDescription}>{outfit.description || MISSING_SOURCE}</p>{save(outfit)}
        </article>)}</div>{chosenOutfit && details(chosenOutfit)}
      </> : <><div className={styles.rows} aria-label="Лента образов">{outfits.map((outfit, outfitIndex) => <section className={styles.row} key={outfit.id}>
        <div className={styles.rowHeading}><h2>{outfitIndex + 1}. {outfit.title}</h2><strong className={styles.price}>{money(outfit.totalPrice)}</strong></div><p className={styles.rowDescription}>{outfit.description || MISSING_SOURCE}</p>
        <div className={styles.products}>{outfit.items.map((product, productIndex) => <article className={styles.productCard} key={product.id} aria-current={selection?.itemId === product.id}>
          <div className={styles.productCardImage}><ProductImage product={product} /></div><Button title="Подробнее" aria-label={`Подробнее: образ ${outfitIndex + 1}, товар ${productIndex + 1}`} size="lg" variant="secondary" block className={styles.detailsButton} onClick={() => { const button = document.querySelector<HTMLButtonElement>(`[aria-label="Подробнее: образ ${outfitIndex + 1}, товар ${productIndex + 1}"]`); if (button) open(outfit, product, button); }} />
        </article>)}</div><div className={styles.rowSave}><div>{save(outfit)}</div></div>{!mobile && details(outfit)}
      </section>)}</div>{mobile && chosenOutfit && details(chosenOutfit)}</>}
      <p className={styles.note}>{phase === 'reference' ? `Источник товаров: ${MISSING_SOURCE}. Изображения из макета показаны только для проверки вёрстки.` : 'Стоимость и наличие товаров уточняйте на странице маркетплейса.'}</p>
    </main>
  </div>;
}
