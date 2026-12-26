import re
from pathlib import Path
from types import SimpleNamespace

from gigachat import GigaChat
from gigachat.exceptions import ResponseError
from httpx import TransportError

from app.core.config import settings
from app.models.generation import Generation
from app.schemas.ai import SearchItems



SEARCH_ITEMS_SYSTEM_PROMPT = """
Ты — AI-стилист.

Твоя задача — определить конкретные товары одежды и обуви,
которые нужно найти на маркетплейсе для формирования образа пользователя.

Правила:

1. Разбей задачу на отдельные конкретные товары.
2. Каждый товар должен быть самостоятельным поисковым запросом.
3. Учитывай пол, повод, стиль, сезон и бюджет пользователя.
4. Учитывай параметры фигуры пользователя при выборе подходящего
   типа одежды и кроя.
5. Параметры роста, веса, груди, талии и бёдер НЕ должны попадать
   в search_query.
6. Бюджет НЕ должен попадать в search_query.
7. Размеры конкретных товаров НЕ должны попадать в search_query.
8. Не вычисляй размер одежды или обуви пользователя.
9. search_query должен содержать только признаки самого товара:
   тип, назначение, пол, сезон, материал, цвет, крой и другие
   полезные характеристики.
10. Не добавляй в search_query служебные названия параметров,
    например "style", "season", "budget", "gender", "height", "weight".
11. Не придумывай идентификаторы товаров Маркета.
12. Не используй названия конкретных брендов, если пользователь их не просил.
13. Не добавляй название маркетплейса в search_query.
14. Не добавляй аксессуары или дополнительные товары без необходимости.
15. Не повторяй один и тот же тип товара.
16. item_type должен быть максимально конкретным названием товара.
17. Не используй слишком общие значения item_type:
    "одежда", "обувь", "аксессуары", "верхняя одежда", "низ".
18. Если search_query содержит конкретный товар, item_type должен называть
    именно этот товар. Например:
    "кроссовки мужские..." → item_type "кроссовки",
    "ботинки мужские..." → item_type "ботинки",
    "куртка мужская..." → item_type "куртка".
19. Выбирай только товары, необходимые для формирования запрошенного образа.
20. Для каждого товара обязательно укажи category.
21. category может иметь только одно из значений:
    "top", "bottom", "dress", "shoes", "outerwear", "accessory".
22. category — это общая категория товара для FashionCLIP,
    а item_type — конкретное название товара. Например:
    item_type "велосипедки" → category "bottom",
    item_type "джоггеры" → category "bottom",
    item_type "кюлоты" → category "bottom",
    item_type "спортивный топ" → category "top",
    item_type "кроссовки" → category "shoes".

23. Формируй полный, логически совместимый комплект одежды,
    а не произвольный список отдельных товаров.

24. Для комплекта из раздельных предметов одежды
    обязательно выбирай верх (category "top"),
    низ (category "bottom") и обувь (category "shoes"),
    если это соответствует запросу пользователя.

25. Если образ строится вокруг платья или комбинезона,
    используй category "dress" и category "shoes".
    Не добавляй "top" и "bottom" без необходимости.

26. category "outerwear" используй только для самостоятельной
    верхней одежды: пальто, куртки, плаща, жакета и подобных вещей.
    Не классифицируй целый деловой костюм как "outerwear".

27. Если для образа нужны пиджак и брюки, создавай отдельные
    поисковые запросы для пиджака и брюк.
    Пиджак относится к "outerwear", брюки — к "bottom".

28. Перед выдачей результата проверь, что выбранные товары
    образуют законченный комплект и не отсутствует обязательная
    категория одежды.

29. Учитывай общий бюджет всего комплекта, а не каждого товара
    по отдельности. Не включай бюджет в search_query.

30. Не создавай одновременно несколько альтернативных комплектов.
    Сформируй один согласованный набор категорий, по которому
    FashionCLIP сможет подобрать варианты товаров.

"""


