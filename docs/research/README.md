# Исследование ML-рекомендации размера

Исходный benchmark B2 зафиксирован 24 октября 2026 года. С 25 октября замороженная B2 интегрирована в код локального ML API и выбрана backend по умолчанию; для фактического переключения запущенного сайта нужна пересборка контейнера. Продуктовая интеграция не изменяет зафиксированные экспериментальные метрики.

22 ноября 2026 года зафиксирован перспективный план из трёх проверяемых ML-гипотез. Прежние гипотезы об агрегации fit-сигналов и персональном размере объединены в H1, но внутри неё сохраняются отдельные component experiments. H2 проверяет structured query generation, H3 — multi-market candidate pool и отдельный outfit-level reranking. End-to-end H1, H2 и H3 пока являются планом, а не полученными результатами.

## Декабрьские эксперименты

Полное дообучение RuBERT, внешний аудит и технические прогоны H2 и H3 описаны в [актуальном статусе](PROJECT_STATUS.md).

## Что завершено

- Собран Gold Standard `review_level_dataset_v1_1`: 1 200 отзывов из 40 товарных групп.
- Заморожены пять сбалансированных folds по `item_group_id`; одна товарная группа не попадает одновременно в train и validation.
- В едином протоколе сравнены B0, B1, B2, frozen ruBERT и frozen DistilRuBERT.
- Выбрана B2: TF-IDF + Logistic Regression. Заморожен порог `confidence/abstain = 0.60`.
- После выбора модель один раз проверена на 300 размеченных отзывах Яндекс Маркета.
- Проведён exploratory item-level pilot equal-weight против informativeness-weighted на 40 товарах.

## Основные результаты

| Проверка | Signal F1 | Direction Macro-F1 | 4-class Macro-F1 | Accuracy |
|---|---:|---:|---:|---:|
| WB, 5-fold OOF, B2 | 0.822 | 0.754 | 0.702 | 0.694 |
| Яндекс Маркет, 300 отзывов | 0.837 | 0.756 | 0.746 | 0.830 |

При пороге `0.60` на WB coverage равен `0.530`, а accuracy на принятых прогнозах — `0.835`. На Яндекс Маркете coverage равен `0.507`.

В item-level pilot методы совпали для 37 из 40 товаров. Weighted aggregation изменила три решения, но победитель не выбран: независимого item-level Gold Standard пока нет.

## Что результаты не доказывают

- В октябрьском benchmark использовались замороженные CLS-признаки. Полное дообучение RuBERT выполнено отдельно в декабре.
- Яндекс-набор размечен одним исследователем и включает только шесть карточек; это проверка переноса, а не репрезентативная оценка всего маркетплейса.
- Informativeness — производная служебная метка; её использование в весах пока является гипотезой.
- Персональная рекомендация S/M/L не проверялась: для неё нужны параметры пользователя и размерная сетка.

## Навигация

- [RESEARCH_STATUS.md](RESEARCH_STATUS.md) — статус, выводы и следующий этап.
- [HYPOTHESES_AND_LITERATURE.md](HYPOTHESES_AND_LITERATURE.md) — три ML-гипотезы, component ablations, критерии проверки и обзор наиболее релевантной литературы.
- [DATASET_GUIDE.md](DATASET_GUIDE.md) — версии данных и правила использования.
- [MODEL_NOTES.md](MODEL_NOTES.md) — модели, метрики и интерпретация.
- [ML_REQUIREMENTS.md](ML_REQUIREMENTS.md) — контракт исследовательского и продуктового ML.
- [METHODOLOGICAL_DECISIONS.md](METHODOLOGICAL_DECISIONS.md) — принятые методологические решения.
- [RELATED_WORK.md](RELATED_WORK.md) — близкие исследования: классификация отзывов у Baier (2019) и их агрегация в работе Flipkart (2022).
- [ADJUDICATION_METHOD_V1.md](ADJUDICATION_METHOD_V1.md) — происхождение итоговых review-level меток.
- [`../../research/README.md`](../../research/README.md) — структура артефактов и команды воспроизведения.

Подробные численные отчёты являются источником истины: [`../../research/outputs/benchmarks/review_level/2026-10-24/`](../../research/outputs/benchmarks/review_level/2026-10-24/), [`../../research/outputs/external_audit/2026-10-24/`](../../research/outputs/external_audit/2026-10-24/) и [`../../research/outputs/item_level_pilot/2026-10-24/`](../../research/outputs/item_level_pilot/2026-10-24/).
