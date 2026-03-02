"""
pricing_strategy.py — движок автоматического ценообразования.

Архитектура:
  PricingContext   — снимок данных по одному товару (цена, остаток, продажи)
  PriceAction      — решение: новая цена + причина
  PricingStrategy  — базовый класс стратегии
  StockStrategy    — цена на основе уровня остатков
  ConversionStrategy — цена на основе скорости продаж / дней без продаж
  MarginStrategy   — цена на основе целевой маржи (нужна себестоимость)
  SeasonStrategy   — скидка / наценка в заданный период дат
  PricingEngine    — оркестратор: собирает данные, оценивает стратегии, применяет цены

Использование:
    from pricing_strategy import PricingEngine, StockStrategy, ConversionStrategy

    engine = PricingEngine(
        products_mgr=agent.products,
        analytics_mgr=agent.analytics,
        inventory_mgr=agent.inventory,
        strategies=[
            StockStrategy(low_threshold=10, low_markup=0.10, high_threshold=200, high_discount=5),
            ConversionStrategy(no_sales_days=7, discount_delta=5, max_discount=50),
        ]
    )

    actions = engine.run(dry_run=True)   # проверить без применения
    actions = engine.run(dry_run=False)  # применить реально
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Контекст и действие
# ---------------------------------------------------------------------------

@dataclass
class PricingContext:
    """Снимок данных по одному товару для оценки стратегий."""
    nm_id: int
    vendor_code: str
    title: str
    current_price: float          # цена без скидки (розничная)
    current_discount: int         # текущая скидка в %
    stock_total: int              # суммарный остаток FBO + FBS
    avg_daily_orders: float       # среднее число заказов в день за 30 дней
    days_without_sales: int       # дней подряд без продаж
    revenue_30d: float            # выручка за 30 дней, руб.
    avg_logistics: float = 0.0    # средняя стоимость логистики за единицу
    tax_percent: float = 6.0      # процент налога (УСН)
    wb_commission_pct: float = 15.0 # примерный % комиссии WB для категории
    competitor_price: Optional[float] = None # цена основного конкурента

    @property
    def discounted_price(self) -> float:
        """Цена покупателя после скидки."""
        return round(self.current_price * (1 - self.current_discount / 100), 2)

    @property
    def days_of_stock(self) -> float:
        """
        Оборачиваемость: сколько дней хватит текущего запаса при текущей скорости продаж.
        """
        if self.stock_total <= 0:
            return 0.0
        if self.avg_daily_orders <= 0:
            return float("inf")
        return round(self.stock_total / self.avg_daily_orders, 1)

    @property
    def predicted_out_of_stock_days(self) -> Optional[int]:
        """Через сколько полных дней товар закончится (прогноз)."""
        days = self.days_of_stock
        if days == float("inf"):
            return None
        return int(days)


@dataclass
class PriceAction:
    """Решение об изменении цены для одного товара."""
    nm_id: int
    vendor_code: str
    title: str
    old_price: float
    old_discount: int
    new_price: float
    new_discount: int
    reason: str
    strategy_name: str
    applied: bool = False         # True после фактической отправки в API


# ---------------------------------------------------------------------------
# Базовый класс стратегии
# ---------------------------------------------------------------------------

class PricingStrategy(ABC):
    """
    Базовый класс. Каждая стратегия принимает PricingContext
    и возвращает PriceAction или None (если изменений не нужно).
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Название стратегии для логов."""
        ...

    @abstractmethod
    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:
        """
        Оценить контекст и предложить изменение цены.

        Returns:
            PriceAction — если нужно изменить цену.
            None — если текущая цена оптимальна.
        """
        ...

    def _make_action(
        self,
        ctx: PricingContext,
        new_price: float,
        new_discount: int,
        reason: str,
    ) -> Optional[PriceAction]:
        """Вспомогательный метод: создать PriceAction только если цена/скидка изменились."""
        new_price = round(new_price)
        new_discount = max(0, min(95, new_discount))  # WB ограничение: 0–95%

        if new_price == round(ctx.current_price) and new_discount == ctx.current_discount:
            return None

        return PriceAction(
            nm_id=ctx.nm_id,
            vendor_code=ctx.vendor_code,
            title=ctx.title,
            old_price=ctx.current_price,
            old_discount=ctx.current_discount,
            new_price=new_price,
            new_discount=new_discount,
            reason=reason,
            strategy_name=self.name,
        )


# ---------------------------------------------------------------------------
# Стратегия 1: По уровню остатков
# ---------------------------------------------------------------------------

class StockStrategy(PricingStrategy):
    """
    Управление ценой в зависимости от остатка FBO:

      - Мало товара (< low_threshold)  → наценка на low_markup %
      - Много товара (> high_threshold) → скидка на high_discount %

    Пример:
        StockStrategy(low_threshold=10, low_markup=0.10,
                      high_threshold=200, high_discount=5)
        При остатке < 10 шт: цена × 1.10
        При остатке > 200 шт: скидка +5%
    """

    def __init__(
        self,
        low_threshold: int = 10,
        low_markup: float = 0.10,
        high_threshold: int = 150,
        high_discount: int = 5,
    ):
        self.low_threshold = low_threshold
        self.low_markup = low_markup          # доля: 0.10 = +10%
        self.high_threshold = high_threshold
        self.high_discount = high_discount    # процент скидки: 5 = 5%

    @property
    def name(self) -> str:
        return "StockStrategy"

    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:
        if ctx.stock_total < self.low_threshold:
            new_price = ctx.current_price * (1 + self.low_markup)
            reason = (
                f"Остаток FBO+FBS {ctx.stock_total} шт < {self.low_threshold} шт → "
                f"наценка +{int(self.low_markup * 100)}%"
            )
            return self._make_action(ctx, new_price, ctx.current_discount, reason)

        if ctx.stock_total > self.high_threshold:
            new_discount = ctx.current_discount + self.high_discount
            reason = (
                f"Остаток FBO+FBS {ctx.stock_total} шт > {self.high_threshold} шт → "
                f"скидка +{self.high_discount}%"
            )
            return self._make_action(ctx, ctx.current_price, new_discount, reason)

        return None


# ---------------------------------------------------------------------------
# Стратегия 2: По оборачиваемости (скорость заказов × остаток)
# ---------------------------------------------------------------------------

class TurnoverStrategy(PricingStrategy):
    """
    Ценообразование на основе оборачиваемости склада.

    Оборачиваемость = stock_total / avg_daily_orders (дней запаса).

    Логика:
      - Мало дней запаса (< understock_days) → товар разбирают быстро,
        поднять цену на markup %
      - Много дней запаса (> overstock_days) → товар залёживается,
        добавить скидку на discount_delta %

    Почему лучше чистого остатка:
      100 шт при 10 заказов/день = 10 дней → нужно поднять цену
      100 шт при 0.5 заказа/день = 200 дней → нужна скидка
      10 шт при 0.1 заказа/день  = 100 дней → цену трогать не нужно

    Пример:
        TurnoverStrategy(understock_days=7,  markup=0.10,
                         overstock_days=60,  discount_delta=7)
    """

    def __init__(
        self,
        understock_days: int = 7,
        markup: float = 0.10,
        overstock_days: int = 60,
        discount_delta: int = 7,
        max_discount: int = 60,
    ):
        self.understock_days = understock_days
        self.markup          = markup
        self.overstock_days  = overstock_days
        self.discount_delta  = discount_delta
        self.max_discount    = max_discount

    @property
    def name(self) -> str:
        return "TurnoverStrategy"

    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:
        days = ctx.days_of_stock

        if days == 0:
            return None  # нет товара — не трогаем цену

        if days < self.understock_days:
            new_price = ctx.current_price * (1 + self.markup)
            reason = (
                f"Запас на {days:.1f} дн < {self.understock_days} дн "
                f"({ctx.stock_total} шт / {ctx.avg_daily_orders:.1f} зак/день) → "
                f"наценка +{int(self.markup * 100)}%"
            )
            return self._make_action(ctx, new_price, ctx.current_discount, reason)

        if days > self.overstock_days:
            new_discount = min(ctx.current_discount + self.discount_delta, self.max_discount)
            reason = (
                f"Запас на {days:.1f} дн > {self.overstock_days} дн "
                f"({ctx.stock_total} шт / {ctx.avg_daily_orders:.1f} зак/день) → "
                f"скидка +{self.discount_delta}%"
            )
            return self._make_action(ctx, ctx.current_price, new_discount, reason)

        return None


# ---------------------------------------------------------------------------
# Стратегия 3: По скорости продаж / дням без продаж
# ---------------------------------------------------------------------------

class ConversionStrategy(PricingStrategy):
    """
    Управление ценой на основе активности продаж:

      - Нет продаж N дней → снизить скидку на discount_delta %
      - Высокая скорость продаж (avg_daily_orders > fast_threshold) → поднять цену

    Пример:
        ConversionStrategy(no_sales_days=7, discount_delta=5, max_discount=50,
                           fast_threshold=5.0, fast_markup=0.05)
        Нет продаж 7 дней → скидка +5% (но не более 50%)
        > 5 заказов/день → цена +5%
    """

    def __init__(
        self,
        no_sales_days: int = 7,
        discount_delta: int = 5,
        max_discount: int = 50,
        fast_threshold: float = 5.0,
        fast_markup: float = 0.05,
    ):
        self.no_sales_days = no_sales_days
        self.discount_delta = discount_delta
        self.max_discount = max_discount
        self.fast_threshold = fast_threshold
        self.fast_markup = fast_markup

    @property
    def name(self) -> str:
        return "ConversionStrategy"

    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:
        if ctx.days_without_sales >= self.no_sales_days and ctx.stock_total > 0:
            new_discount = min(ctx.current_discount + self.discount_delta, self.max_discount)
            reason = (
                f"Нет продаж {ctx.days_without_sales} дней → "
                f"скидка +{self.discount_delta}% (итого {new_discount}%)"
            )
            return self._make_action(ctx, ctx.current_price, new_discount, reason)

        if ctx.avg_daily_orders >= self.fast_threshold:
            new_price = ctx.current_price * (1 + self.fast_markup)
            reason = (
                f"Высокий спрос: {ctx.avg_daily_orders:.1f} заказов/день → "
                f"наценка +{int(self.fast_markup * 100)}%"
            )
            return self._make_action(ctx, new_price, ctx.current_discount, reason)

        return None


# ---------------------------------------------------------------------------
# Стратегия 3: По целевой марже
# ---------------------------------------------------------------------------

class MarginStrategy(PricingStrategy):
    """
    Устанавливает цену так, чтобы обеспечить целевую маржу после комиссии WB.

    Формула: price = cost_price / (1 - target_margin - wb_commission)
    Если рассчитанная цена выше/ниже текущей на tolerance — обновить.

    Пример:
        MarginStrategy(
            cost_prices={123456: 500, 789012: 300},  # себестоимость по nmID
            target_margin=0.25,   # 25% маржи
            wb_commission=0.15,   # 15% комиссия WB
            tolerance=0.05        # менять цену только если отклонение > 5%
        )
    """

    def __init__(
        self,
        cost_prices: Dict[int, float],
        target_margin: float = 0.20,
        wb_commission: float = 0.15,
        tolerance: float = 0.05,
    ):
        self.cost_prices = cost_prices
        self.target_margin = target_margin
        self.wb_commission = wb_commission
        self.tolerance = tolerance

    @property
    def name(self) -> str:
        return "MarginStrategy"

    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:
        cost = self.cost_prices.get(ctx.nm_id)
        if cost is None:
            return None  # нет данных о себестоимости — пропускаем

        denominator = 1 - self.target_margin - self.wb_commission
        if denominator <= 0:
            logger.warning(
                "MarginStrategy: некорректные параметры для nmID %d "
                "(target_margin=%.2f, wb_commission=%.2f)",
                ctx.nm_id, self.target_margin, self.wb_commission,
            )
            return None

        target_price = cost / denominator
        deviation = abs(target_price - ctx.current_price) / ctx.current_price

        if deviation > self.tolerance:
            reason = (
                f"Себестоимость {cost} руб, целевая маржа {int(self.target_margin * 100)}% → "
                f"целевая цена {round(target_price)} руб "
                f"(отклонение {int(deviation * 100)}%)"
            )
            return self._make_action(ctx, target_price, ctx.current_discount, reason)

        return None


# ---------------------------------------------------------------------------
# Стратегия 4: Сезонная / по дате
# ---------------------------------------------------------------------------

@dataclass
class SeasonPeriod:
    """Один сезонный период: диапазон дат и действие."""
    name: str
    date_from: str          # "MM-DD", например "11-20"
    date_to: str            # "MM-DD", например "12-05"
    discount_add: int = 0   # добавить % скидки (положительное = скидка)
    price_mult: float = 1.0 # умножить цену (1.1 = +10%, 0.9 = −10%)


class SeasonStrategy(PricingStrategy):
    """
    Применяет ценовые изменения в заданные периоды (например, распродажи WB).

    Пример:
        SeasonStrategy(periods=[
            SeasonPeriod("Чёрная пятница", "11-20", "12-05", discount_add=10),
            SeasonPeriod("Новый год",       "12-20", "01-05", discount_add=15),
            SeasonPeriod("Вне сезона",      "02-01", "03-15", price_mult=1.10),
        ])
    """

    def __init__(self, periods: List[SeasonPeriod]):
        self.periods = periods

    @property
    def name(self) -> str:
        return "SeasonStrategy"

    def _is_active(self, period: SeasonPeriod) -> bool:
        """Проверить, активен ли период сегодня (поддерживает переход через год)."""
        today = datetime.now()
        year = today.year
        fmt = "%Y-%m-%d"

        try:
            d_from = datetime.strptime(f"{year}-{period.date_from}", fmt)
            d_to   = datetime.strptime(f"{year}-{period.date_to}",   fmt)
        except ValueError:
            logger.warning("SeasonStrategy: неверный формат даты в периоде '%s'", period.name)
            return False

        if d_from <= d_to:
            return d_from <= today <= d_to
        else:
            # переход через год: например 12-20 → 01-05
            return today >= d_from or today <= d_to

    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:
        for period in self.periods:
            if not self._is_active(period):
                continue

            new_price    = ctx.current_price * period.price_mult
            new_discount = ctx.current_discount + period.discount_add
            reason = f"Сезонный период «{period.name}»"
            action = self._make_action(ctx, new_price, new_discount, reason)
            if action:
                return action  # применяем первый подходящий период

        return None


# ---------------------------------------------------------------------------
# Стратегия 5: JvoAutoPilot — защита маржи + автоматический контроль стока
# ---------------------------------------------------------------------------

class JvoAutoPilotStrategy(PricingStrategy):
    """
    Комбинированная стратегия автопилота с защитой маржи и контролем оборачиваемости.

    Правила (проверяются в порядке приоритета):

    1. **Защита минимальной маржи**: цена покупателя никогда не опускается ниже
       ``cost_price + min_margin``. Если текущая цена уже нарушает это — поднять её.

    2. **Предотвращение стокаута**: если запас < ``understock_days`` (по умолчанию 7) →
       поднять розничную цену на ``markup`` %.

    3. **Разгрузка склада**: если запас > ``overstock_days`` (по умолчанию 30) И
       продажи замедляются (``days_without_sales >= slowdown_days``) →
       увеличить скидку на ``discount_delta`` % (но не ниже маржинального пола).

    4. **Ограждение min_price / max_price**: итоговая цена покупателя (после скидки)
       всегда остаётся в диапазоне ``[min_price, max_price]``.

    Args:
        cost_price:      Себестоимость товара, руб.
        min_margin:      Минимальная абсолютная наценка над себестоимостью, руб.
        min_price:       Нижняя граница цены покупателя (discounted_price), руб. или None.
        max_price:       Верхняя граница цены покупателя (discounted_price), руб. или None.
        understock_days: Запас меньше N дней → поднять цену (по умолчанию 7).
        markup:          Наценка при дефиците, доля: 0.10 = +10% (по умолчанию 0.10).
        overstock_days:  Запас больше N дней + замедление продаж → скидка (по умолчанию 30).
        slowdown_days:   Дней без продаж, при которых считаем продажи замедленными
                         (по умолчанию 3).
        discount_delta:  Шаг скидки при затоваривании, % (по умолчанию 5).
        max_discount:    Максимально допустимая скидка, % (по умолчанию 60).

    Пример::

        JvoAutoPilotStrategy(
            cost_price=400,
            min_margin=100,          # цена покупателя никогда не ниже 500 руб
            min_price=500,
            max_price=3000,
            understock_days=7,
            markup=0.10,
            overstock_days=30,
            slowdown_days=3,
            discount_delta=5,
            max_discount=50,
        )
    """

    def __init__(
        self,
        cost_price: float,
        min_margin: float,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        understock_days: int = 7,
        markup: float = 0.10,
        overstock_days: int = 30,
        slowdown_days: int = 3,
        discount_delta: int = 5,
        max_discount: int = 60,
    ):
        if cost_price < 0:
            raise ValueError("cost_price не может быть отрицательным")
        if min_margin < 0:
            raise ValueError("min_margin не может быть отрицательным")
        if min_price is not None and max_price is not None and min_price > max_price:
            raise ValueError("min_price не может быть больше max_price")

        self.cost_price      = cost_price
        self.min_margin      = min_margin
        self.min_price       = min_price
        self.max_price       = max_price
        self.understock_days = understock_days
        self.markup          = markup
        self.overstock_days  = overstock_days
        self.slowdown_days   = slowdown_days
        self.discount_delta  = discount_delta
        self.max_discount    = max_discount

    @property
    def name(self) -> str:
        return "JvoAutoPilotStrategy"

    # ------------------------------------------------------------------
    # Вспомогательные методы
    # ------------------------------------------------------------------

    @property
    def _margin_floor(self) -> float:
        """Минимальная цена покупателя (discounted_price): себестоимость + мин. наценка."""
        return self.cost_price + self.min_margin

    def _discounted(self, price: float, discount: int) -> float:
        """Цена покупателя после скидки."""
        return price * (1 - discount / 100)

    def _price_for_discounted(self, target_discounted: float, discount: int) -> float:
        """
        Обратная функция: розничная цена, при которой цена покупателя
        равна ``target_discounted`` при заданной скидке ``discount``.
        """
        factor = 1 - discount / 100
        if factor <= 0:
            return target_discounted
        return target_discounted / factor

    def _clamp_price(self, new_price: float, discount: int) -> float:
        """
        Скорректировать розничную цену так, чтобы discounted_price
        оставалась в пределах [min_price, max_price].
        """
        discounted = self._discounted(new_price, discount)

        if self.min_price is not None and discounted < self.min_price:
            new_price = self._price_for_discounted(self.min_price, discount)
        if self.max_price is not None and discounted > self.max_price:
            new_price = self._price_for_discounted(self.max_price, discount)

        return new_price

    def _violates_floor(self, price: float, discount: int) -> bool:
        """True, если итоговая цена покупателя ниже маржинального пола."""
        return self._discounted(price, discount) < self._margin_floor

    # ------------------------------------------------------------------
    # Основной метод
    # ------------------------------------------------------------------

    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:  # noqa: C901
        # ----------------------------------------------------------------
        # Правило 1: Маржинальный пол
        # Если текущая цена покупателя уже ниже cost_price + min_margin —
        # поднять цену до пола (с учётом min/max guard).
        # ----------------------------------------------------------------
        if ctx.discounted_price < self._margin_floor:
            target_price = self._price_for_discounted(self._margin_floor, ctx.current_discount)
            target_price = self._clamp_price(target_price, ctx.current_discount)
            reason = (
                f"Цена покупателя {ctx.discounted_price:.0f} руб ниже маржинального пола "
                f"({self.cost_price:.0f} себест. + {self.min_margin:.0f} мин.наценка = "
                f"{self._margin_floor:.0f} руб) → подняли до {round(target_price)} руб"
            )
            return self._make_action(ctx, target_price, ctx.current_discount, reason)

        days = ctx.days_of_stock

        # ----------------------------------------------------------------
        # Правило 2: Предотвращение стокаута
        # Запас < understock_days → поднять цену.
        # ----------------------------------------------------------------
        if 0 < days < self.understock_days:
            new_price = ctx.current_price * (1 + self.markup)
            new_price = self._clamp_price(new_price, ctx.current_discount)

            # Проверяем, что после наценки маржинальный пол не нарушен
            # (нарушение теоретически невозможно при подъёме цены, но проверяем для надёжности)
            if self._violates_floor(new_price, ctx.current_discount):
                new_price = self._price_for_discounted(self._margin_floor, ctx.current_discount)

            reason = (
                f"Риск стокаута: запас на {days:.1f} дн < {self.understock_days} дн "
                f"({ctx.stock_total} шт / {ctx.avg_daily_orders:.1f} зак/день) → "
                f"наценка +{int(self.markup * 100)}%"
            )
            return self._make_action(ctx, new_price, ctx.current_discount, reason)

        # ----------------------------------------------------------------
        # Правило 3: Затоваривание + замедление продаж
        # Запас > overstock_days И нет продаж >= slowdown_days → скидка.
        # ----------------------------------------------------------------
        if (
            days > self.overstock_days
            and ctx.days_without_sales >= self.slowdown_days
            and ctx.stock_total > 0
        ):
            new_discount = min(ctx.current_discount + self.discount_delta, self.max_discount)

            # Не снижать цену ниже маржинального пола
            if self._violates_floor(ctx.current_price, new_discount):
                logger.debug(
                    "[%s] nmID=%d: скидка %d%% нарушила бы маржинальный пол — пропускаем",
                    self.name, ctx.nm_id, new_discount,
                )
                return None

            # Применяем guard: price при новой скидке может уйти за max_price →
            # скорректируем розничную цену вниз, сохранив скидку.
            new_price = self._clamp_price(ctx.current_price, new_discount)

            reason = (
                f"Затоваривание: запас на {days:.1f} дн > {self.overstock_days} дн, "
                f"нет продаж {ctx.days_without_sales} дн ≥ {self.slowdown_days} дн → "
                f"скидка +{self.discount_delta}% (итого {new_discount}%)"
            )
            return self._make_action(ctx, new_price, new_discount, reason)

        return None


# ---------------------------------------------------------------------------
# Стратегия 5: JVO Автопилот (Умный баланс остатков и маржи)
# ---------------------------------------------------------------------------

class JvoAutoPilotStrategy(PricingStrategy):
    """
    AI-автопилот в стиле JVO: 
    - Защищает маржу (не продает ниже порога)
    - Повышает цену при риске Out-of-Stock (< 7 дней запаса)
    - Снижает цену при затоваривании (> 30 дней запаса) и отсутствии продаж
    - Удерживает цену в рамках min_price / max_price
    """

    def __init__(
        self,
        cost_prices: Dict[int, float],    # себестоимость по nmID
        min_margin_rub: float = 100.0,    # минимальная чистая прибыль с единицы в рублях
        understock_days: int = 7,         # порог дефицита
        overstock_days: int = 30,         # порог затоваривания
        slowdown_days: int = 3,           # сколько дней без продаж считать затуханием спроса
        markup_step: float = 0.05,        # шаг повышения цены (+5%)
        discount_step: int = 3,           # шаг увеличения скидки (+3%)
        min_price: Optional[float] = None,# абсолютный минимум цены для покупателя
        max_price: Optional[float] = None # абсолютный максимум цены для покупателя
    ):
        self.cost_prices = cost_prices
        self.min_margin = min_margin_rub
        self.understock_days = understock_days
        self.overstock_days = overstock_days
        self.slowdown_days = slowdown_days
        self.markup_step = markup_step
        self.discount_step = discount_step
        self.min_p = min_price
        self.max_p = max_price

    @property
    def name(self) -> str:
        return "JvoAutoPilot"

    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:
        cost = self.cost_prices.get(ctx.nm_id, 0)
        
        # Точный расчет "ценового пола" (Цена для покупателя, ниже которой нельзя опускаться)
        # Формула: (Cost + Logistics + TargetMargin) / (1 - (Commission + Tax)/100)
        margin_target = self.min_margin
        logistics = ctx.avg_logistics
        wb_comm = ctx.wb_commission_pct
        tax = ctx.tax_percent
        
        # Знаменатель: какую часть цены мы забираем себе (после вычета комиссии и налога)
        denominator = 1 - (wb_comm / 100) - (tax / 100)
        if denominator <= 0.1: # Защита от деления на 0 или отрицательных чисел
            denominator = 0.7  # Дефолтное значение (30% на все расходы)

        price_floor = (cost + logistics + margin_target) / denominator
        if self.min_p:
            price_floor = max(price_floor, self.min_p)
        
        current_p = ctx.discounted_price
        days = ctx.days_of_stock

        # 1. ПРИОРИТЕТ: Защита от убытков (Margin Floor)
        if current_p < price_floor:
            # Расчет розничной цены (до скидки) для достижения пола
            target_retail = price_floor / (1 - ctx.current_discount / 100)
            reason = (f"Защита прибыли: {current_p:.0f} ₽ < {price_floor:.0f} ₽. "
                      f"(Расчет: {cost:.0f} зак. + {logistics:.0f} лог. + {margin_target:.0f} маржа. "
                      f"Комиссия WB: {wb_comm}%, Налог: {tax}%)")
            return self._make_action(ctx, target_retail, ctx.current_discount, reason)

        # 2. ПРИОРИТЕТ: Риск Out-of-Stock (товара слишком мало)
        if 0 < days < self.understock_days:
            new_retail = ctx.current_price * (1 + self.markup_step)
            reason = f"Риск Out-of-Stock: запас на {days:.1f} дн < {self.understock_days} дн. Повышаем цену для замедления продаж."
            return self._make_action(ctx, new_retail, ctx.current_discount, reason)

        # 3. ПРИОРИТЕТ: Ликвидация затоваривания
        if days > self.overstock_days and ctx.days_without_sales >= self.slowdown_days:
            new_discount = ctx.current_discount + self.discount_step
            # Проверяем, не уронит ли новая скидка цену ниже пола
            new_p = ctx.current_price * (1 - new_discount / 100)
            if new_p >= price_floor:
                reason = f"Затоваривание: запас на {days:.1f} дн > {self.overstock_days} дн и нет продаж {ctx.days_without_sales} дн. Стимулируем спрос."
                return self._make_action(ctx, ctx.current_price, new_discount, reason)
            else:
                logger.debug("JvoAutoPilot: пропуск скидки для nmID %d, достигнут ценовой пол.", ctx.nm_id)

        # 4. ПРИОРИТЕТ: Максимальная цена
        if self.max_p and current_p > self.max_p:
            target_retail = self.max_p / (1 - ctx.current_discount / 100)
            reason = f"Ограничение Max Price: цена {current_p} ₽ > {self.max_p} ₽"
            return self._make_action(ctx, target_retail, ctx.current_discount, reason)

        return None

# ---------------------------------------------------------------------------
# Стратегия 6: Следование за конкурентом (Competitive Pricing)
# ---------------------------------------------------------------------------

class CompetitorStrategy(PricingStrategy):
    """
    Удерживает цену на X рублей ниже конкурента, но не ниже допустимого пола.
    """
    def __init__(self, price_delta: float = 1.0):
        self.price_delta = price_delta

    @property
    def name(self) -> str:
        return "CompetitorStrategy"

    def evaluate(self, ctx: PricingContext) -> Optional[PriceAction]:
        if not ctx.competitor_price:
            return None

        target_p = ctx.competitor_price - self.price_delta
        
        # Если наша цена и так ниже или равна цели — ничего не делаем
        if ctx.discounted_price <= target_p:
            return None

        reason = f"Следование за конкурентом: цена конкурента {ctx.competitor_price} ₽. Наша цель {target_p} ₽."
        # Розничная цена (до скидки)
        target_retail = target_p / (1 - ctx.current_discount / 100)
        return self._make_action(ctx, target_retail, ctx.current_discount, reason)

# ---------------------------------------------------------------------------
# Оркестратор
# ---------------------------------------------------------------------------

class PricingEngine:
    """
    Собирает данные по всем товарам, применяет стратегии, отправляет изменения в API.

    Args:
        products_mgr:  ProductsManager (для получения цен и обновления)
        analytics_mgr: AnalyticsManager (для продаж и скорости заказов)
        inventory_mgr: InventoryManager (для остатков FBO + FBS)
        strategies:    Список стратегий в порядке приоритета.
                       Применяется первая стратегия, вернувшая действие.
        analytics_days: Горизонт анализа продаж (по умолчанию 30 дней)
    """

    def __init__(
        self,
        products_mgr,
        analytics_mgr,
        inventory_mgr,
        strategies: List[PricingStrategy],
        analytics_days: int = 30,
    ):
        self.products   = products_mgr
        self.analytics  = analytics_mgr
        self.inventory  = inventory_mgr
        self.strategies = strategies
        self.analytics_days = analytics_days

    # ------------------------------------------------------------------
    # Сбор данных
    # ------------------------------------------------------------------

    def _build_contexts(self) -> List[PricingContext]:
        """Собрать PricingContext для каждого товара."""
        logger.info("PricingEngine: сбор данных...")

        # 1. Товары с ценами
        goods = self.products.get_products_with_prices(limit=1000)
        if not goods:
            logger.warning("PricingEngine: список товаров пуст")
            return []

        nm_ids = [g["nmID"] for g in goods]

        # 2. Суммарные остатки FBO + FBS: {nmId: quantity}
        fbo_stocks = self._get_fbo_stocks_map()
        fbs_stocks = self._get_fbs_stocks_map()
        total_stocks = {
            nm_id: fbo_stocks.get(nm_id, 0) + fbs_stocks.get(nm_id, 0)
            for nm_id in set(fbo_stocks) | set(fbs_stocks)
        }

        # 3. Скорость заказов: {nm_id: avg_daily_orders}
        avg_orders_map: Dict[int, float] = {}
        try:
            avg_orders_map = self.analytics.get_avg_orders_by_nm_ids(
                nm_ids, days=self.analytics_days
            )
        except Exception as e:
            logger.warning("PricingEngine: не удалось получить скорость заказов: %s", e)

        # 4. Дни без продаж: {nm_id: days}
        days_without_sales = self._calc_days_without_sales(nm_ids)

        # 5. Выручка за 30 дней: {nm_id: revenue}
        revenue_map = self._calc_revenue_map(nm_ids)

        # 6. Средняя логистика и налоги из БД: {nm_id: {"avg_logistics": float, "tax_percent": float}}
        db_costs = self._fetch_costs_from_db(nm_ids)

        # Сборка контекстов
        contexts: List[PricingContext] = []
        for g in goods:
            nm_id    = g["nmID"]
            sizes    = g.get("sizes", [])
            price    = sizes[0].get("price", 0) if sizes else 0
            discount = g.get("discount", 0)

            ctx = PricingContext(
                nm_id=nm_id,
                vendor_code=g.get("vendorCode", ""),
                title=g.get("subjectName", g.get("vendorCode", str(nm_id))),
                current_price=float(price),
                current_discount=int(discount),
                stock_total=total_stocks.get(nm_id, 0),
                avg_daily_orders=float(avg_orders_map.get(nm_id, 0)),
                days_without_sales=days_without_sales.get(nm_id, 0),
                revenue_30d=revenue_map.get(nm_id, 0.0),
                avg_logistics=db_costs.get(nm_id, {}).get("avg_logistics", 0.0),
                tax_percent=db_costs.get(nm_id, {}).get("tax_percent", 6.0),
                competitor_price=db_costs.get(nm_id, {}).get("competitor_price"),
            )
            contexts.append(ctx)

        logger.info("PricingEngine: построено %d контекстов", len(contexts))
        return contexts

    def _fetch_costs_from_db(self, nm_ids: List[int]) -> Dict[int, dict]:
        """
        Извлечь среднюю стоимость логистики из financial_reports 
        и процент налога из product_costs для каждого nm_id.
        """
        import sqlite3
        from pathlib import Path
        
        result = {nm: {"avg_logistics": 0.0, "tax_percent": 6.0} for nm in nm_ids}
        if not nm_ids:
            return result

        db_path = Path(__file__).parent / "wb_cache.db"
        if not db_path.exists():
            return result

        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                placeholders = ",".join("?" * len(nm_ids))

                # 1. Средняя логистика (только продажи, без возвратов)
                query_log = f"""
                    SELECT nm_id, AVG(delivery) as avg_log
                    FROM financial_reports 
                    WHERE nm_id IN ({placeholders}) 
                    AND (is_return = 0 OR is_return IS NULL)
                    AND delivery > 0
                    GROUP BY nm_id
                """
                rows = conn.execute(query_log, nm_ids).fetchall()
                for row in rows:
                    nm = int(row["nm_id"])
                    if nm in result:
                        result[nm]["avg_logistics"] = round(float(row["avg_log"]), 2)

                # 2. Процент налога
                query_tax = f"""
                    SELECT nm_id, tax_percent 
                    FROM product_costs 
                    WHERE nm_id IN ({placeholders})
                """
                rows = conn.execute(query_tax, nm_ids).fetchall()
                for row in rows:
                    nm = int(row["nm_id"])
                    if nm in result and row["tax_percent"] is not None:
                        result[nm]["tax_percent"] = float(row["tax_percent"])

                # 3. Цены конкурентов
                query_comp = f"SELECT nm_id, price FROM competitor_prices WHERE nm_id IN ({placeholders})"
                rows = conn.execute(query_comp, nm_ids).fetchall()
                for row in rows:
                    nm = int(row["nm_id"])
                    if nm in result:
                        result[nm]["competitor_price"] = float(row["price"])
        except Exception as e:
            logger.warning("PricingEngine: ошибка при получении данных из БД: %s", e)
        
        return result

    def _get_fbo_stocks_map(self) -> Dict[int, int]:
        """Остатки FBO (склад WB): {nmId: quantity}."""
        result: Dict[int, int] = {}
        try:
            stocks = self.inventory.get_fbo_stocks()
            for s in stocks:
                # Support both Stock pydantic models and raw dicts
                if hasattr(s, 'nm_id'):
                    nm_id, qty = s.nm_id, s.quantity
                else:
                    nm_id = s.get("nmId")
                    qty   = s.get("quantity") or s.get("stockCount") or 0
                if nm_id:
                    result[int(nm_id)] = result.get(int(nm_id), 0) + int(qty)
        except Exception as e:
            logger.warning("PricingEngine: ошибка получения FBO остатков: %s", e)
        return result

    def _get_fbs_stocks_map(self) -> Dict[int, int]:
        """Остатки FBS (склад продавца) по всем складам: {nmId: quantity}."""
        result: Dict[int, int] = {}
        try:
            all_wh = self.inventory.get_all_fbs_stocks()  # {warehouse_id: [stocks]}
            for stocks in all_wh.values():
                for s in stocks:
                    # Support both Stock pydantic models and raw dicts
                    if hasattr(s, 'nm_id'):
                        nm_id, qty = s.nm_id, s.quantity
                    else:
                        nm_id = s.get("nmId")
                        qty   = s.get("amount", 0)
                    if nm_id:
                        result[int(nm_id)] = result.get(int(nm_id), 0) + int(qty)
        except Exception as e:
            logger.warning("PricingEngine: ошибка получения FBS остатков: %s", e)
        return result

    def _calc_days_without_sales(self, nm_ids: List[int]) -> Dict[int, int]:
        """
        Для каждого товара — сколько дней подряд нет продаж.
        Берём продажи за 30 дней и смотрим, когда была последняя.
        """
        result: Dict[int, int] = {nm: 0 for nm in nm_ids}
        try:
            date_from = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
            sales = self.analytics.get_sales(date_from=date_from)
            last_sale_date: Dict[int, datetime] = {}

            for sale in sales:
                if sale.get("isCancel") or sale.get("isReturn"):
                    continue
                nm_id = sale.get("nmId")
                if nm_id is None:
                    continue
                nm_id = int(nm_id)
                raw_date = sale.get("date", "")[:10]
                try:
                    sale_dt = datetime.strptime(raw_date, "%Y-%m-%d")
                except ValueError:
                    continue
                if nm_id not in last_sale_date or sale_dt > last_sale_date[nm_id]:
                    last_sale_date[nm_id] = sale_dt

            today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            for nm_id in nm_ids:
                last = last_sale_date.get(nm_id)
                result[nm_id] = (today - last).days if last else 30  # нет продаж = 30 дней
        except Exception as e:
            logger.warning("PricingEngine: ошибка расчёта дней без продаж: %s", e)
        return result

    def _calc_revenue_map(self, nm_ids: List[int]) -> Dict[int, float]:
        """Выручка по nmId за 30 дней."""
        result: Dict[int, float] = {nm: 0.0 for nm in nm_ids}
        try:
            date_from = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
            sales = self.analytics.get_sales(date_from=date_from)
            for sale in sales:
                if sale.get("isCancel") or sale.get("isReturn"):
                    continue
                nm_id = sale.get("nmId")
                if nm_id is None:
                    continue
                result[int(nm_id)] = result.get(int(nm_id), 0.0) + float(sale.get("forPay", 0) or 0)
        except Exception as e:
            logger.warning("PricingEngine: ошибка расчёта выручки: %s", e)
        return result

    # ------------------------------------------------------------------
    # Оценка стратегий
    # ------------------------------------------------------------------

    def _evaluate(self, contexts: List[PricingContext]) -> List[PriceAction]:
        """Применить стратегии к каждому контексту, вернуть список действий."""
        actions: List[PriceAction] = []
        for ctx in contexts:
            if ctx.current_price <= 0:
                continue
            for strategy in self.strategies:
                action = strategy.evaluate(ctx)
                if action:
                    logger.debug(
                        "[%s] nmID=%d %s: %s → цена %d (скидка %d%%)",
                        action.strategy_name, ctx.nm_id, ctx.vendor_code,
                        action.reason, action.new_price, action.new_discount,
                    )
                    actions.append(action)
                    break  # первая сработавшая стратегия побеждает
        return actions

    # ------------------------------------------------------------------
    # Применение
    # ------------------------------------------------------------------

    def _apply(self, actions: List[PriceAction]) -> None:
        """Отправить изменения цен в API пачками по 1000."""
        if not actions:
            return

        payload = [
            {"nmID": a.nm_id, "price": int(a.new_price), "discount": a.new_discount}
            for a in actions
        ]

        batch_size = 1000
        for i in range(0, len(payload), batch_size):
            batch = payload[i:i + batch_size]
            try:
                result = self.products.update_multiple_prices(batch)
                upload_id = result.get("data", {}).get("uploadID", "?")
                logger.info(
                    "PricingEngine: отправлено %d изменений цен, uploadID=%s",
                    len(batch), upload_id,
                )
                # отмечаем успешно применённые
                for a in actions[i:i + batch_size]:
                    a.applied = True
            except Exception as e:
                logger.error("PricingEngine: ошибка применения цен: %s", e, exc_info=True)

    # ------------------------------------------------------------------
    # Основной метод
    # ------------------------------------------------------------------

    def run(self, dry_run: bool = True) -> List[PriceAction]:
        """
        Запустить цикл переоценки.

        Args:
            dry_run: True — только рассчитать, не отправлять в API.
                     False — рассчитать И применить изменения.

        Returns:
            Список PriceAction с предложенными / применёнными изменениями.
        """
        logger.info("PricingEngine.run(dry_run=%s) — стратегии: %s",
                    dry_run, [s.name for s in self.strategies])

        contexts = self._build_contexts()
        if not contexts:
            logger.warning("PricingEngine: нет товаров для переоценки")
            return []

        actions = self._evaluate(contexts)
        logger.info("PricingEngine: %d товаров требуют изменения цены", len(actions))

        if not dry_run:
            self._apply(actions)

        return actions

    def summary(self, actions: List[PriceAction]) -> str:
        """Текстовый отчёт по результатам run()."""
        if not actions:
            return "Изменений цен не требуется."

        lines = [f"Рекомендации по ценам ({len(actions)} товаров):\n"]
        for a in actions:
            status = "✅ применено" if a.applied else "📋 рекомендация"
            lines.append(
                f"  {status} | {a.vendor_code} (nmID {a.nm_id})\n"
                f"    Цена: {a.old_price:.0f} → {a.new_price:.0f} руб | "
                f"Скидка: {a.old_discount}% → {a.new_discount}%\n"
                f"    Причина: {a.reason}\n"
                f"    Стратегия: {a.strategy_name}\n"
            )
        return "\n".join(lines)
