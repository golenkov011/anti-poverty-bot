"""Privacy-conscious OpenAI-compatible AI adapter.

AI is opt-in and disabled unless an explicit provider URL, key and model are set.
Only derived budget indicators are sent; Telegram IDs and raw profile records are not.
"""
import os

from openai import AsyncOpenAI


def ai_is_configured() -> bool:
    return all(
        os.getenv(name, "").strip()
        for name in ("AI_API_KEY", "AI_BASE_URL", "AI_MODEL")
    )


async def answer_financial_question(question: str, profile_summary: dict) -> str:
    if not ai_is_configured():
        raise RuntimeError(
            "ИИ пока не подключён: администратору нужно настроить AI_API_KEY, "
            "AI_BASE_URL и AI_MODEL."
        )
    client = AsyncOpenAI(
        api_key=os.environ["AI_API_KEY"],
        base_url=os.environ["AI_BASE_URL"],
        timeout=20.0,
        max_retries=1,
    )
    try:
        response = await client.chat.completions.create(
            model=os.environ["AI_MODEL"],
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
