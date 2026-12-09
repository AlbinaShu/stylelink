import {
    Alert,
    Empty,
    Spin,
} from 'antd';
import {
    useEffect,
    useState,
} from 'react';
import {
    Navigate,
    useParams,
} from 'react-router-dom';

import {
    getGeneration,
    getGenerationOutfits,
} from '../../features/outfit-generation/api/generation.api';
import type {
    IGeneration,
    IOutfit,
} from '../../features/outfit-generation/types';
import GenerationFeedback from '../../features/feedback/components/GenerationFeedback/GenerationFeedback';
import GenerationResults from '../../features/outfit-generation/components/GenerationResults/GenerationResults';
import { getFavoriteIds, getPresentation, recordPresentationView, type IPresentation } from '../../features/outfit-generation/api/presentation.api';
import AppBottomNav from '../../shared/ui/AppBottomNav/AppBottomNav';
import AppHeader from '../../shared/ui/AppHeader/AppHeader';
import { useLanguage } from '../../shared/i18n/LanguageContext';
import { useVisibleOnce } from '../../shared/hooks/useVisibleOnce';

import styles from './GenerationResultsPage.module.css';

function GenerationResultsPage() {
    const { t } = useLanguage();
    const { generationId } = useParams<{
        generationId: string;
    }>();

    const [outfits, setOutfits] = useState<IOutfit[]>([]);
    const [generation, setGeneration] = useState<IGeneration | null>(null);
    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [presentation, setPresentation] = useState<IPresentation | null>(null);
    const [favoriteIds, setFavoriteIds] = useState<Set<string>>(new Set());
    const [retry, setRetry] = useState(0);

    const count = outfits.length;
    const mod10 = count % 10;
    const mod100 = count % 100;
    const readyTitle = mod10 === 1 && mod100 !== 11
        ? t('{count} образ готов', { count })
        : mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)
            ? t('{count} образа готово', { count })
            : t('{count} образов готово', { count });
    const resultsTitle = mod10 === 1 && mod100 !== 11
        ? t('{count} образ под ваш запрос', { count })
        : mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)
            ? t('{count} образа под ваш запрос', { count })
            : t('{count} образов под ваш запрос', { count });

    const resultsViewRef = useVisibleOnce<HTMLDivElement>(generationId ?? '', () => {
        if (generationId && presentation?.experiment) void recordPresentationView(generationId).catch(() => undefined);
    });

    const marketplaces = Array.from(new Set(outfits.flatMap(outfit => outfit.items.map(item => item.marketplace))));
    const marketplaceLabel = (marketplace: string) => marketplace === 'wildberries' ? 'Wildberries'
        : marketplace === 'yandex_market' ? t('Яндекс Маркет') : marketplace === 'ozon' ? 'Ozon' : marketplace;

    useEffect(() => {
        if (!generationId) {
            return;
        }

        let cancelled = false;

        const loadOutfits = async () => {
            try {
                setIsLoading(true);
                setError(null);

                const [data, generationData, presentationData, savedIds] = await Promise.all([
                    getGenerationOutfits(generationId),
                    getGeneration(generationId),
                    getPresentation(),
                    getFavoriteIds(),
                ]);

                if (cancelled) {
                    return;
                }

                setOutfits(data);
                setGeneration(generationData);
                setPresentation(presentationData);
                setFavoriteIds(new Set(savedIds));

            } catch {
                if (cancelled) {
                    return;
                }

                setError(
                    'Не удалось загрузить результаты подбора.',
                );
            } finally {
                if (!cancelled) {
                    setIsLoading(false);
                }
            }
        };

        void loadOutfits();

        return () => {
            cancelled = true;
        };
    }, [generationId, retry]);

    if (!generationId) {
        return (
            <Navigate
                to="/outfit-generation"
                replace
            />
        );
    }

    return (
        <div className={styles.page}>
            <AppHeader
                title={
                    isLoading
                        ? t('Результаты подбора')
                        : generation?.city
                            ? `${readyTitle} · ${generation.city}`
                            : readyTitle
                }
                showBack
                wide
            />

            <main className={styles.content}>
                {isLoading && (
                    <div className={styles.state}>
                        <Spin size="large" />
                    </div>
                )}

                {!isLoading && error && (
                    <Alert
                        type="error"
                        showIcon
                        message={t(error)}
                        action={<button type="button" className={styles.retry} onClick={() => setRetry(value => value + 1)}>{t('Повторить')}</button>}
                    />
                )}

                {!isLoading &&
                    !error &&
                    outfits.length === 0 && (
                        <Empty
                            description={t('Подходящих образов не найдено')}
                        />
                    )}

                {!isLoading &&
                    !error &&
                    outfits.length > 0 && presentation && (
                        <GenerationFeedback key={generationId} generationId={generationId}>
                            <div className={styles.intro} ref={resultsViewRef}>
                                <span className={styles.step}>{t('Шаг 3/3. Ваша подборка')}</span>
                                <h1>{resultsTitle}</h1>
                                <p>{t('Нажмите на вещь, чтобы узнать цену, размер и рекомендации ИИ.')}</p>
                                <div className={styles.chips}>
                                    {generation?.budget != null && <span>{t('До {budget} ₽', { budget: Math.round(generation.budget).toLocaleString('ru-RU') })}</span>}
                                    {generation?.height != null && <span>{t('{height} см', { height: generation.height })}</span>}
                                    {generation?.city && <span>{generation.city}</span>}
                                    {marketplaces.map(marketplace => <span key={marketplace}>{marketplaceLabel(marketplace)}</span>)}
                                </div>
                            </div>
                            <GenerationResults
                                entries={outfits.map(outfit => ({ outfit, shoeSize: generation?.shoe_size ?? null }))}
                                layout={presentation.layout}
                                favoriteIds={favoriteIds}
                                onFavoriteChange={(id, saved) => setFavoriteIds(previous => {
                                    const next = new Set(previous);
                                    if (saved) next.add(id); else next.delete(id);
                                    return next;
                                })}
                            />
                        </GenerationFeedback>
                    )}
            </main>

            <AppBottomNav />
        </div>
    );
}

export default GenerationResultsPage;
