import re

from packages.contracts.profile import Specialization as Spec

PATTERNS = {
    Spec.DEVELOPMENT: r"разработ\w*|программист\w*|developer|software engineer|б[эе]кенд\w*|backend|frontend|фронтенд\w*|fullstack|разрабатывать",
    Spec.TESTING: r"тестиров\w*|qa|sdet|автотест\w*|quality assurance",
    Spec.ANALYTICS: r"аналитик\w*|аналитич\w*|анализа? данных|analyst|analytics|bi",
    Spec.DESIGN: r"дизайн\w*|designer|ux|ui|figma",
    Spec.MANAGEMENT: r"менеджер\w*|управлен\w*|руководител\w*|product manager|project manager|scrum",
    Spec.INFORMATION_SECURITY: r"информационн\w* безопасност\w*|кибербезопасност\w*|иб|security|soc|pentest",
    Spec.TOP_MANAGEMENT: r"директор\w*|ceo|cto|cfo|coo|chief",
    Spec.ML: r"машинн\w* обучен\w*|нейросет\w*|ml|nlp|llm|data scien\w*|machine learning|computer vision",
    Spec.SUPPORT: r"поддержк\w*|техподдерж\w*|helpdesk|support",
    Spec.MARKETING: r"маркет\w*|marketing|smm|реклам\w*|seo",
    Spec.ADMINISTRATION: r"администрат\w*|devops|sre|sysadmin|системн\w* инженер\w*",
    Spec.CONTENT: r"контент\w*|копирайтер\w*|редактор\w*|content|technical writer",
    Spec.SALES: r"продаж\w*|sales|аккаунт-менеджер\w*",
    Spec.HR: r"рекрут\w*|hr|подбор\w* персонала|recruiter",
}


def classify(title: str, responsibilities: str) -> list[str]:
    text = f"{title}\n{responsibilities}".casefold()
    labels = [
        spec.value
        for spec, pattern in PATTERNS.items()
        if re.search(rf"\b(?:{pattern})\b", text)
    ]
    if not labels and re.search(
        r"\b(?:java|python|golang|go|javascript|kotlin|php|ruby|swift)\b", text
    ):
        labels.append(Spec.DEVELOPMENT.value)
    return labels
