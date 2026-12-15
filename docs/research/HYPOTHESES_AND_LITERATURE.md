# Исследовательские гипотезы AI StyleLink и обзор литературы

**Версия:** 2.0\
**Формулировки зафиксированы:** 22 ноября 2026 года\
**Статус обновлён:** 15 декабря 2026 года. По H1–H3 проведены технические прогоны. Проверки качества по исходам примерок, поисковой выдаче и полным образам описаны в [текущем статусе](RESEARCH_STATUS.md).

## 1. Исследовательская рамка

AI StyleLink проверяет не отдельные несвязанные модели, а последовательную систему:

```text
описание пользователя
-> структурированные запросы
-> кандидаты нескольких маркетплейсов
-> фильтрация по наличию, бюджету и подходящему размеру
-> ранжирование по релевантности запросу и сочетаемости полного образа
-> итоговый образ с объяснением размера
```

Продуктовая формула вклада: **constraint-aware, evidence-backed, cross-market outfit recommendation** — кросс-маркетплейсный подбор полного образа, который учитывает жёсткие ограничения, персональный категорийный размер и свидетельства из отзывов.

Гипотезы нельзя считать подтверждёнными только потому, что функции реализованы. Для каждой заранее фиксируются baseline, основная метрика, Gold Standard и критерий выигрыша. Неподтверждение гипотезы является допустимым научным результатом.

Термин «люди с нестандартными размерами» в исследовании заменяется на нейтральный термин **пользователи с различающимся категорийным размерным профилем**: например, человеку требуется один размер для верхней и другой размер для нижней группы одежды. Определять тип фигуры (`груша`, `песочные часы` и т. п.) не требуется.

## 2. Сводная таблица

| ID | Гипотеза | Baseline | Основная метрика | Требуемый Gold | Текущий статус |
|---|---|---|---|---|---|
| H1 | Персональная категорийная рекомендация, объединяющая параметры тела, размерную сетку и взвешенные fit-сигналы из отзывов, повышает долю подошедших вещей | Только размерная сетка продавца | Fit Acceptance Rate после примерки | Параметры пользователей, рекомендации и фактические результаты примерок; дополнительно независимые item-level fit-метки | A0/A1/A2 рассчитаны на 16 синтетических парах после проверки применимости отзывов. Нужны данные примерок. |
| H2 | Структурированные запросы по категориям, стилю, ситуации и ограничениям повышают релевантность найденных товаров | Текущий неструктурированный запрос | NDCG@5 | Слепые человеческие оценки релевантности кандидатов | Проведены технические прогоны генерации. Нужна оценка выдачи. |
| H3 | Общий пул нескольких маркетплейсов и outfit-level reranking повышают качество итоговых образов | Сильнейший single-market baseline с текущим reranking | Full Outfit Success Rate и человеческая оценка образа | Оценки релевантности товаров и слепые парные оценки полных образов | Проведён технический тест ранжирования на фиксированном пуле WB. Нужны слепые оценки и сравнение площадок. |

## 3. H1 — персональная рекомендация размера на основе отзывов

### 3.1. Формулировка

> Для пользователей, которым требуются разные размеры в верхней и нижней группах одежды, категорийная рекомендация размера, объединяющая параметры тела, размерную сетку товара и взвешенную агрегацию fit-сигналов из отзывов, повышает долю подошедших после примерки вещей по сравнению с рекомендацией только по размерной сетке продавца.

Нулевая гипотеза H1₀: объединённая рекомендация не повышает Fit Acceptance Rate относительно size-chart-only baseline.

### 3.2. Почему внутри H1 нужны два эксперимента

H1 объединяет прежние гипотезы об агрегации отзывов и персональном размере в один продуктовый результат. Однако компоненты необходимо проверять раздельно, иначе при выигрыше будет непонятно, что помогло.

**Эксперимент H1a — качество fit-сигнала товара.**

- Единица оценки: товар.
- Baseline: равные веса принятых review-level прогнозов.
- Эксперимент: вес зависит от заранее определённой надёжности fit-свидетельства.
- Основная метрика: item-level Error Rate при одинаковом Coverage.
- Дополнительные метрики: Macro-F1, Risk@Coverage, доля `abstain`.
- Gold: независимая экспертная метка `true_to_size / runs_small / runs_large / недостаточно свидетельств` на новых товарах.

**Эксперимент H1b — персональное решение о размере.**

- Целевая группа: пользователи, у которых рекомендованный или обычно покупаемый размер верха и низа различается минимум на один шаг.
- Baseline: размер по таблице продавца и измерениям пользователя.
- Эксперимент: baseline плюс замороженный item-level fit verdict, confidence и возможность `abstain`.
- Основной outcome: `fit_accept` после фактической примерки — вещь подходит без замены на соседний размер.
- Основная метрика: Fit Acceptance Rate.
- Дополнительные метрики: абсолютная ошибка размера, Coverage, доля `abstain`, субъективная уверенность пользователя.

