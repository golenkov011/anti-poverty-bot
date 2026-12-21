"""Cost-aware AI adapter. Alice AI LLM Flash is the low-cost default."""
import os
from decimal import Decimal, ROUND_CEILING
from openai import AsyncOpenAI

MAX_QUESTION_CHARS = 800
MAX_OUTPUT_TOKENS = 300
MODEL_PRICES = {
    "aliceai-llm-flash": (Decimal("0.1"), Decimal("0.2")),
    "qwen3.6-35b": (Decimal("0.2"), Decimal("0.3")),
    "deepseek-v4.1-flash": (Decimal("0.3"), Decimal("0.5")),
    "yandexgpt-5.1": (Decimal("0.8"), Decimal("0.8")),
}
SYSTEM_PROMPT = (
    "Ты — осторожный русскоязычный помощник по личному бюджету. "
    "Отвечай кратко, простыми словами и предлагай не более трёх конкретных шагов. "
    "Не обещай финансовый результат, не предлагай новые займы, рискованные инвестиции "
    "или уклонение от обязательств. При просрочках и угрозе базовым расходам советуй "
    "сначала обеспечить необходимые потребности и обратиться к кредитору или "
    "квалифицированному специалисту. Не выдавай себя за лицензированного финансового, "
    "юридического или налогового консультанта. Если данных недостаточно — скажи об этом. "
    "Не проси пароли, номера карт, паспортные данные и коды."
)

def _provider_config():
    provider = os.getenv("AI_PROVIDER", "yandex").strip().casefold()
    api_key = os.getenv("AI_API_KEY", "").strip()
    model = os.getenv("AI_MODEL", "").strip()
    if provider == "yandex":
        folder = os.getenv("AI_PROJECT_ID", "").strip()
        base_url = os.getenv("AI_BASE_URL", "").strip() or "https://ai.api.cloud.yandex.net/v1"
        if not model and folder:
            model = f"gpt://{folder}/aliceai-llm-flash"
        return provider, api_key, base_url, model, folder
    if provider == "openai_compatible":
        return provider, api_key, os.getenv("AI_BASE_URL", "").strip(), model, ""
    return provider, "", "", "", ""

def _model_prices(model):
    normalized = (model or "").casefold()
    for model_id, prices in MODEL_PRICES.items():
        if model_id in normalized:
            return prices
    return None

def ai_is_configured():
    provider, key, base, model, folder = _provider_config()
    return bool(key and base and model and _model_prices(model) is not None
                and (folder if provider == "yandex" else True))

def _messages(question, profile_summary):
    user_content = (
        "Обезличенные показатели бюджета пользователя (суммы в рублях):\n"
        + str(profile_summary) + "\n\nВопрос пользователя: "
        + question[:MAX_QUESTION_CHARS]
    )
    return [{"role":"system","content":SYSTEM_PROMPT},
            {"role":"user","content":user_content}]

def estimate_max_cost_kopecks(question, profile_summary):
    """Conservative reservation: up to 4 tokens per input character + output cap."""
    _, _, _, model, _ = _provider_config()
    prices = _model_prices(model)
    if prices is None:
        raise RuntimeError("Для выбранной ИИ-модели не задана проверенная цена.")
    input_chars = sum(len(m["content"]) for m in _messages(question, profile_summary))
    input_price, output_price = prices
    rub = (Decimal(input_chars * 4) * input_price
           + Decimal(MAX_OUTPUT_TOKENS) * output_price) / Decimal(1000)
    return int((rub * 100).to_integral_value(rounding=ROUND_CEILING))

def _actual_cost_kopecks(model, input_tokens, output_tokens):
    prices = _model_prices(model)
    if prices is None:
        raise RuntimeError("Неизвестная цена ИИ-модели.")
    in_price, out_price = prices
    rub = (Decimal(max(0,input_tokens))*in_price
           + Decimal(max(0,output_tokens))*out_price) / Decimal(1000)
    return int((rub*100).to_integral_value(rounding=ROUND_CEILING))

async def answer_financial_question(question, profile_summary):
    if not ai_is_configured():
        raise RuntimeError("ИИ не настроен или для модели не определена проверенная цена.")
    provider, key, base, model, folder = _provider_config()
    reserve = estimate_max_cost_kopecks(question, profile_summary)
    args = {"api_key":key,"base_url":base,"timeout":20.0,"max_retries":0}
    if provider == "yandex":
        args["project"] = folder
        args["default_headers"] = {"x-data-logging-enabled":"false"}
    client = AsyncOpenAI(**args)
    try:
        response = await client.chat.completions.create(
            model=model, temperature=0.2, max_tokens=MAX_OUTPUT_TOKENS,
            messages=_messages(question, profile_summary))
        answer = response.choices[0].message.content
        if not answer:
            raise RuntimeError("ИИ-провайдер вернул пустой ответ")
        usage = getattr(response,"usage",None)
        in_tokens = int(getattr(usage,"prompt_tokens",0) or 0)
        out_tokens = int(getattr(usage,"completion_tokens",0) or 0)
        cost = reserve if usage is None or (in_tokens == 0 and out_tokens == 0) else _actual_cost_kopecks(model,in_tokens,out_tokens)
        return answer[:2500],in_tokens,out_tokens,cost
    finally:
        await client.close()
