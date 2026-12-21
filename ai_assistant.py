"""Opt-in AI adapter. Yandex AI Studio is the default Russian-market provider.

No request is sent until the user consents and an administrator configures credentials.
Only derived budget indicators and the user's question are sent; no Telegram ID is sent.
"""
import os

from openai import AsyncOpenAI


def _provider_config():
    provider = os.getenv("AI_PROVIDER", "yandex").strip().casefold()
    api_key = os.getenv("AI_API_KEY", "").strip()
    model = os.getenv("AI_MODEL", "").strip()
    if provider == "yandex":
        project_id = os.getenv("AI_PROJECT_ID", "").strip()
        base_url = os.getenv("AI_BASE_URL", "").strip() or (
            "https://ai.api.cloud.yandex.net/v1"
        )
        if not model and project_id:
            model = f"gpt://{project_id}/yandexgpt-5.1"
        return provider, api_key, base_url, model, project_id
    if provider == "openai_compatible":
        base_url = os.getenv("AI_BASE_URL", "").strip()
        return provider, api_key, base_url, model, ""
    return provider, "", "", "", ""


def ai_is_configured() -> bool:
    provider, api_key, base_url, model, project_id = _provider_config()
    return bool(
        api_key
        and base_url
        and model
        and (project_id if provider == "yandex" else True)
    )


async def answer_financial_question(question: str, profile_summary: dict) -> str:
    if not ai_is_configured():
        raise RuntimeError(
            "ИИ не настроен: проверь AI_PROVIDER, AI_API_KEY, AI_PROJECT_ID и AI_MODEL."
        )
    provider, api_key, base_url, model, project_id = _provider_config()
    client_args = {
        "api_key": api_key,
        "base_url": base_url,
        "timeout": 20.0,
        "max_retries": 1,
    }
    # Yandex AI Studio's OpenAI-compatible API requires the cloud folder ID.
    if provider == "yandex":
        client_args["project"] = project_id
        # Yandex AI Studio otherwise may log prompts/responses for service improvement.
        client_args["default_headers"] = {"x-data-logging-enabled": "false"}
    client = AsyncOpenAI(**client_args)
    try:
        response = await client.chat.completions.create(
            model=model,
            temperature=0.2,
            max_tokens=550,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Ты — осторожный русскоязычный помощник по личному бюджету. "
                        "Объясняй простыми словами и предлагай конкретные небольшие "
                        "шаги. Не обещай финансовый результат, не предлагай новые "
                        "займы, рискованные инвестиции или уклонение от обязательств. "
                        "При просрочках и угрозе базовым расходам советуй сначала "
                        "обеспечить необходимые потребности и обратиться к кредитору "
                        "или квалифицированному специалисту. Не выдавай себя за "
                        "лицензированного финансового, юридического или налогового "
                        "консультанта. Если данных недостаточно — прямо скажи об этом. "
                        "Не проси пароли, номера карт, паспортные данные и коды."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        "Обезличенные показатели бюджета пользователя (суммы в рублях):\n"
                        + str(profile_summary)
                        + "\n\nВопрос пользователя: "
                        + question[:1500]
                    ),
                },
            ],
        )
        text = response.choices[0].message.content
        if not text:
            raise RuntimeError("ИИ-провайдер вернул пустой ответ")
        return text[:4000]
    finally:
        await client.close()
