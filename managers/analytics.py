"""
AnalyticsManager — продвинутая аналитика и расчет прибыли.
"""

import logging
import asyncio
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from pathlib import Path

from wb_client import WildberriesAPI, API_ENDPOINTS
from cache import APICache
from models import Sale, Order

logger = logging.getLogger(__name__)

class AnalyticsManager:
    def __init__(self, api: WildberriesAPI):
        self.api = api
        self._cache = APICache(ttl=600)
        self.db_path = Path(__file__).parent.parent / "wb_cache.db"

    async def get_detailed_report_async(self, date_from: Optional[str] = None, date_to: Optional[str] = None, limit: int = 100000) -> List[Dict]:
        if not date_from:
            date_from = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
        
        cache_key = self._cache.make_key("detailed_report", date_from=date_from, date_to=date_to, limit=limit)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            response = await self.api.aget("/api/v5/supplier/reportDetailByPeriod", 
                                         params={"dateFrom": date_from, "dateTo": date_to, "limit": limit}, 
                                         base_url=API_ENDPOINTS["statistics"])
            data = response if isinstance(response, list) else []
            if data:
                self._cache.set(cache_key, data)
            return data
        except Exception as e:
            logger.error(f"Error in get_detailed_report: {e}")
            return []

    async def sync_reports_to_db(self, user_id: int, days: int = 90) -> Dict[str, Any]:
        """Загрузка детальных отчетов WB в локальную БД с привязкой к пользователю"""
        date_from = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        report_data = await self.get_detailed_report_async(date_from=date_from)
        
        saved = 0
        if report_data:
            with sqlite3.connect(self.db_path) as conn:
                for item in report_data:
                    try:
                        oper_name = item.get("supplier_oper_name", "").lower()
                        is_return = "возврат" in oper_name or "отмена" in oper_name
                        
                        conn.execute("""
                            INSERT OR REPLACE INTO financial_reports 
                            (user_id, report_date, nm_id, vendor_code, subject_name, brand_name,
                             supplier_oper_name, retail_amount, for_pay, commission,
                             delivery, storage, penalty, quantity, is_return)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            user_id, item.get("rr_dt", datetime.now().strftime("%Y-%m-%d")),
                            item.get("nm_id"), item.get("sa_name", ""),
                            item.get("subject_name", ""), item.get("brand_name", ""),
                            item.get("supplier_oper_name", ""),
                            float(item.get("retail_amount", 0) or 0),
                            float(item.get("ppvz_for_pay", 0) or 0),
                            float(item.get("ppvz_sales_commission", 0) or 0),
                            float(item.get("delivery_rub", 0) or 0),
                            float(item.get("storage_fee", 0) or 0),
                            float(item.get("penalty", 0) or 0),
                            int(item.get("quantity", 0) or 0), is_return
                        ))
                        saved += 1
                    except: continue
                conn.commit()
        return {"loaded": len(report_data), "saved": saved}

    def get_full_pnl_data(self, user_id: int, days: int = 30) -> Dict[str, Any]:
        """
        Сбор полных данных P&L (Profit and Loss) из БД.
        Объединяет данные WB и ручной ввод пользователя.
        """
        date_limit = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            
            # 1. Агрегация данных WB
            wb_stats = conn.execute("""
                SELECT 
                    SUM(retail_amount) as gross_revenue,
                    SUM(for_pay) as net_payout,
                    SUM(commission) as total_commission,
                    SUM(delivery) as total_logistics,
                    SUM(storage) as total_storage,
                    SUM(penalty) as total_penalties,
                    COUNT(*) as total_operations
                FROM financial_reports 
                WHERE user_id = ? AND report_date >= ?
            """, (user_id, date_limit)).fetchone()
            
            # 2. Расчет COGS (Себестоимость проданных товаров)
            # Берем количество продаж каждого товара и умножаем на purchase_price из product_costs
            cogs_data = conn.execute("""
                SELECT SUM(fr.quantity * pc.purchase_price) as total_cogs,
                       SUM(fr.retail_amount * (pc.tax_percent / 100)) as total_taxes
                FROM financial_reports fr
                JOIN product_costs pc ON fr.nm_id = pc.nm_id AND fr.user_id = pc.user_id
                WHERE fr.user_id = ? AND fr.report_date >= ? AND fr.is_return = 0
            """, (user_id, date_limit)).fetchone()

            # 3. Прочие расходы
            expenses = conn.execute("SELECT SUM(amount) FROM expenses WHERE user_id = ? AND date >= ?", 
                                  (user_id, date_limit)).fetchone()[0] or 0.0

        res = dict(wb_stats) if wb_stats['gross_revenue'] else {
            "gross_revenue": 0, "net_payout": 0, "total_commission": 0, 
            "total_logistics": 0, "total_storage": 0, "total_penalties": 0, "total_operations": 0
        }
        
        res["total_cogs"] = cogs_data["total_cogs"] or 0.0
        res["total_taxes"] = cogs_data["total_taxes"] or 0.0
        res["other_expenses"] = expenses
        
        # Финальный расчет чистой прибыли
        # net_payout уже включает (Выручка - Комиссия), но WB может вычитать логистику отдельно
        # Формула: net_payout - logistics - storage - penalties - cogs - taxes - other_expenses
        res["net_profit"] = (
            res["net_payout"] - 
            res["total_logistics"] - 
            res["total_storage"] - 
            res["total_penalties"] - 
            res["total_cogs"] - 
            res["total_taxes"] - 
            res["other_expenses"]
        )
        
        return res

    def get_margin_by_product(self, user_id: int, days: int = 30) -> List[Dict]:
        """
        Расчет маржинальности по каждому товару с учетом себестоимости.
        """
        date_limit = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            
            # Агрегируем данные из отчетов и джойним себестоимость
            query = """
                SELECT 
                    fr.nm_id, 
                    fr.vendor_code, 
                    fr.subject_name as name,
                    SUM(fr.retail_amount) as revenue,
                    SUM(fr.for_pay) as payout,
                    SUM(fr.delivery) as logistics,
                    SUM(fr.quantity) as quantity,
                    pc.purchase_price,
                    pc.tax_percent
                FROM financial_reports fr
                LEFT JOIN product_costs pc ON fr.nm_id = pc.nm_id AND fr.user_id = pc.user_id
                WHERE fr.user_id = ? AND fr.report_date >= ? AND fr.is_return = 0
                GROUP BY fr.nm_id
            """
            rows = conn.execute(query, (user_id, date_limit)).fetchall()
            
        result = []
        for row in rows:
            r = dict(row)
            purchase_price = r['purchase_price'] or 0.0
            tax_rate = r['tax_percent'] or 6.0
            
            # Расчет прибыли на единицу товара
            total_cogs = r['quantity'] * purchase_price
            total_taxes = r['revenue'] * (tax_rate / 100)
            
            # Чистая прибыль по товару = Выплата_от_WB - Логистика - Себестоимость - Налоги
            net_profit = r['payout'] - r['logistics'] - total_cogs - total_taxes
            
            result.append({
                "nm_id": r['nm_id'],
                "vendor_code": r['vendor_code'],
                "name": r['name'],
                "quantity": r['quantity'],
                "revenue": round(r['revenue'], 2),
                "net_profit": round(net_profit, 2),
                "margin": round((net_profit / r['revenue'] * 100), 1) if r['revenue'] > 0 else 0
            })
            
        return sorted(result, key=lambda x: x['net_profit'], reverse=True)

    # --- Sync Wrappers & Fallbacks ---
    async def _get_sales_raw_async(self, date_from: str, date_to: Optional[str] = None) -> List[Dict]:
        """Возвращает сырые dict-записи о продажах с использованием кеша."""
        cache_key = self._cache.make_key("sales_raw", date_from=date_from, date_to=date_to)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        params: Dict[str, Any] = {"dateFrom": date_from}
        if date_to:
            params["dateTo"] = date_to
            
        try:
            resp = await self.api.aget("/api/v1/supplier/sales", params=params, base_url=API_ENDPOINTS["statistics"])
            data = resp if isinstance(resp, list) else []
            if data:
                self._cache.set(cache_key, data)
            return data
        except Exception as e:
            logger.error(f"Error in _get_sales_raw_async: {e}")
            return []

    def get_sales(self, date_from: str, date_to: Optional[str] = None) -> List[Dict]:
        """Синхронная обёртка — возвращает сырые данные продаж."""
        return asyncio.run(self._get_sales_raw_async(date_from, date_to))

    def get_top_products(self, days: int = 30, limit: int = 10) -> List[Dict]:
        """Топ товаров по выручке за период."""
        date_from = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        sales = self.get_sales(date_from=date_from)
        products: Dict[int, Dict] = {}
        for sale in sales:
            nm_id = sale.get("nmId")
            if nm_id is None:
                continue
            if nm_id not in products:
                products[nm_id] = {
                    "nm_id": nm_id,
                    "name": sale.get("subject", "Unknown"),
                    "article": sale.get("supplierArticle", ""),
                    "quantity": 0,
                    "revenue": 0.0,
                }
            products[nm_id]["quantity"] += sale.get("quantity", 0) or 1
            if not (sale.get("isCancel") or sale.get("isReturn")):
                products[nm_id]["revenue"] += float(sale.get("forPay", 0) or 0)
        return sorted(products.values(), key=lambda x: x["revenue"], reverse=True)[:limit]

    def get_avg_orders_by_nm_ids(self, nm_ids: List[int], days: int = 30) -> Dict[int, float]:
        """Средняя скорость заказов в день для каждого товара за период."""
        date_from = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        sales = self.get_sales(date_from=date_from)
        counts: Dict[int, int] = {nm: 0 for nm in nm_ids}
        for sale in sales:
            nm_id = sale.get("nmId")
            if nm_id in counts and not (sale.get("isCancel") or sale.get("isReturn")):
                counts[nm_id] += sale.get("quantity", 0) or 1
        return {nm: round(count / days, 2) for nm, count in counts.items()}

    async def get_sales_async(self, **kwargs):
        """Получение продаж с кешированием на 10 минут."""
        cache_key = self._cache.make_key("sales_async", **kwargs)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return [Sale.model_validate(s) for s in cached]

        try:
            resp = await self.api.aget("/api/v1/supplier/sales", params=kwargs, base_url=API_ENDPOINTS["statistics"])
            data = resp if isinstance(resp, list) else []
            if data:
                self._cache.set(cache_key, data)
            return [Sale.model_validate(s) for s in data]
        except Exception as e:
            logger.error(f"Error in get_sales_async: {e}")
            return []

    def calculate_revenue(self, days=30):
        return asyncio.run(self.calculate_revenue_async(days))

    async def calculate_revenue_async(self, days=30):
        date_f = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        sales = await self.get_sales_async(dateFrom=date_f)
        real_sales = [s for s in sales if s.is_real_sale]
        total = sum(s.for_pay for s in real_sales)
        count = len(real_sales)
        return {
            "total_revenue": total,
            "total_sales": count,
            "average_check": total / count if count > 0 else 0,
            "period_days": days,
        }

    def calculate_revenue_detailed(self, days=30) -> Dict[str, Any]:
        return asyncio.run(self._calculate_revenue_detailed_async(days))

    async def _calculate_revenue_detailed_async(self, days=30) -> Dict[str, Any]:
        date_f = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        report = await self.get_detailed_report_async(date_from=date_f)
        sales = [r for r in report if "продажа" in r.get("supplier_oper_name", "").lower()]
        returns = [r for r in report if "возврат" in r.get("supplier_oper_name", "").lower()]
        total_revenue = sum(float(r.get("retail_amount", 0) or 0) for r in sales)
        net_revenue = sum(float(r.get("ppvz_for_pay", 0) or 0) for r in sales)
        return {
            "total_revenue": total_revenue,
            "net_revenue": net_revenue,
            "total_commission": total_revenue - net_revenue,
            "return_rate": len(returns) / len(sales) * 100 if sales else 0.0,
            "total_sales": len(sales),
            "period_days": days,
        }

    def load_and_save_reports(self, user_id: int, days: int = 90) -> Dict[str, Any]:
        return asyncio.run(self.sync_reports_to_db(user_id, days))

    def get_weekly_sales_report(self) -> Dict[str, Any]:
        return asyncio.run(self._get_weekly_sales_report_async())

    async def _get_weekly_sales_report_async(self) -> Dict[str, Any]:
        today = datetime.now()
        week_end_dt = today - timedelta(days=today.weekday() + 1)   # last Sunday
        week_start_dt = week_end_dt - timedelta(days=6)              # previous Monday
        week_start = week_start_dt.strftime("%Y-%m-%d")
        week_end = week_end_dt.strftime("%Y-%m-%d")
        sales = await self.get_sales_async(dateFrom=week_start, dateTo=week_end)
        real_sales = [s for s in sales if s.is_real_sale]
        total = sum(s.for_pay for s in real_sales)
        count = len(real_sales)
        return {
            "week_start": week_start,
            "week_end": week_end,
            "total_revenue": total,
            "total_sales": count,
            "total_returns": len(sales) - count,
            "average_check": total / count if count > 0 else 0.0,
        }

    def get_db_stats(self):
        try:
            with sqlite3.connect(self.db_path) as conn:
                res = conn.execute("SELECT COUNT(*), MIN(report_date), MAX(report_date) FROM financial_reports").fetchone()
                return {"total_records": res[0], "date_from": res[1], "date_to": res[2], "unique_products": 0}
        except: return {"total_records": 0}
