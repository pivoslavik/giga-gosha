import re

from packages.contracts.profile import Specialization

PATTERNS: dict[Specialization, str] = {
    Specialization.DEVELOPMENT: r"разработ\w*|программист\w*|developer|software engineer|б[эе]кенд\w*|backend|frontend|фронтенд\w*|fullstack|разрабатывать",
    Specialization.TESTING: r"тестиров\w*|qa|sdet|автотест\w*|quality assurance",
    Specialization.ANALYTICS: r"аналитик\w*|аналитич\w*|анализа? данных|analyst|analytics|bi",
    Specialization.DESIGN: r"дизайн\w*|designer|ux|ui|figma",
    Specialization.MANAGEMENT: r"менеджер\w*|управлен\w*|руководител\w*|product manager|project manager|scrum",
    Specialization.INFORMATION_SECURITY: r"информационн\w* безопасност\w*|кибербезопасност\w*|иб|security|soc|pentest",
    Specialization.TOP_MANAGEMENT: r"директор\w*|ceo|cto|cfo|coo|chief",
    Specialization.ML: r"машинн\w* обучен\w*|нейросет\w*|ml|nlp|llm|data scien\w*|machine learning|computer vision",
    Specialization.SUPPORT: r"поддержк\w*|техподдерж\w*|helpdesk|support",
    Specialization.MARKETING: r"маркет\w*|marketing|smm|реклам\w*|seo",
    Specialization.ADMINISTRATION: r"администрат\w*|devops|sre|sysadmin|системн\w* инженер\w*",
    Specialization.CONTENT: r"контент\w*|копирайтер\w*|редактор\w*|content|technical writer",
    Specialization.SALES: r"продаж\w*|sales|аккаунт-менеджер\w*",
    Specialization.HR: r"рекрут\w*|hr|подбор\w* персонала|recruiter",
}


def classify(title: str, responsibilities: str) -> list[Specialization]:
    text = f"{title}\n{responsibilities}".casefold()
    labels = [
        spec
        for spec, pattern in PATTERNS.items()
        if re.search(rf"\b(?:{pattern})\b", text)
    ]
    if not labels and re.search(
        r"\b(?:java|python|golang|go|javascript|kotlin|php|ruby|swift)\b", text
    ):
        labels.append(Specialization.DEVELOPMENT)
    return labels
