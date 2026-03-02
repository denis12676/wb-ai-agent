import re
from typing import Any, Dict, List


class RequestAnalyzer:
    """Анализатор запросов на естественном языке с извлечением сущностей."""

    INTENT_MAP: List[Dict] = [
        {
            "triggers": ["товар", "продукт", "карточка", "артикул", "nm", "позиция"],
            "default": "list_products",
            "type": "products",
            "subtypes": [
                {"action": "update_price",    "triggers": ["цена", "стоимость", "измени", "обнови", "повысь", "понизь", "дороже", "дешевле"]},
                {"action": "search_products", "triggers": ["поиск", "найди", "где"]},
                {"action": "top_products",    "triggers": ["топ", "лучш", "популярн", "рейтинг"]},
                {"action": "check_stocks",    "triggers": ["остаток", "наличие", "склад", "карантин"]},
                {"action": "list_products",   "triggers": ["все", "список", "покажи", "выведи", "каталог"]},
            ],
        },
        {
            "triggers": ["продажа", "выручка", "аналитик", "статистик", "отчет", "деньг", "доход", "топ"],
            "default": "revenue_report",
            "type": "analytics",
            "subtypes": [
                {"action": "top_products",   "triggers": ["топ", "лучш", "популярн", "рейтинг"]},
                {"action": "revenue_report", "triggers": ["выручка", "доход", "оборот", "деньг"]},
            ],
        },
        {
            "triggers": ["реклам", "кампани", "продвижение", "ставка", "cpc", "cpm", "бюджет"],
            "default": "list_campaigns",
            "type": "advertising",
            "subtypes": [
                {"action": "start_campaign", "triggers": ["запусти", "стартуй", "включи", "начни"]},
                {"action": "pause_campaign", "triggers": ["останови", "пауза", "выключи", "приостанови"]},
                {"action": "update_bid",     "triggers": ["ставка", "цена клика"]},
            ],
        },
        {
            "triggers": ["заказ", "сборка", "отгрузка", "fbs", "отмена"],
            "default": "list_orders",
            "type": "orders",
            "subtypes": [
                {"action": "new_orders",   "triggers": ["новый", "новые", "текущий", "собрать"]},
                {"action": "cancel_order", "triggers": ["отмени", "отмена"]},
            ],
        },
        {
            "triggers": ["остаток", "склад", "запас", "наличие"],
            "default": "check_stocks",
            "type": "inventory",
            "subtypes": [],
        },
    ]

    def analyze(self, query: str) -> Dict[str, Any]:
        """Анализирует запрос и извлекает намерение и параметры."""
        q = query.lower()
        result = {"action": "list_products", "type": "general", "params": {}}

        for intent in self.INTENT_MAP:
            if any(w in q for w in intent["triggers"]):
                result["type"] = intent["type"]
                result["action"] = intent["default"]
                for sub in intent["subtypes"]:
                    if any(w in q for w in sub["triggers"]):
                        result["action"] = sub["action"]
                        break
                break

        result["params"] = self._extract_entities(q, result["action"])
        return result

    def _extract_entities(self, q: str, action: str) -> Dict[str, Any]:
        params = {}

        numbers = re.findall(r'\d+', q)

        # Артикулы (обычно 7-12 цифр)
        nm_ids = [int(n) for n in numbers if 6 <= len(n) <= 12]
        if nm_ids:
            params["nm_id"] = nm_ids[0]
            params["nm_ids"] = nm_ids

        # Цены / значения (2-5 цифр)
        if any(word in q for word in ["цена", "ставка", "на", "за"]):
            small_numbers = [int(n) for n in numbers if len(n) < 6]
            if small_numbers:
                params["value"] = small_numbers[-1]

        # Периоды
        if "недел" in q:
            params["days"] = 7
        elif "месяц" in q:
            params["days"] = 30
        elif "сегодня" in q:
            params["days"] = 1
        elif "вчера" in q:
            params["days"] = 2

        return params
