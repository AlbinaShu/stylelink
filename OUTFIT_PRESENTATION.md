# Формат выдачи образов и избранное

Настройте `backend/.env`, не меняя код:

```env
OUTFIT_RESULTS_LAYOUT=collage
```

| Значение | Формат выдачи |
| --- | --- |
| `collage` (по умолчанию) | Журнальная композиция на белом фоне с интерактивными точками |
| `cards` | Равномерная сетка отдельных вещей с теми же данными и взаимодействиями |
| `ab` | Постоянное распределение пользователей примерно 50/50: A — коллаж, B — сетка |

В обоих форматах используются одинаковые товары и цены из результатов генерации. Нажатие на вещь раскрывает цену, доступные размеры, рекомендацию по размеру/посадке (если она есть) и ссылки на предложения маркетплейсов. Nano Banana 2.1 получает фотографии вещей одним запросом, убирает фон и рекламные надписи и возвращает одну композицию на белом фоне. Фото в деталях товара берётся из каталога маркетплейса.

Избранное хранится в PostgreSQL и связано с аккаунтом. Сохранить образ можно в обоих вариантах, удалить — на странице результатов или в разделе «Избранное». При обновлении страницы сохранение сохраняется.

## Обработка фото через Polza.ai

В персональном архиве настройки Polza.ai уже добавлены в `backend/.env`. При самостоятельной настройке можно использовать `backend/.env.example` и записать ключ в `backend/.env` или в файл, заданный через `STYLELINK_BACKEND_ENV_FILE`.

```env
POLZA_API_KEY=ваш_ключ
OUTFIT_RESULTS_LAYOUT=collage
```

Сервер использует `google/gemini-nano-banana-2.1` с одним результатом в 1K. Один новый коллаж из трёх исходных фото стоит 3 ₽. При поштучной обработке три фото стоили бы 9 ₽. [Тарифы модели](https://polza.ai/models/google/gemini-nano-banana-2.1)

Обработка новых образов начинается после подбора вещей, параллельно с анализом посадки. Для старых образов она начинается при первом открытии. Пока композиция готовится, страница показывает индикатор загрузки. Готовый коллаж сохраняется в PostgreSQL и повторно используется при открытии образа в результатах и «Избранном». При ошибке детали товара можно открыть по названию вещи. В режиме `ab` обработка доступна только группе A.

## Запуск после обновления

Из корневой папки проекта (в CMD или PowerShell):

```cmd
docker compose -f backend/docker-compose.yml -f backend/docker-compose.full.yml up -d --build
```

Миграции PostgreSQL, включая `outfit_collages`, применяются автоматически при запуске backend. После изменения `OUTFIT_RESULTS_LAYOUT` или `POLZA_API_KEY` достаточно пересоздать backend:

```cmd
docker compose -f backend/docker-compose.yml -f backend/docker-compose.full.yml up -d --force-recreate backend
```

## Эксперимент

Новый эксперимент `outfit_presentation_v1` не влияет на существующий `size_shift_v1`. Назначение группы сохраняется в `ab_assignments` и не меняется между устройствами, сеансами и генерациями. В режиме `ab` в `experiment_events` фиксируются `presentation_view` и `outfit_saved` с группой, `generation_id` и форматом; сохранение дополнительно содержит `outfit_id`. Повторный PUT уже сохранённого образа не создаёт дубликат события. Принудительные режимы `collage` и `cards` не включают сбор событий этого эксперимента.

Пример вычисления основной метрики (PostgreSQL): процент уникальных пользователей, увидевших результаты и сохранивших хотя бы один образ из просмотренной генерации.

```sql
WITH views AS (
    SELECT DISTINCT user_id, ab_group, payload->>'generation_id' AS generation_id
    FROM experiment_events
    WHERE experiment_name = 'outfit_presentation_v1'
      AND event_type = 'presentation_view'
), saves AS (
    SELECT DISTINCT user_id, ab_group, payload->>'generation_id' AS generation_id
    FROM experiment_events
    WHERE experiment_name = 'outfit_presentation_v1'
      AND event_type = 'outfit_saved'
)
SELECT v.ab_group,
       COUNT(DISTINCT v.user_id) AS viewed_users,
       COUNT(DISTINCT s.user_id) AS saved_users,
       ROUND(100.0 * COUNT(DISTINCT s.user_id) / COUNT(DISTINCT v.user_id), 2) AS saved_percent
FROM views v LEFT JOIN saves s USING (user_id, ab_group, generation_id)
GROUP BY v.ab_group
ORDER BY v.ab_group;
```
