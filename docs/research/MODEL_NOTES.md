# Модели и гипотезы

## Исследовательская постановка

Количественно проверяется качество определения посадки по отдельному отзыву. Дополнительно, в exploratory-режиме, проверяется, меняет ли бинарное взвешивание отзывов по информативности итог товара относительно equal-weight aggregation.

Преимущество weighted aggregation по item-level accuracy сейчас не заявляется: независимого item-level Gold Standard нет.

Перспективный план, актуализированный 22 ноября 2026 года, включает три ML-гипотезы: H1 о персональной категорийной рекомендации размера на основе параметров тела, таблицы товара и взвешенных fit-сигналов; H2 о structured query generation; H3 о multi-market candidate pool и outfit-level reranking. Внутри H1 item-level aggregation и end-to-end размер проверяются отдельно. FashionCLIP в H3 является baseline для релевантности вещи запросу, а не доказанной моделью сочетаемости. Baseline, метрики, критерии выигрыша и литература зафиксированы в [HYPOTHESES_AND_LITERATURE.md](HYPOTHESES_AND_LITERATURE.md). Все три end-to-end гипотезы ещё не подтверждены текущим benchmark.

## Связь с близкой работой

Основной близкий аналог review-level постановки — Baier (2019), *Analyzing Customer Feedback for Product Fit Prediction*. В работе текст классифицируется на `fit/small/large`, а TF-IDF + линейный классификатор сравнивается с GloVe, ULMFit и BERT. Baier отдельно указывает, что для обычных отзывов необходим четвёртый класс без информации о размере; в AI StyleLink эту роль выполняет `no_signal`.

Baier использовал англоязычные датасеты с готовыми структурированными fit-метками и fine-tuning трансформеров. Поэтому его результаты нельзя напрямую сравнивать с русскоязычным Gold Standard AI StyleLink и frozen ruBERT/DistilRuBERT. Подробный разбор и библиографическая запись находятся в [RELATED_WORK.md](RELATED_WORK.md).

## Review-level задача

Модель предсказывает один из четырёх классов:

- `no_signal`;
- `true_to_size`;
- `runs_small`;
- `runs_large`.

Оценка разделена на три блока:

1. Signal F1 для `signal/no_signal`.
2. Direction Macro-F1 для трёх направлений на строках с Gold-сигналом; пропуск сигнала считается ошибкой.
3. 4-class Macro-F1 как вторичная сводная метрика.

## Сравнённые модели

- B0: всегда `no_signal`;
- B1: словарные правила;
- B2: word/char TF-IDF + class-balanced Logistic Regression;
- frozen ruBERT CLS + Logistic Regression;
- frozen DistilRuBERT CLS + Logistic Regression.

Все модели оценены на одинаковых пяти frozen group folds. Full fine-tuning трансформеров не проводился.

B2 выбрана по Direction Macro-F1 `0.754`; она также компактнее и быстрее transformer-вариантов. Полная таблица находится в [RESEARCH_STATUS.md](RESEARCH_STATUS.md).

## Confidence и abstain

Для B2 заморожена единая граница `0.60`:

- `confidence >= 0.60` — прогноз принимается;
- `confidence < 0.60` — `abstain`.

Порог выбран до внешнего аудита и не перенастраивался на Яндекс Маркете. Confidence нельзя трактовать как гарантированную вероятность корректности вне проверенного корпуса.

## Informativeness

Для агрегации используется бинарная служебная цель:

- `high` → вес `2`;
- `low` или `medium` → `not_high`, вес `1`.

Классификатор дал F1 для `high = 0.526`, Macro-F1 `0.689`, PR AUC `0.511`. Этого достаточно только для exploratory pilot, не для утверждения о production-качестве весов.

## Item-level aggregation

Обе стратегии получают одинаковые review-level прогнозы B2.

- Equal-weight: каждый принятый отзыв имеет вес `1`.
- Weighted: `high = 2`, `not_high = 1`.

В pilot на 40 товарах verdict совпал в 37 случаях. Weighted-вариант дал 24 abstain против 23 и средний confidence `0.565` против `0.583`. Без item-level Gold это показывает чувствительность результата к весам, но не улучшение качества.

## Связь с продуктом

В код локального ML API встроена замороженная B2 и выбрана по умолчанию, а zero-shot MiniLM сохранён как fallback; детали переключения находятся в [`../../ml/`](../../ml/README.md). Для применения изменений на запущенном сайте требуется пересборка ML-контейнера. Fit shift сам по себе не даёт персональный S/M/L: нужны параметры пользователя и размерная сетка товара.

Для следующего слоя продукта рекомендуется разделять:

- **hard constraints:** наличие, город доставки, бюджет, допустимый seller size и минимальная уверенность fit-сигнала;
- **item relevance:** FashionCLIP или сопоставимый fashion vision-language encoder;
- **outfit compatibility:** отдельный lightweight attention/Set Transformer над замороженными embeddings, проверяемый на человеческих оценках полных образов;
- **constrained selection:** выбор комплекта, при котором высокий visual score не может компенсировать отсутствие размера или превышение бюджета.

## Полное дообучение RuBERT

Сравнение с B2 на пяти фолдах Wildberries и замороженном аудите Яндекс Маркета сохранено в [отчёте от 8 декабря](../../research/outputs/experiments/h1/rubert_mps_20261208_checkpointing/RESULTS.md).