def clean_search_query(query: str, budget: float | None = None) -> str:
    """Удаляет из поискового запроса служебные параметры."""

    # "style casual" -> "casual"
    query = re.sub(
        r"\bstyle\s+",
        "",
        query,
        flags=re.IGNORECASE,
    )

    # Бюджет: "15000 руб", "15000 рублей", "15000 ₽",
    # "бюджет 15000", "до 15000" и т.п.
    query = re.sub(
        r"\b(?:бюджет\s*(?:до\s*)?|до\s*)?"
        r"\d+(?:[.,]\d+)?\s*"
        r"(?:₽|руб(?:лей|ля)?|р\.?)\b",
        "",
        query,
        flags=re.IGNORECASE,
    )

    # Если модель написала просто "бюджет 15000".
    query = re.sub(
        r"\bбюджет\s+\d+(?:[.,]\d+)?\b",
        "",
        query,
        flags=re.IGNORECASE,
    )

    # Параметры в сантиметрах.
    query = re.sub(
        r"\b\d+(?:[.,]\d+)?\s*см\b",
        "",
        query,
        flags=re.IGNORECASE,
    )

    # Параметры тела.
    query = re.sub(
        r"\b(?:рост|вес|грудь|талия|бёдра|бедра)\s*"
        r"\d+(?:[.,]\d+)?\b",
        "",
        query,
        flags=re.IGNORECASE,
    )

    # Размеры: "размер 42", "размер L-M", "size 42-43".
    query = re.sub(
        r"\b(?:размер|size)\s*"
        r"[A-Za-zА-Яа-я0-9]+"
        r"(?:[-–][A-Za-zА-Яа-я0-9]+)?\b",
        "",
        query,
        flags=re.IGNORECASE,
    )

    # Название площадки.
    query = re.sub(
        r"\bWildberries\b",
        "",
        query,
        flags=re.IGNORECASE,
    )

    # A live GigaChat response can append the bare budget without a currency.
    # Remove only the known amount, preserving unrelated numeric product features.
    if budget is not None:
        amounts = {str(budget), format(float(budget), "g")}
        for amount in sorted(amounts, key=len, reverse=True):
            query = re.sub(
                r"(?<![\w.,])" + re.escape(amount) + r"(?![\w.,])",
                "", query,
            )

    # Убираем лишние пробелы и знаки.
    query = re.sub(r"\s+", " ", query).strip(" ,.-")

    return query


