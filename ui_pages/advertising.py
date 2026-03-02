import streamlit as st
import pandas as pd
import logging

logger = logging.getLogger(__name__)

def render_advertising_page():
    """Отрисовка страницы рекламы"""
    st.markdown("<div class='main-header'>📢 Управление рекламой</div>", unsafe_allow_html=True)
    
    if 'agent' not in st.session_state or st.session_state.agent is None:
        st.warning("⚠️ Агент не инициализирован. Пожалуйста, добавьте магазин на главной странице.")
        return

    col1, col2 = st.columns([2, 1])
    with col1:
        if st.button("🔄 Загрузить/Обновить кампании", type="primary"):
            with st.spinner("Загрузка рекламных кампаний из WB..."):
                try:
                    campaigns = st.session_state.agent.advertising.get_campaigns()
                    st.session_state.adv_campaigns = campaigns if campaigns else []
                    if not st.session_state.adv_campaigns:
                        st.info("ℹ️ Рекламных кампаний не найдено.")
                except Exception as e:
                    st.error(f"❌ Ошибка загрузки кампаний: {str(e)}")
                    logger.error(f"Advertising load error: {e}")

    if 'adv_campaigns' in st.session_state and st.session_state.adv_campaigns:
        st.markdown("### 📋 Список кампаний")
        try:
            df = pd.DataFrame(st.session_state.adv_campaigns)
            st.dataframe(df, use_container_width=True)
        except Exception as e:
            st.error(f"⚠️ Ошибка отображения таблицы: {e}")
    
    st.markdown("---")
    st.markdown("### ⚙️ Быстрое управление")
    
    col_id, col_act, col_btn = st.columns([1, 1, 1])
    camp_id = col_id.number_input("ID кампании:", min_value=1, step=1, key="adv_camp_id")
    action = col_act.selectbox("Действие:", ["Запустить", "Остановить (Пауза)"], key="adv_action")
    
    if col_btn.button("🚀 Применить", type="primary", use_container_width=True):
        if camp_id:
            with st.spinner("Отправка команды на Wildberries..."):
                try:
                    if action == "Запустить":
                        result = st.session_state.agent.advertising.start_campaign(camp_id)
                    else:
                        result = st.session_state.agent.advertising.pause_campaign(camp_id)
                    
                    st.success(f"✅ Команда '{action}' успешно отправлена для ID {camp_id}!")
                    if result:
                        st.json(result)
                except Exception as e:
                    st.error(f"❌ Ошибка выполнения команды: {str(e)}")
        else:
            st.warning("⚠️ Пожалуйста, укажите корректный ID кампании.")
