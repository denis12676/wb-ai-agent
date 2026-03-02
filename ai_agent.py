"""
ИИ-агент для Wildberries API

Этот агент автоматически определяет какой метод API нужно вызвать
на основе запроса пользователя и выполняет его.
"""

import re
import json
import logging
from typing import Dict, Any, List, Optional, Callable
from datetime import datetime
from wb_client import WildberriesAPI, WBConfig, API_ENDPOINTS
from managers import ProductsManager, InventoryManager, AnalyticsManager, OrdersManager, AdvertisingManager
from api_registry import WBMethodRegistry
from nlp_engine import RequestAnalyzer
from pydantic import BaseModel

logger = logging.getLogger(__name__)


def _action(name: str, defaults: Optional[Dict[str, Any]] = None):
    """Декоратор для регистрации обработчиков действий."""
    def decorator(func: Callable):
        func._action_name = name
        func._action_defaults = defaults or {}
        return func
    return decorator


class WildberriesAIAgent:
    """ИИ-агент для автоматизации работы с Wildberries API."""

    def __init__(self, api_token: str):
        config = WBConfig(api_token=api_token)
        self.api = WildberriesAPI(config)

        # Инициализируем менеджеры
        self.products = ProductsManager(self.api)
        self.inventory = InventoryManager(self.api)
        self.analytics = AnalyticsManager(self.api)
        self.orders = OrdersManager(self.api)
        self.advertising = AdvertisingManager(self.api)

        self._analyzer = RequestAnalyzer()
        self.last_result: Any = None

        # Собираем реестр действий из методов с декоратором @_action
        self._actions: Dict[str, Callable] = {}
        self._action_defaults: Dict[str, Dict[str, Any]] = {}
        for attr_name in dir(self):
            method = getattr(self, attr_name, None)
            if callable(method) and hasattr(method, '_action_name'):
                self._actions[method._action_name] = method
                self._action_defaults[method._action_name] = method._action_defaults

    # ------------------------------------------------------------------
    # Зарегистрированные действия
    # ------------------------------------------------------------------

    @_action("list_products", defaults={"limit": 100})
    def _do_list_products(self, params: Dict[str, Any]) -> Any:
        return self.products.get_all_products(limit=params.get("limit", 100))

    @_action("search_products", defaults={"query": "", "limit": 100})
    def _do_search_products(self, params: Dict[str, Any]) -> Any:
        return self.products.search_products(query=params.get("query", ""), limit=params.get("limit", 100))

    @_action("update_price")
    def _do_update_price(self, params: Dict[str, Any]) -> Any:
        return self.products.update_price(nm_id=params["nm_id"], price=params["price"], discount=params.get("discount"))

    @_action("revenue_report", defaults={"days": 30})
    def _do_revenue_report(self, params: Dict[str, Any]) -> Any:
        return self.analytics.calculate_revenue(days=params.get("days", 30))

    @_action("top_products", defaults={"days": 30, "limit": 10})
    def _do_top_products(self, params: Dict[str, Any]) -> Any:
        return self.analytics.get_top_products(days=params.get("days", 30), limit=params.get("limit", 10))

    @_action("check_stocks")
    def _do_check_stocks(self, params: Dict[str, Any]) -> Any:
        warehouses = self.inventory.get_warehouses()
        if warehouses:
            return self.inventory.get_stocks(warehouse_id=warehouses[0]["id"])
        return []

    @_action("list_campaigns")
    def _do_list_campaigns(self, params: Dict[str, Any]) -> Any:
        return self.advertising.get_campaigns()

    @_action("list_orders", defaults={"limit": 50})
    def _do_list_orders(self, params: Dict[str, Any]) -> Any:
        return self.orders.get_new_orders(limit=params.get("limit", 50))

    @_action("new_orders", defaults={"limit": 50})
    def _do_new_orders(self, params: Dict[str, Any]) -> Any:
        return self.orders.get_new_orders(limit=params.get("limit", 50))

    @_action("pause_campaign")
    def _do_pause_campaign(self, params: Dict[str, Any]) -> Any:
        campaign_id = params.get("campaign_id", 0)
        if not campaign_id:
            return {"error": "Укажите ID кампании в запросе"}
        return {"success": self.advertising.pause_campaign(campaign_id)}

    @_action("start_campaign")
    def _do_start_campaign(self, params: Dict[str, Any]) -> Any:
        campaign_id = params.get("campaign_id", 0)
        if not campaign_id:
            return {"error": "Укажите ID кампании в запросе"}
        return {"success": self.advertising.start_campaign(campaign_id)}

    @_action("update_bid")
    def _do_update_bid(self, params: Dict[str, Any]) -> Any:
        campaign_id = params.get("campaign_id", 0)
        bid = params.get("bid", 0)
        if not campaign_id or not bid:
            return {"error": "Укажите ID кампании и ставку"}
        return {"success": self.advertising.update_bid(campaign_id, int(bid))}

    @_action("cancel_order")
    def _do_cancel_order(self, params: Dict[str, Any]) -> Any:
        return {"info": "Отмена заказов выполняется в личном кабинете WB → Продажи → FBS."}

    # ------------------------------------------------------------------
    # Основная логика
    # ------------------------------------------------------------------

        def execute(self, query: str) -> Any:
            logger.info("Запрос: %s", query)
            query_lower = query.lower()
            
            # Специальный обработчик для объяснения цен (JVO Logic)
            if any(word in query_lower for word in ["почему", "объясни", "причина", "логика"]) and "цен" in query_lower:
                import re
                numbers = re.findall(r'\d+', query)
                if numbers:
                    nm_id = int(numbers[0])
                    return self.explain_pricing(nm_id)
                return {"error": "Пожалуйста, укажите артикул (nmID) товара, чтобы я мог объяснить логику цены."}
    
            action_info = self._analyzer.analyze(query)
            action = action_info["action"]
            params = self._extract_params(query, action)
            
            try:
                result = self._execute_action(action, params)
                self.last_result = result
                self._print_result(action, result, params)
                return result
            except Exception as e:
                logger.error("Ошибка выполнения: %s", e)
                return None
    
        def explain_pricing(self, nm_id: int) -> Dict[str, Any]:
            """
            Объяснить ценообразование для товара: собрать контекст через PricingEngine,
            прогнать все стратегии (включая JvoAutoPilotStrategy) и вернуть объяснение.
            """
            from pricing_strategy import (
                PricingEngine,
                JvoAutoPilotStrategy,
                StockStrategy,
                TurnoverStrategy,
                ConversionStrategy,
            )
    
            # Подгружаем себестоимость из БД
            cost_prices = {}
            try:
                import sqlite3
                from pathlib import Path
                db_path = Path(__file__).parent / "wb_cache.db"
                with sqlite3.connect(db_path) as conn:
                    cursor = conn.execute("SELECT nm_id, purchase_price FROM product_costs WHERE nm_id = ?", (nm_id,))
                    row = cursor.fetchone()
                    if row:
                        cost_prices[row[0]] = row[1]
            except: pass
    
            engine = PricingEngine(
                products_mgr=self.products,
                analytics_mgr=self.analytics,
                inventory_mgr=self.inventory,
                strategies=[
                    JvoAutoPilotStrategy(cost_prices=cost_prices, min_margin_rub=150.0),
                    StockStrategy(),
                    TurnoverStrategy(),
                    ConversionStrategy(),
                ],
            )
    
            # Собираем контекст только для одного товара (быстрее)
            contexts = engine._build_contexts()
            ctx = next((c for c in contexts if c.nm_id == nm_id), None)
            if ctx is None:
                return {"error": f"Товар nmID={nm_id} не найден в вашем каталоге"}
    
            winning_action = None
            for strategy in engine.strategies:
                action = strategy.evaluate(ctx)
                if action and winning_action is None:
                    winning_action = action
    
            return {
                "nm_id": nm_id,
                "title": ctx.title,
                "vendor_code": ctx.vendor_code,
                "current_state": {
                    "retail_price": ctx.current_price,
                    "discount_pct": ctx.current_discount,
                    "buyer_price": ctx.discounted_price,
                    "stock_total": ctx.stock_total,
                    "days_of_stock": ctx.days_of_stock,
                    "avg_daily_orders": round(ctx.avg_daily_orders, 2),
                    "avg_logistics": ctx.avg_logistics,
                },
                "explanation": (
                    winning_action.reason
                    if winning_action
                    else "Текущая цена оптимальна согласно всем активным стратегиям JVO."
                ),
                "recommendation": (
                    f"Рекомендуется: {winning_action.new_price} руб (скидка {winning_action.new_discount}%)"
                    if winning_action else "Изменений не требуется."
                )
            }
        def _execute_action(self, action: str, params: Dict[str, Any]) -> Any:
        handler = self._actions.get(action)
        if handler is None:
            return {"error": f"Action {action} not registered. Available: {list(self._actions.keys())}"}
        # Мержим дефолты из декоратора с извлечёнными параметрами
        merged = {**self._action_defaults.get(action, {}), **params}
        return handler(merged)

    def _extract_params(self, query: str, action: str) -> Dict[str, Any]:
        params = {}
        numbers = re.findall(r'\d+', query)

        if action == "update_price" and len(numbers) >= 2:
            params["nm_id"] = int(numbers[0])
            params["price"] = float(numbers[1])
        elif action == "search_products":
            params["query"] = query.split()[-1]
        elif action in ("pause_campaign", "start_campaign", "list_campaigns"):
            if numbers:
                params["campaign_id"] = int(numbers[0])
        elif action == "update_bid" and len(numbers) >= 2:
            params["campaign_id"] = int(numbers[0])
            params["bid"] = int(numbers[1])
        elif action == "update_bid" and len(numbers) == 1:
            params["campaign_id"] = int(numbers[0])
        else:
            params["days"] = 30
            params["limit"] = 10
        return params

    def _print_result(self, action: str, result: Any, params: Dict[str, Any]):
        if not result:
            logger.info("Результат пуст")
            return

        if isinstance(result, list):
            logger.info("Найдено %d записей", len(result))
            for i, item in enumerate(result[:5], 1):
                # Handle both Pydantic models and dicts
                if isinstance(item, BaseModel):
                    logger.info("%d. %s", i, item.model_dump_json())
                else:
                    logger.info("%d. %s", i, item)
        elif isinstance(result, BaseModel):
            logger.info("Результат: %s", result.model_dump_json(indent=2))
        else:
            logger.info("Результат: %s", result)
