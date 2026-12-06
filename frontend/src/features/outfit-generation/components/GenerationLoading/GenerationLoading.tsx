import { useEffect, useRef, useState } from 'react';
import { getGeneration } from '../../api/generation.api';
import GenerationWaiting from '../../../../shared/ui/GenerationWaiting/GenerationWaiting';

interface IGenerationLoadingProps {
    generationId: string;
    onCompleted: () => void;
    onFailed: () => void;
    onCancel: () => void;
}

const ACTIVE_STATUSES = new Set([
    'created', 'generating_queries', 'searching_products',
    'forming_outfits', 'collecting_fit_data', 'predicting_fit',
]);

export default function GenerationLoading({ generationId, onCompleted, onFailed }: IGenerationLoadingProps) {
    const [isPollingError, setIsPollingError] = useState(false);
    const onCompletedRef = useRef(onCompleted);
    const onFailedRef = useRef(onFailed);
    useEffect(() => { onCompletedRef.current = onCompleted; }, [onCompleted]);
    useEffect(() => { onFailedRef.current = onFailed; }, [onFailed]);

    useEffect(() => {
        let timer: number | undefined;
        let cancelled = false;
        const controller = new AbortController();
        setIsPollingError(false);
        const poll = async () => {
            try {
                const generation = await getGeneration(generationId, controller.signal);
                if (cancelled) return;
                setIsPollingError(false);
                if (generation.status === 'completed') {
                    onCompletedRef.current();
                    return;
                }
                if (generation.status === 'failed' || !ACTIVE_STATUSES.has(generation.status)) {
                    onFailedRef.current();
                    return;
                }
            } catch {
                if (cancelled) return;
                setIsPollingError(true);
            }
            if (!cancelled) timer = window.setTimeout(poll, 2500);
        };
        void poll();
        return () => {
            cancelled = true;
            controller.abort();
            window.clearTimeout(timer);
        };
    }, [generationId]);

    return <GenerationWaiting>
        {isPollingError && <p role="status">Восстанавливаем соединение...</p>}
    </GenerationWaiting>;
}