Минимальный категорийный профиль: рост, обхват груди, талии и бёдер, предпочтительная посадка и привычные размеры отдельно для групп одежды. Результат должен быть `recommended seller size` или `abstain`, а не универсальный S/M/L без привязки к таблице конкретного товара.

### 3.3. Протокол и критерий подтверждения

1. На development-части определить evidence score, веса и пороги `abstain`.
2. Заморозить review-классификатор, схему агрегации и size decision layer.
3. На закрытом item-level test сравнить equal-weight и weighted при одном Coverage.
4. Затем провести парное или рандомизированное сравнение size-chart-only и combined recommendation на реальных примерках.
5. Публиковать качество вместе с Coverage: система не должна улучшать точность только за счёт отказа от большинства решений.

H1a подтверждается, если 95% парный bootstrap-интервал для `ErrorRate_weighted - ErrorRate_equal` лежит ниже нуля при заранее фиксированном Coverage. H1 в целом подтверждается, если разность `FitAcceptance_combined - FitAcceptance_chart_only` положительна и её 95% интервал не включает ноль без недопустимого падения Coverage.

Общую информативность отзыва нельзя автоматически считать надёжностью направления размера. Фраза «на рост 180 см короткое» полезна о длине, но сама по себе не доказывает `runs_small`.

### 3.4. Литература