class GigaChatService:
    def __init__(self):
        self.client = GigaChat(
            credentials=settings.gigachat_credentials,
            model=settings.gigachat_model,
            verify_ssl_certs=False,
            **({"max_retries": 0} if settings.office_v013_enabled else {}),
        )

    def chat(self, prompt: str) -> str:
        response = self.client.chat(prompt)
        return response.choices[0].message.content

    def build_search_items_prompt(self, generation: Generation, *, system_prompt=None, wearer_context="") -> str:
        if system_prompt is None:
            system_prompt=SEARCH_ITEMS_SYSTEM_PROMPT + self.style_technique_guidance()
        return f"""
{system_prompt}

{self.build_search_items_user_context(generation,wearer_context=wearer_context)}

Сформируй список конкретных товаров, необходимых для этого образа.
"""

    def build_search_items_user_context(self, generation: Generation, *, wearer_context="") -> str:
        return f"""Данные пользователя:

Повод: {generation.occasion or "не указан"}
Стиль: {generation.style or "не указан"}
Сезон: {generation.season or "не указан"}
Бюджет: {
    generation.budget
    if generation.budget is not None
    else "не указан"
} рублей
Пол: {generation.gender or "не указан"}{wearer_context}

Параметры фигуры:
Рост: {
    generation.height
    if generation.height is not None
    else "не указан"
} см
Вес: {
    generation.weight
    if generation.weight is not None
    else "не указан"
} кг
Грудь: {
    generation.chest
    if generation.chest is not None
    else "не указано"
} см
Талия: {
    generation.waist
    if generation.waist is not None
    else "не указано"
} см
Бёдра: {
    generation.hips
    if generation.hips is not None
    else "не указано"
} см

Дополнительное пожелание:
{generation.prompt or "нет"}"""

    def parse_search_items(self, prompt: str) -> SearchItems:
        from app.services.office import trace

        response = self.client.chat_parse(
            prompt,
            response_format=SearchItems,
            strict=True,
        )
        if trace.enabled():
            choices = getattr(response[0], "choices", None) or []
            trace.record("gigachat", "response", raw_content=getattr(getattr(choices[0], "message", None), "content", None) if choices else None,
                         sdk_parsed=response[1].model_dump(mode="json") if isinstance(response[1], SearchItems) else None)
        return response[1]

    def generate_search_items(self, generation: Generation) -> SearchItems:
        prompt = self.build_search_items_prompt(generation)
        result = self.parse_search_items(prompt)

        for item in result.items:
            item.search_query = clean_search_query(item.search_query, budget=generation.budget)

        return result

    def office_user_context(self, generation, task):
        # The same read-only effective values and builder are used for both arms.
        from app.services.office.context import localize_season_text, localize_style_text

        effective = SimpleNamespace(**{k: getattr(generation,k,None) for k in (
            "occasion","style","season","budget","height","weight","chest","waist","hips","prompt"
        )}, gender=task.target_line)
        if settings.office_experiment_walk_enabled and effective.occasion == "walk":
            effective.occasion = "прогулка"
        if task.budget_state == "CONFIRMED_NO_CEILING":
            effective.budget = "без ограничения"
        if settings.office_experiment_localize_season and isinstance(effective.season,str):
            effective.season=localize_season_text(effective.season)
        if settings.office_experiment_localize_style and isinstance(effective.style, str):
            effective.style = localize_style_text(effective.style, preserve_brands=False)
        wearer = f"\nКонтекст {task.context_version}: пол выше — целевая товарная линия. Носитель: {task.wearer}, исходный пол носителя: {task.wearer_gender or 'не указан'}. Мерки относятся к этому носителю."
        return effective,wearer

    def style_technique_guidance(self):
        if not settings.style_techniques_enabled:
            return ""
        from app.services.office.style_techniques import load_techniques, technique_context
        return technique_context(load_techniques(settings.style_techniques_path))

    def generate_palette_plans(self, generation: Generation):
        from app.services.marketplaces.providers import ProviderError
        from app.services.office import trace
        from app.services.palette_planning import DATA_DIR, load_palette, response_schema, valid_plan

        library = load_palette()
        count = settings.outfit_count
        schema = response_schema(library.colors, count)
        context = self.build_search_items_user_context(generation)
        rules = (DATA_DIR / "palette_planning_prompt.txt").read_text(encoding="utf-8")
        general_rules = SEARCH_ITEMS_SYSTEM_PROMPT.partition("30. Не создавай одновременно")[0]
        initial = (
            f"{general_rules}\n{rules}\n{self.style_technique_guidance()}\n{context}\n"
            f"Количество образов: {count}. Поисковые фразы составь по-русски.\n"
            f"Библиотека цветовых формул:\n{library.model_dump_json()}"
        )

        def ask(stage, prompt):
            trace.record("gigachat", f"palette_{stage}_request", prompt=prompt, model=settings.gigachat_model)
            response, plans = self.client.chat_parse(prompt, response_format=schema, strict=True)
            trace.record("gigachat", f"palette_{stage}_response", response=response.model_dump(mode="json"))
            return plans

        draft = ask("initial", initial)
        reviewed = ask("review", (
            f"Проверь и при необходимости исправь все {count} планов перед отправкой в каталог.\n"
            f"{general_rules}\n{rules}\n{context}\nПланы на проверку:\n{draft.model_dump_json()}"
        ))
        accepted = []
        seen_queries = set()
        for index, plan in enumerate(reviewed.concepts, 1):
            if not valid_plan(plan, library.colors, settings.marketplace_max_searches):
                trace.record("backend", "palette_plan_excluded", concept=index, reason="invalid_roles_or_color_phrase")
                continue
            signature = tuple(sorted((p.category, p.search_query.casefold().strip()) for p in plan.positions))
            if signature in seen_queries:
                trace.record("backend", "palette_plan_excluded", concept=index, reason="duplicate_search_plan")
                continue
            seen_queries.add(signature)
            accepted.append(plan)
        if not accepted:
            raise ProviderError("empty_search_plan")
        return accepted

    def office_system_prompt(self, variant: str, *, occasion=None) -> str:
        prompt_dir = Path(__file__).resolve().parents[1] / "data/office"
        prompt = (prompt_dir / "prompt_v013.txt").read_text(encoding="utf-8").rstrip("\n") if variant == "B" else SEARCH_ITEMS_SYSTEM_PROMPT
        if settings.office_experiment_localize_style:
            from app.services.office.prompt_language import with_russian_search_language
            prompt = with_russian_search_language(prompt, prompt_dir)
        if variant == "B" and settings.office_experiment_iteration3_enabled:
            prompt += "\n\n" + (prompt_dir / "iteration3_prompt.txt").read_text(encoding="utf-8").strip()
        if settings.office_experiment_standalone_shirt_blouse_enabled:
            prompt += "\n\n" + (prompt_dir / "shirt_layer_clarification.txt").read_text(encoding="utf-8").strip()
        if settings.office_experiment_alternative_search_enabled:
            prompt = prompt.replace("Не повторяй тип или категорию.", "Не повторяй один и тот же тип внутри роли; повтор категории используется для альтернатив.")
            prompt += "\n\n" + (prompt_dir / "alternative_search_clarification.txt").read_text(encoding="utf-8").strip()
        if settings.office_experiment_walk_enabled and occasion == "walk":
            for original, replacement in (
                ("полного офисного образа", "полного образа для указанного повода"),
                ("Офис не всегда строгий", "Повод определяет степень формальности"),
                ("полный офисный комплект", "полный комплект"),
                ("для каждого офиса или сезона", "для каждого повода или сезона"),
            ):
                prompt = prompt.replace(original, replacement)
        return prompt + self.style_technique_guidance()

    def build_outfit_concepts_prompt(self, generation, task, variant):
        effective, wearer = self.office_user_context(generation, task)
        base = self.office_system_prompt(variant, occasion=generation.occasion)
        rules = (Path(__file__).resolve().parents[1] / "data/office/multi_outfit_prompt.txt").read_text(encoding="utf-8-sig").strip()
        return base + "\n\n" + rules + "\n\n" + self.build_search_items_user_context(effective, wearer_context=wearer) + "\n\nСформируй три самостоятельные концепции по схеме OutfitConcepts."

    def generate_outfit_concepts(self, generation, task, variant):
        from app.services.office.concept_plan import OutfitConcepts
        from app.services.office import trace
        prompt = self.build_outfit_concepts_prompt(generation, task, variant)
        trace.record("gigachat", "concepts_request", prompt=prompt, model=settings.gigachat_model, variant=variant)
        response, parsed = self.client.chat_parse(prompt, response_format=OutfitConcepts, strict=True)
        choices = getattr(response, "choices", None) or []
        raw = getattr(getattr(choices[0], "message", None), "content", None) if choices else None
        trace.record("gigachat", "concepts_response", raw_content=raw, sdk_response=response.model_dump(mode="json") if hasattr(response, "model_dump") else None)
        result = OutfitConcepts.model_validate_json(raw) if isinstance(raw, str) else OutfitConcepts.model_validate(parsed)
        return result, {"prompt": prompt, "raw_response": raw, "sdk_response": response.model_dump(mode="json") if hasattr(response,"model_dump") else None}

    def build_office_prompt(self, generation, task, variant: str) -> str:
        effective,wearer=self.office_user_context(generation,task)
        return self.build_search_items_prompt(effective,system_prompt=self.office_system_prompt(variant, occasion=generation.occasion),wearer_context=wearer)

    def build_office_completion_prompt(self, generation, task, variant, completion) -> str:
        descriptions={
            "top":"Рубашка, блузка или топ. Если уже выбран пиджак или жакет, подбери именно отдельный слой одежды под ранее выбранный пиджак или жакет.",
            "bottom":"Брюки, юбка или другой подходящий низ.",
            "dress":"Платье или комбинезон для образа.",
            "shoes":"Подходящая обувь.",
            "outerwear":"Пиджак, жакет, куртка, пальто или плащ. В StyleLink пиджак и жакет относятся к этой категории.",
            "accessory":"Сумка, ремень или другой аксессуар одежды, если он нужен пользователю.",
        }
        missing="\n".join(f"- {descriptions[role]} В ответе category = {role}." for role in completion.missing_categories)
        corrections="\n".join(f"- Позиция {index+1} ({completion.original.items[index].item_type}): {descriptions[role]} Повтори её item_type и search_query без изменений, укажи category = {role}."
                              for index,role in completion.category_corrections.items()) or "Нет."
        effective,wearer=self.office_user_context(generation,task)
        context=self.build_search_items_user_context(effective,wearer_context=wearer)
        return f"""Это дополнительный вызов AI-стилиста StyleLink для уже выбранного офисного комплекта.
Сохраняй правила выбора одежды из основной инструкции и все ограничения пользователя.
Требование полноты комплекта относится к совокупности уже выбранных и дополнительных вещей.
В этом ответе нужны только недостающие позиции и явно указанные исправления категорий, не весь комплект.

Основная инструкция:
{self.office_system_prompt(variant, occasion=generation.occasion)}

Учитывай всю анкету и исходное пожелание. Все указанные пользователем запреты и предпочтения действуют и для дополнительных вещей.

{context}

Уже выбранные вещи:
{completion.original.model_dump_json()}

Подбери только следующие недостающие вещи:
{missing}

Исправления категорий уже выбранных вещей:
{corrections}

Верни только JSON SearchItems со списком items из недостающих вещей и указанных исправлений.
Для каждой новой вещи укажи конкретное название item_type, указанную category и короткую товарную search_query.
В новой поисковой фразе описывай только новую вещь, без названий уже выбранных вещей.
Подбирай одежду и обувь. Аксессуары одежды допустимы только при запросе соответствующей категории.
Офисная техника, мебель и канцелярия не относятся к образу.
Сохраняй заданные пользователем ограничения, материал и фасон. Не включай в поисковую фразу личные данные,
размеры, цену или бюджет. Не заменяй уже выбранные вещи и не добавляй другие категории.
"""

    def build_office_review_prompt(self, generation, task, variant, original) -> str:
        effective, wearer = self.office_user_context(generation, task)
        context = self.build_search_items_user_context(effective, wearer_context=wearer)
        layer_rule = ""
        if settings.office_experiment_standalone_shirt_blouse_enabled:
            layer_rule = (Path(__file__).resolve().parents[1] / "data/office/shirt_layer_clarification.txt").read_text(encoding="utf-8").strip()
        alternatives_rule = ""
        if settings.office_experiment_alternative_search_enabled:
            alternatives_rule = (Path(__file__).resolve().parents[1] / "data/office/alternative_search_clarification.txt").read_text(encoding="utf-8").strip() + "\nПроверь каждую альтернативу отдельно. Сохрани все корректные альтернативы одной роли; одинаковая category допустима при разных типах. Если пользователь не ограничивал конкретный тип самостоятельного верха, а план содержит только одну или две позиции top, проверь возможность добавить подходящие разные типы до трёх. Недостающие допустимые альтернативы в такой ситуации — основание для findings и corrected. Если в запросе пропущено пожелание по посадке, исправь поисковую фразу каждой соответствующей альтернативы."
        return f"""Ты выполняешь контроль ранее составленного поискового плана AI-стилиста StyleLink.
Исходное пожелание пользователя и его анкета — критерий проверки.

{context}

Проверяемый план:
{original.model_dump_json()}

Проверяй в следующем порядке:
1. Из исходного пожелания выдели все явно названные обязательные типы вещей, запреты
и предпочтения. В requirements запиши отдельную строку для каждого условия:
точная короткая цитата пользователя, kind (required, forbidden или preference) и её смысл.
Не объединяй обязательный тип и запрет в одну строку. Формулировки «не рассматриваю», «не нужны»,
«без», «исключить» означают запрет, который распространяется и на разновидности
запрещённого изделия. Предпочтение не превращай в обязательный запрет.
2. Сопоставь КАЖДУЮ позицию исходного плана с этими требованиями. В findings укажи
только реальные противоречия или недостающие обязательные роли. Для каждого нарушения
назови конкретную позицию, какое условие она нарушает и какое изменение устранит
нарушение. Характеристика относится к тому изделию, которое описал пользователь:
например, посадка в талии относится к одежде, удобная подошва — к обуви.
Не переносить мерки фигуры или условия одного изделия на другие позиции. Если все
условия соблюдены, findings должен быть пустым.
3. В items верни полный готовый план. Исправь только позиции с выявленным нарушением,
сохранив все остальные item_type, category и search_query дословно. Не улучшай корректные
фразы ради стилистической редакции. Не добавляй дополнительный слой без обоснованной
потребности: самодостаточный верх может использоваться самостоятельно.
4. Перед выдачей сверь ИСПРАВЛЕННЫЙ список со всеми requirements. Ни один запрещённый
тип или его разновидность не должен оставаться в items. Каждый обязательный тип
должен присутствовать. Исправление запрещённой вещи другой разновидностью той же
вещи недопустимо. Если findings пуст, items в точности равен исходному списку.
5. Последняя техническая самопроверка фраз: item_type — конкретное изделие,
например лоферы или рубашка; общие ярлыки «обувь», «одежда», «верх» не годятся.
Не указывай в item_type или search_query числовой размер, размерный диапазон,
мерки фигуры, вес, стоимость и бюджет. Пол, сезон, размер и цена применяются
структурированными фильтрами Backend. Если в исходном плане уже указан размер,
удали размерный фрагмент, сохрани остальные свойства товара. Размер не надо
вычислять или предлагать в поисковой фразе даже при наличии полной анкеты.

Принципы v0.1.3 и согласованной дельты v0.1.4: один функционально полный план
top + bottom + shoes или dress + shoes; outerwear и accessory по необходимости.
Конкретный тип и релевантные характеристики товара формируют короткую поисковую
фразу. Учитывай заданный сезон, повод, формальность, комфорт и бюджет. Не добавляй
личные мерки, размеры, цену или бюджет в поисковую фразу. Не утверждай, что реальные
цена, размер или наличие конкретного товара подтверждены до обращения к каталогу.

{layer_rule}
{alternatives_rule}

Формат ответа — JSON. Сначала requirements, затем findings, затем verdict:
"confirmed", если исправлений нет, или "corrected", если есть, и только после этого
полный итоговый список items. Каждый элемент items содержит item_type, category и search_query.
Возвращай ровно поля requirements, findings, verdict, items. Никакого текста вне JSON.
"""

    def review_office_plan(self, generation, task, variant, raw, *, raw_source="raw_text"):
        from app.services.office import trace
        from app.services.office.plan import PlanReview, StrictItems
        from app.services.office.contracts import digest

        try:
            if isinstance(raw, str):
                original = StrictItems.model_validate_json(raw)
            else:
                original = StrictItems.model_validate(raw.model_dump() if hasattr(raw,"model_dump") else raw)
        except (ValueError, TypeError):
            return self.complete_office_plan(generation, task, variant, raw, raw_source=raw_source)

        prompt = self.build_office_review_prompt(generation, task, variant, original)
        details = {"prompt_version": "office-plan-review-ru-3", "original_plan_sha256": digest(original.model_dump())}
        trace.record("gigachat", "review_request", prompt=prompt, variant=variant, model=settings.gigachat_model)
        try:
            response, parsed = self.client.chat_parse(prompt, response_format=PlanReview, strict=True)
            choices = getattr(response, "choices", None) or []
            content = getattr(getattr(choices[0], "message", None), "content", None) if choices else None
            trace.record("gigachat", "review_response", raw_content=content,
                         sdk_response=response.model_dump(mode="json") if hasattr(response, "model_dump") else None)
            review = PlanReview.model_validate_json(content) if isinstance(content, str) else PlanReview.model_validate(parsed)
        except Exception as error:
            details.update(status="failed", error_type=type(error).__name__, fallback="original_plan")
            trace.record("gigachat", "review_error", error_type=type(error).__name__)
            result = self.complete_office_plan(generation, task, variant, raw, raw_source=raw_source)
            result.review = details
            result.diagnostics = tuple(dict.fromkeys((*result.diagnostics, "GIGACHAT_PLAN_REVIEW_FAILED")))
            trace.record("gigachat", "review_validation", validation=result.record())
            return result

        reviewed = StrictItems(items=review.items)
        details.update(status="corrected" if reviewed != original else "confirmed",
                       declared_verdict=review.verdict, requirements_count=len(review.requirements), findings_count=len(review.findings), reviewed_plan_sha256=digest(reviewed.model_dump()))
        result = self.complete_office_plan(generation, task, variant, reviewed, raw_source="reviewed_gigachat")
        result.review = details
        result.diagnostics = tuple(dict.fromkeys((*result.diagnostics, "GIGACHAT_PLAN_REVIEWED")))
        trace.record("gigachat", "review_validation", validation=result.record())
        return result

    def generate_office_plan(self, generation, task, variant: str):
        from app.services.office.plan import StrictItems, PlanValidation
        from app.services.office import trace

        prompt = self.build_office_prompt(generation,task,variant)
        trace.record("gigachat", "request", prompt=prompt, variant=variant, model=settings.gigachat_model)
        try:
            response, parsed = self.client.chat_parse(prompt,response_format=StrictItems,strict=True)
        except (TimeoutError, ConnectionError, ResponseError, TransportError) as error:
            trace.record("gigachat", "error", error_type=type(error).__name__)
            raise
        except Exception as error:
            trace.record("gigachat", "error", error_type=type(error).__name__, reason="PARSE_INVALID")
            # SDK errors may embed the user prompt or raw response; persist only a redacted code.
            return PlanValidation("FAIL","NOT_RUN",["PARSE_INVALID"],None,None,None,False,"PARSE_INVALID","unavailable")
        choices = getattr(response,"choices",None) or []
        raw = getattr(getattr(choices[0],"message",None),"content",None) if choices else None
        if trace.enabled():
            trace.record("gigachat", "response", raw_content=raw,
                         sdk_response=response.model_dump(mode="json") if hasattr(response, "model_dump") else None,
                         sdk_parsed=parsed.model_dump(mode="json") if isinstance(parsed, StrictItems) else None)
        handle_plan = self.review_office_plan if settings.office_experiment_plan_review_enabled else self.complete_office_plan
        if isinstance(raw,str):
            validation = handle_plan(generation,task,variant,raw)
        elif isinstance(parsed,StrictItems):
            validation = handle_plan(generation,task,variant,parsed,raw_source="sdk_parsed_only")
        else:
            return PlanValidation("FAIL","NOT_RUN",["PARSE_INVALID"],None,None,None,False,"PARSE_INVALID","unavailable")
        if settings.office_experiment_alternative_search_enabled and validation.allow_http:
            return self.complete_office_alternatives(generation, task, variant, validation)
        return validation

    def complete_office_alternatives(self, generation, task, variant, validation):
        from app.services.office import trace
        from app.services.office.plan import AlternativeCompletion, StrictItems

        original = validation.effective.items
        tops = [item for item in original if item.category == "top"]
        if not tops:
            return validation
        needed = min(3 - len(tops), settings.marketplace_max_searches - len(original))
        if needed <= 0:
            return validation
        effective, wearer = self.office_user_context(generation, task)
        context = self.build_search_items_user_context(effective, wearer_context=wearer)
        prompt = f"""Ты AI-стилист StyleLink. Дополни уже сформированный поисковый план альтернативными типами самостоятельного верха.
Задача — получить до {needed} ДОПОЛНИТЕЛЬНЫХ разных типов верха, подходящих одному и тому же образу, если конкретный обязательный тип не задан пользователем.
Все существующие позиции сохраняются. Каждая добавленная позиция category=top — взаимоисключающая альтернатива уже выбранному верху; в одном образе будет одна вещь этой роли.
Сначала проверь обязательные ограничения в полном контексте. Если пользователь требует именно конкретный тип, альтернативное изделие другого типа не добавляй. Если допускает разные типы, выбери {needed} новых подходящих типа, не повторяя уже предложенные. Если подходит меньше, верни только допустимые и объясни причину в reason. Не добавляй нижнюю одежду, обувь, верхнюю одежду или аксессуары.
Для каждой новой вещи сформируй самостоятельную короткую фразу на русском, конкретный item_type и category=top. Обязательно сохрани все применимые пожелания по посадке: при просьбе о свободном или полуприлегающем крое укажи свободный крой, полуприлегание или оверсайз, когда он уместен. Не добавляй облегающие или приталенные фасоны при просьбе о свободной посадке.
Не включай мерки, размеры, стоимость, бюджет, ссылки или служебные поля в поисковую фразу. Учитывай сезон и повод.

{context}

Полный существующий план:
{validation.effective.model_dump_json()}

Верни JSON с полями items и reason. items содержит только новые альтернативы top; если дополнительных допустимых типов нет, items — пустой список. reason кратко объясняет выбор и любые ограничения числа альтернатив.
"""
        details = {"requested_role": "top", "requested_count": needed, "prompt_version": "alternative-completion-ru-1"}
        trace.record("gigachat", "alternatives_request", prompt=prompt, variant=variant, model=settings.gigachat_model)
        try:
            response, parsed = self.client.chat_parse(prompt, response_format=AlternativeCompletion, strict=True)
            choices = getattr(response, "choices", None) or []
            content = getattr(getattr(choices[0], "message", None), "content", None) if choices else None
            trace.record("gigachat", "alternatives_response", raw_content=content,
                         sdk_response=response.model_dump(mode="json") if hasattr(response, "model_dump") else None)
            reply = AlternativeCompletion.model_validate_json(content) if isinstance(content, str) else AlternativeCompletion.model_validate(parsed)
            details.update(returned_count=len(reply.items), reason=reply.reason)
            if len(reply.items) > needed or any(i.category != "top" for i in reply.items):
                details.update(status="invalid_alternatives")
            elif not reply.items:
                details.update(status="no_additional_types")
            else:
                merged = StrictItems.model_validate({"items": [i.model_dump() for i in (*original, *reply.items)]})
                corrected = self.complete_office_plan(generation, task, variant, merged, raw_source="gigachat_alternatives")
                if corrected.allow_http:
                    details.update(status="completed")
                    corrected.review = validation.review
                    corrected.repair = validation.repair
                    corrected.diagnostics = tuple(dict.fromkeys((*validation.diagnostics, *corrected.diagnostics, "GIGACHAT_ALTERNATIVES_COMPLETED")))
                    corrected.alternative_completion = details
                    trace.record("gigachat", "alternatives_validation", validation=corrected.record())
                    return corrected
                details.update(status="invalid_alternatives", issues=corrected.issues)
        except Exception as error:
            details.update(status="failed", error_type=type(error).__name__)
            trace.record("gigachat", "alternatives_error", error_type=type(error).__name__)
        validation.alternative_completion = details
        trace.record("gigachat", "alternatives_validation", validation=validation.record())
        return validation

    def complete_office_plan(self, generation, task, variant: str, raw, *, raw_source="raw_text"):
        from app.services.office import trace
        from app.services.office.plan import StrictItems, merge_completed_plan, missing_plan_categories, validate_plan

        options={"diagnostic_constraint_transfer":settings.office_experiment_diagnostic_constraint_transfer,
                 "clean_service_tokens":settings.office_experiment_clean_service_tokens,
                 "open_query_types":settings.office_experiment_open_query_types,
                 "optional_cotton_fraction":settings.office_experiment_optional_cotton_fraction,
                 "iteration3_enabled":settings.office_experiment_iteration3_enabled,
                 "standalone_shirt_blouse_enabled":settings.office_experiment_standalone_shirt_blouse_enabled,
                 "alternative_search_enabled":settings.office_experiment_alternative_search_enabled,
                 "season_relevance_enabled":settings.catalog_provider == "yandex_market" and settings.yandex_season_relevance_enabled,
                 "localize_season":settings.office_experiment_localize_season,
                 "localize_style":settings.office_experiment_localize_style}
        initial=validate_plan(raw,task,raw_source=raw_source,**options)
        if not settings.office_experiment_repair_missing_categories:
            return initial
        completion=missing_plan_categories(raw,task,initial,open_query_types=options["open_query_types"],iteration3_enabled=options["iteration3_enabled"])
        if completion is None:
            return initial
        details={"initial_allow_http":initial.allow_http,"initial_issues":initial.issues,
                 "missing_categories":list(completion.missing_categories),
                 "category_corrections":completion.category_corrections,"prompt_version":"completion-ru-2","status":"requested"}
        initial.repair=details
        prompt=self.build_office_completion_prompt(generation,task,variant,completion)
        trace.record("gigachat","repair_request",prompt=prompt,variant=variant,model=settings.gigachat_model,repair=details)
        try:
            response,parsed=self.client.chat_parse(prompt,response_format=StrictItems,strict=True)
            choices=getattr(response,"choices",None) or []
            content=getattr(getattr(choices[0],"message",None),"content",None) if choices else None
            trace.record("gigachat","repair_response",raw_content=content,
                         sdk_response=response.model_dump(mode="json") if hasattr(response,"model_dump") else None,
                         sdk_parsed=parsed.model_dump(mode="json") if isinstance(parsed,StrictItems) else None)
            reply=StrictItems.model_validate_json(content) if isinstance(content,str) else StrictItems.model_validate(parsed)
            merged=merge_completed_plan(completion,reply)
            if merged is not None:
                result=validate_plan(merged,task,raw_source="completed_gigachat",**options)
                if result.allow_http:
                    result.repair={**details,"status":"completed"}
                    result.diagnostics=tuple(dict.fromkeys((*result.diagnostics,"PLAN_COMPLETED_BY_GIGACHAT")))
                    trace.record("gigachat","repair_validation",validation=result.record())
                    return result
                details["result_issues"]=result.issues
            else:
                details["result_issues"]=["REPAIR_SCOPE_MISMATCH"]
        except Exception as error:
            details["error_type"]=type(error).__name__
            trace.record("gigachat","repair_error",error_type=type(error).__name__)
        details["status"]="failed"
        initial.diagnostics=tuple(dict.fromkeys((*initial.diagnostics,"PLAN_COMPLETION_FAILED")))
        trace.record("gigachat","repair_validation",validation=initial.record())
        return initial
