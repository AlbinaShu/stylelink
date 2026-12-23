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
        return f"""
{SEARCH_ITEMS_SYSTEM_PROMPT if system_prompt is None else system_prompt}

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
        response = self.client.chat_parse(
            prompt,
            response_format=SearchItems,
            strict=True,
        )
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
        if task.budget_state == "CONFIRMED_NO_CEILING":
            effective.budget = "без ограничения"
        if settings.office_experiment_localize_season and isinstance(effective.season,str):
            effective.season=localize_season_text(effective.season)
        if settings.office_experiment_localize_style and isinstance(effective.style, str):
            effective.style = localize_style_text(effective.style, preserve_brands=False)
        wearer = f"\nКонтекст {task.context_version}: пол выше — целевая товарная линия. Носитель: {task.wearer}, исходный пол носителя: {task.wearer_gender or 'не указан'}. Мерки относятся к этому носителю."
        return effective,wearer

    def office_system_prompt(self, variant: str) -> str:
        prompt_dir = Path(__file__).resolve().parents[1] / "data/office"
        prompt = (prompt_dir / "prompt_v013.txt").read_text(encoding="utf-8").rstrip("\n") if variant == "B" else SEARCH_ITEMS_SYSTEM_PROMPT
        if settings.office_experiment_localize_style:
            from app.services.office.prompt_language import with_russian_search_language
            prompt = with_russian_search_language(prompt, prompt_dir)
        return prompt

    def build_office_prompt(self, generation, task, variant: str) -> str:
        effective,wearer=self.office_user_context(generation,task)
        return self.build_search_items_prompt(effective,system_prompt=self.office_system_prompt(variant),wearer_context=wearer)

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
{self.office_system_prompt(variant)}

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
        if isinstance(raw,str):
            return self.complete_office_plan(generation,task,variant,raw)
        if isinstance(parsed,StrictItems):
            return self.complete_office_plan(generation,task,variant,parsed,raw_source="sdk_parsed_only")
        return PlanValidation("FAIL","NOT_RUN",["PARSE_INVALID"],None,None,None,False,"PARSE_INVALID","unavailable")

    def complete_office_plan(self, generation, task, variant: str, raw, *, raw_source="raw_text"):
        from app.services.office import trace
        from app.services.office.plan import StrictItems, merge_completed_plan, missing_plan_categories, validate_plan

        options={"diagnostic_constraint_transfer":settings.office_experiment_diagnostic_constraint_transfer,
                 "clean_service_tokens":settings.office_experiment_clean_service_tokens,
                 "open_query_types":settings.office_experiment_open_query_types,
                 "optional_cotton_fraction":settings.office_experiment_optional_cotton_fraction,
                 "localize_season":settings.office_experiment_localize_season,
                 "localize_style":settings.office_experiment_localize_style}
        initial=validate_plan(raw,task,raw_source=raw_source,**options)
        if not settings.office_experiment_repair_missing_categories:
            return initial
        completion=missing_plan_categories(raw,task,initial,open_query_types=options["open_query_types"])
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