**Chatterjee et al. (2022).** *Incorporating Customer Reviews in Size and Fit Recommendation Systems for Fashion E-Commerce*. [arXiv:2208.06261](https://arxiv.org/abs/2208.06261). Авторы объединяют признаки покупателя, товара и отзывов для прогноза `small / fit / large`; это ближайший published baseline для формулы «пользователь + товар + отзывы». Работа не проверяет evidence-aware weighting на независимом item-level Gold.

**Sheikh et al. (2019).** *A Deep Learning System for Predicting Size and Fit in Fashion E-Commerce*. [DOI](https://doi.org/10.1145/3298689.3347006). Работа подтверждает необходимость совместного учёта customer/item attributes и истории взаимодействий, но отдельно не исследует верхний/нижний профиль и review-derived correction.

**Dogan et al. (2026).** *Auditing LLM Pseudo-Label Distillation for Review Informativeness at E-Commerce Scale*. [arXiv:2611.13797](https://arxiv.org/abs/2611.13797). Препринт показывает, почему псевдометки полезности необходимо отдельно проверять на человеческом аудите. Его цель — общая информативность, а не fit-направление.

### 3.5. Текущий статус

Pilot на 40 WB-товарах показал совпадение equal и weighted в 37 случаях. Weighted изменил три решения, увеличил `abstain` с 23 до 24 и снизил средний confidence с `0.583` до `0.565`. Это подтверждает чувствительность решения к весам, но без item-level истины не доказывает улучшение. Замороженная B2 решает review-level задачу; end-to-end decision layer с размерной таблицей и параметрами пользователя ещё предстоит реализовать и проверить.

## 4. H2 — структурированное формирование поисковых запросов

### 4.1. Формулировка

> Преобразование пользовательского описания образа в структурированные запросы по категориям, стилю, ситуации и ограничениям повышает релевантность найденных товаров по сравнению с поиском по текущему неструктурированному запросу при одинаковом числе кандидатов.

Нулевая гипотеза H2₀: structured query generation не повышает NDCG@5 относительно текущего prompt.

### 4.2. Эксперимент

Структурированный выход содержит роль и категорию каждой вещи, ситуацию, стиль, силуэт, цвет, сезонность, материал при наличии требования, ценовой диапазон, отрицательные ограничения и отдельный поисковый запрос для каждого компонента образа.

- Baseline: текущий prompt и текущая поисковая строка.
- Эксперимент: фиксированный prompt с JSON-схемой структурированного выхода.
- Контроль: одинаковые площадка, регион, временное окно, сортировка, бюджет и количество кандидатов.
- Gold: слепая человеческая релевантность `0/1/2` для каждого кандидата.
- Основная метрика: NDCG@5.
- Дополнительные: Precision@5, Success@5 и доля ошибок категории.

Для воспроизводимости сохраняются raw snapshot, запрос, timestamp, регион, сортировка и top-N карточек. Критерий подтверждения: 95% bootstrap-интервал для парной разности `NDCG@5_structured - NDCG@5_baseline` по сценариям лежит выше нуля.

### 4.3. Литература

**Guo et al. (2025).** *Learning to Rewrite Negation Queries in Product Search*. [ACL Anthology](https://aclanthology.org/2025.coling-industry.49/). Работа показывает, что отдельный query-rewriting слой улучшает товарный поиск для запросов с отрицаниями.

**Ye et al. (2025).** *ProductAgent: Benchmarking Conversational Product Search Agent with Asking Clarification Questions*. [DOI](https://doi.org/10.18653/v1/2025.emnlp-industry.25). Структурированная память и уточнение атрибутов поддерживают декомпозицию размытого запроса, хотя исследование использует симулированных пользователей.

## 5. H3 — кросс-маркетплейсный подбор и outfit-level reranking

### 5.1. Формулировка

> Объединение кандидатов из нескольких маркетплейсов с единым ранжированием по соответствию запросу и сочетаемости полного комплекта повышает качество итоговых образов по сравнению с лучшим single-market baseline при одинаковом числе кандидатов, бюджете и размерных ограничениях.

Нулевая гипотеза H3₀: multi-market candidate pool и outfit-level reranking не повышают качество итогового образа относительно сильнейшего single-market baseline.

### 5.2. Архитектура и границы утверждений

FashionCLIP используется как baseline для **соответствия отдельной вещи текстовому запросу**. Его cosine similarity нельзя без отдельной проверки называть сочетаемостью вещей.

Рекомендуемый pipeline:

1. получить одинаковый candidate budget с каждой площадки и нормализовать карточки;
2. удалить дубликаты, проверить наличие, город доставки, бюджет и допустимые размеры;
3. оценить item–query relevance через FashionCLIP или сопоставимый fashion vision-language encoder;
4. оценить полный набор отдельным outfit-level модулем — lightweight attention/Set Transformer над замороженными item embeddings с category tokens;
5. выбрать комплект constrained optimizer, не позволяя высокому visual score компенсировать отсутствие размера или превышение бюджета;
6. при низкой уверенности вернуть `abstain` или запросить уточнение.

Практичный дипломный вариант — не дообучать большой vision encoder с нуля, а заморозить FashionCLIP embeddings и обучить небольшой outfit-level head. Публичные Polyvore outfit-наборы можно использовать для pretraining, а перенос на российские маркетплейсы проверять на небольшом человеческом аудите целых образов.

### 5.3. Эксперимент и метрики

Чтобы не смешать два эффекта, проводится факторное сравнение:

| Candidate pool | Reranker |
|---|---|
| лучший single-market | текущий FashionCLIP/эвристика |
| multi-market | текущий FashionCLIP/эвристика |
| лучший single-market | outfit-level reranker |
| multi-market | outfit-level reranker |

Во всех вариантах одинаковы число кандидатов, структурированный запрос H2, общий бюджет, регион и size gate H1. Single-market baseline выбирается на development и замораживается до test.

- Основная продуктовая метрика: **Full Outfit Success Rate** — доля сценариев, где полный образ удовлетворяет категории, бюджету, доступности и размерным ограничениям и проходит минимальный порог человеческой оценки.
- Основная ML-оценка: слепое парное предпочтение полного образа или средняя outfit compatibility по фиксированной шкале.
- Дополнительные: NDCG@5 для item relevance, size/budget compliance, Coverage, diversity по брендам и площадкам, latency и стоимость API.

Критерий подтверждения: paired bootstrap confidence interval разницы относительно сильнейшего single-market baseline лежит выше нуля, а соблюдение жёстких ограничений не ухудшается.

### 5.4. Литература

**Chia et al. (2022), FashionCLIP.** *Contrastive Language and Vision Learning of General Fashion Concepts*. [Scientific Reports](https://doi.org/10.1038/s41598-022-23052-9). Обосновывает fashion-specific text–image retrieval, но не доказывает compatibility полного образа.

**Sarkar et al. (2023), OutfitTransformer.** *Learning Outfit Representations for Fashion Recommendation*. [WACV](https://openaccess.thecvf.com/content/WACV2023/html/Sarkar_OutfitTransformer_Learning_Outfit_Representations_for_Fashion_Recommendation_WACV_2023_paper.html). Self-attention формирует представление полного набора и решает outfit compatibility и fill-in-the-blank; это ближайшая архитектурная основа compatibility-reranker.

**Jang et al. (2024), CLIP4Outfit.** *Lost Your Style? Navigating With Semantic-Level Approach for Text-To-Outfit Retrieval*. [WACV](https://openaccess.thecvf.com/content/WACV2024/html/Jang_Lost_Your_Style_Navigating_With_Semantic-Level_Approach_for_Text-To-Outfit_Retrieval_WACV_2024_paper.html). Моделирует уровни item, style и outfit и особенно релевантна запросам, описывающим ситуацию или впечатление.

**Bonab et al. (2021).** *Cross-Market Product Recommendation*. [DOI](https://doi.org/10.1145/3459637.3482493). Поддерживает идею cross-market ranking, хотя исследует перенос между рынками, а не live-объединение разных российских площадок.

## 6. Порядок реализации и проверки

1. **H2:** заморозить сценарии и сравнить current vs structured query на одном snapshot-каталоге.
2. **H1a:** на независимом item-level Gold выбрать способ агрегации при matched Coverage.
3. **H1b:** реализовать size decision layer и провести аудит реальных примерок целевой группы.
4. **H3:** после заморозки query protocol и size gate сравнить candidate pool и reranker факторно.

Для H2 и H3 можно переиспользовать пользовательские сценарии и item relevance labels, но H3 дополнительно требует оценки **целых образов**. Нельзя выбирать prompt, marketplace pool и outfit model на одном и том же закрытом test.

## 7. Что является вкладом AI StyleLink

| Компонент | Поддержано литературой | Что проверяет AI StyleLink |
|---|---|---|
| Персональный размер | Признаки пользователя, товара и отзывы полезны для size-and-fit prediction | Улучшает ли категорийный профиль + размерная сетка + evidence-aware review signal реальные примерки |
| Query planning | Query rewriting и уточнение атрибутов способны улучшать retrieval | Улучшает ли structured prompt русскоязычный поиск образов на выбранных маркетплейсах |
| Multi-market outfit selection | FashionCLIP полезен для text–image retrieval; outfit-модели учитывают связи между вещами | Даёт ли объединение live-каталогов и отдельный outfit score лучший полный образ при тех же ограничениях |

Новизна не в самом применении FashionCLIP или парсинге двух площадок. Она в проверяемой комбинации: **категорийный размерный профиль + свидетельства из отзывов + hard-constraint filtering + multi-market candidate pool + outfit-level scoring**, с раздельными абляциями и честным human audit.

## 8. Библиографический список

1. Bonab, H., Aliannejadi, M., Vardasbi, A., Kanoulas, E., & Allan, J. (2021). Cross-Market Product Recommendation. *CIKM 2021*. https://doi.org/10.1145/3459637.3482493
2. Chatterjee, O., Ram Tej, J., & Dasaraju, N. V. (2022). Incorporating Customer Reviews in Size and Fit Recommendation Systems for Fashion E-Commerce. *SIGIR eCom 2022*. https://arxiv.org/abs/2208.06261
3. Chia, P. J., Attanasio, G., Bianchi, F., Terragni, S., Magalhães, A. R., Gonçalves, D., Greco, C., & Tagliabue, J. (2022). Contrastive Language and Vision Learning of General Fashion Concepts. *Scientific Reports, 12*, 18958. https://doi.org/10.1038/s41598-022-23052-9
4. Dogan, M. E., Er, C., Kulunk, A., Eseoglu, M. F., & Sahin, H. B. (2026). Auditing LLM Pseudo-Label Distillation for Review Informativeness at E-Commerce Scale. *arXiv:2611.13797v1*. https://arxiv.org/abs/2611.13797
5. Guo, M., Al-Darabsah, M., Teo, C. H., May, J., Agarwal, T., & Bhagat, R. (2025). Learning to Rewrite Negation Queries in Product Search. *COLING 2025 Industry Track*. https://aclanthology.org/2025.coling-industry.49/
6. Sheikh, A.-S., Guigourès, R., Koriagin, E., Ho, Y. K., Shirvany, R., Vollgraf, R., & Bergmann, U. (2019). A Deep Learning System for Predicting Size and Fit in Fashion E-Commerce. *ACM RecSys 2019*. https://doi.org/10.1145/3298689.3347006
7. Ye, J., Jiang, Y., Wang, X., Li, Y., Li, Y., Zheng, H.-T., Xie, P., & Huang, F. (2025). ProductAgent: Benchmarking Conversational Product Search Agent with Asking Clarification Questions. *EMNLP 2025 Industry Track*. https://doi.org/10.18653/v1/2025.emnlp-industry.25
8. Sarkar, R., Bodla, N., Vasileva, M. I., Lin, Y.-L., Beniwal, A., Lu, A., & Medioni, G. (2023). OutfitTransformer: Learning Outfit Representations for Fashion Recommendation. *WACV 2023*. https://openaccess.thecvf.com/content/WACV2023/html/Sarkar_OutfitTransformer_Learning_Outfit_Representations_for_Fashion_Recommendation_WACV_2023_paper.html
9. Jang, J., Hwang, E., & Park, S.-H. (2024). Lost Your Style? Navigating With Semantic-Level Approach for Text-To-Outfit Retrieval. *WACV 2024*. https://openaccess.thecvf.com/content/WACV2024/html/Jang_Lost_Your_Style_Navigating_With_Semantic-Level_Approach_for_Text-To-Outfit_Retrieval_WACV_2024_paper.html
