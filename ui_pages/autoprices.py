import streamlit as st
import pandas as pd
import logging
from pricing_strategy import (
    PricingEngine, StockStrategy, ConversionStrategy,
    TurnoverStrategy, MarginStrategy, SeasonStrategy, SeasonPeriod,
)

logger = logging.getLogger(__name__)

def render_autoprices_page():
    """Отрисовка страницы автоцен"""
    st.markdown("<div class='main-header'>🤖 Автоматическое ценообразование</div>", unsafe_allow_html=True)

    if 'agent' not in st.session_state or st.session_state.agent is None:
        st.warning("⚠️ Агент не инициализирован. Пожалуйста, добавьте магазин на главной странице.")
        return

    tab_strat, tab_sched, tab_hist = st.tabs(["⚙️ Стратегии", "🕐 Расписание", "📋 История"])

    with tab_strat:
        st.markdown("### 🛠 Настройка активных стратегий")
        st.info("💡 Рекомендуется сначала запустить 'Dry-run' (расчёт), проверить изменения и только потом нажимать 'Применить'.")

        with st.expander("📦 По остаткам", expanded=True):
            st.checkbox("Включить стратегию по остаткам", value=True, key="strat_stock_on")
            col_a, col_b = st.columns(2)
            col_a.number_input("Мало шт (порог ↑ цены):", value=10, key="stk_low_thr")
            col_b.number_input("Много шт (порог ↓ цены):", value=150, key="stk_high_thr")

        with st.expander("🔄 По оборачиваемости"):
            st.checkbox("Включить стратегию по оборачиваемости", value=False, key="strat_turnover_on")
            col_a, col_b = st.columns(2)
            col_a.number_input("Дефицит (дней запаса):", value=7, key="turn_under")
            col_b.number_input("Затоваривание (дней запаса):", value=60, key="turn_over")

        with st.expander("📉 По конверсии"):
            st.checkbox("Включить стратегию по конверсии", value=False, key="strat_conv_on")
            st.number_input("Дней без продаж → скидка:", value=7, key="conv_days")

        with st.expander("🚀 JVO Автопилот (Smart Balance)", expanded=True):
            st.markdown("🎯 **Автоматический баланс между маржой и остатками.**")
            st.checkbox("Включить JVO Автопилот", value=True, key="strat_jvo_on")
            col_j1, col_j2, col_j3 = st.columns(3)
            col_j1.number_input("Мин. маржа (₽/шт):", value=150, key="jvo_min_margin")
            col_j2.number_input("Дефицит (дней):", value=7, key="jvo_understock")
            col_j3.number_input("Затоваривание (дней):", value=30, key="jvo_overstock")

        st.markdown("---")
        col_run, col_apply = st.columns([1, 1])

        if col_run.button("🔍 1. Рассчитать (Dry-run)", type="secondary", use_container_width=True):
            with st.spinner("Сбор данных из API и выполнение расчётов..."):
                try:
                    strategies = []
                    
                    # Загрузка себестоимости для стратегий маржи/JVO
                    cost_prices = {}
                    try:
                        import sqlite3
                        from pathlib import Path
                        db_path = Path(__file__).parent.parent / "wb_cache.db"
                        with sqlite3.connect(db_path) as conn:
                            cursor = conn.execute("SELECT nm_id, purchase_price FROM product_costs WHERE user_id = ?", 
                                               (st.session_state.user.get('id'),))
                            cost_prices = {row[0]: row[1] for row in cursor.fetchall() if row[1]}
                    except Exception as e:
                        logger.error(f"Error loading cost prices: {e}")

                    if st.session_state.get("strat_jvo_on"):
                        from pricing_strategy import JvoAutoPilotStrategy
                        strategies.append(JvoAutoPilotStrategy(
                            cost_prices=cost_prices,
                            min_margin_rub=float(st.session_state.get("jvo_min_margin", 150)),
                            understock_days=int(st.session_state.get("jvo_understock", 7)),
                            overstock_days=int(st.session_state.get("jvo_overstock", 30)),
                        ))
                    
                    if st.session_state.get("strat_stock_on"):
                        from pricing_strategy import StockStrategy
                        strategies.append(StockStrategy(
                            low_threshold=int(st.session_state.get("stk_low_thr", 10)),
                            high_threshold=int(st.session_state.get("stk_high_thr", 150)),
                        ))
                    
                    if st.session_state.get("strat_turnover_on"):
                        from pricing_strategy import TurnoverStrategy
                        strategies.append(TurnoverStrategy(
                            understock_days=int(st.session_state.get("turn_under", 7)),
                            overstock_days=int(st.session_state.get("turn_over", 60)),
                        ))
                    
                    if st.session_state.get("strat_conv_on"):
                        from pricing_strategy import ConversionStrategy
                        strategies.append(ConversionStrategy(
                            no_sales_days=int(st.session_state.get("conv_days", 7)),
                        ))

                    if not strategies:
                        st.warning("⚠️ Пожалуйста, включите хотя бы одну стратегию.")
                    else:
                        engine = PricingEngine(
                            products_mgr=st.session_state.agent.products,
                            analytics_mgr=st.session_state.agent.analytics,
                            inventory_mgr=st.session_state.agent.inventory,
                            strategies=strategies,
                        )
                        actions = engine.run(dry_run=True)
                        st.session_state.autoprice_actions = actions if actions else []
                        
                        if st.session_state.autoprice_actions:
                            st.success(f"✅ Расчёт выполнен! Найдено рекомендаций для {len(st.session_state.autoprice_actions)} товаров.")
                        else:
                            st.info("ℹ️ Изменений цен согласно выбранным стратегиям не требуется.")
                except Exception as e:
                    st.error(f"❌ Ошибка расчёта: {str(e)}")
                    logger.error(f"Autoprice calculation error: {e}")

        if col_apply.button("✅ 2. Применить изменения на WB", type="primary", use_container_width=True):
            actions = st.session_state.get("autoprice_actions")
            if not actions:
                st.warning("⚠️ Сначала выполните расчёт (Dry-run), чтобы увидеть список изменений.")
            else:
                with st.spinner("Отправка новых цен на сервер Wildberries..."):
                    try:
                        engine = PricingEngine(
                            products_mgr=st.session_state.agent.products,
                            analytics_mgr=st.session_state.agent.analytics,
                            inventory_mgr=st.session_state.agent.inventory,
                            strategies=[],
                        )
                        # Используем публичный метод или базовый цикл если _apply не гарантирован
                        # В данной версии вызываем как есть, но с обработкой ошибок
                        engine._apply(actions)
                        st.success(f"✅ Успешно применено изменений: {len(actions)}")
                        if "autoprice_actions" in st.session_state:
                            del st.session_state.autoprice_actions
                    except Exception as e:
                        st.error(f"❌ Ошибка при применении цен: {str(e)}")

        if "autoprice_actions" in st.session_state and st.session_state.autoprice_actions:
            st.markdown("### 📋 Список предложенных изменений")
            try:
                rows = []
                for a in st.session_state.autoprice_actions:
                    rows.append({
                        "Артикул": getattr(a, 'vendor_code', 'Н/Д'),
                        "nmID": getattr(a, 'nm_id', 0),
                        "Цена сейчас": f"{getattr(a, 'old_price', 0):,.0f} ₽",
                        "Цена новая": f"{getattr(a, 'new_price', 0):,.0f} ₽",
                        "Скидка было": f"{getattr(a, 'old_discount', 0)}%",
                        "Скидка новая": f"{getattr(a, 'new_discount', 0)}%",
                        "Стратегия": getattr(a, 'strategy_name', 'Default'),
                        "Причина": getattr(a, 'reason', ''),
                    })
                st.dataframe(pd.DataFrame(rows), use_container_width=True)
            except Exception as e:
                st.error(f"⚠️ Ошибка отображения таблицы: {e}")

    with tab_sched:
        st.info("🕒 Расписание автозапуска будет доступно в следующей версии.")

    with tab_hist:
        st.info("📋 История изменений цен будет доступна в следующей версии.")
