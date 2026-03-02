import streamlit as st
import json
import logging
from pydantic import BaseModel

logger = logging.getLogger(__name__)

def render_chat_page():
    """Отрисовка страницы AI чата"""
    st.markdown("<div class='main-header'>💬 AI Ассистент Wildberries</div>", unsafe_allow_html=True)

    # Initialize chat history if not present
    if "chat_history" not in st.session_state:
        st.session_state.chat_history = []
        # Add welcome message
        st.session_state.chat_history.append({
            'role': 'bot', 
            'content': "Привет! Я твой AI-ассистент по маркетплейсам. Я могу помочь проанализировать продажи, найти товары или изменить цены. Что тебя интересует?"
        })

    # Render chat bubbles
    for message in st.session_state.chat_history:
        role = "Вы" if message['role'] == 'user' else "AI"
        css_class = "chat-user" if message['role'] == 'user' else "chat-bot"
        st.markdown(
            f"<div class='chat-message {css_class}'><b>{role}:</b></div>",
            unsafe_allow_html=True,
        )
        st.markdown(message['content'])

    # Input area
    st.markdown("---")
    user_input = st.text_input(
        "Ваш запрос к ИИ:",
        placeholder="Напр: Какая выручка за последнюю неделю?",
        key="chat_input_field",
    )

    col_send, col_clear = st.columns([1, 4])
    
    if col_send.button("🚀 Отправить", type="primary"):
        if user_input:
            if 'agent' not in st.session_state or st.session_state.agent is None:
                st.error("⚠️ Сначала добавьте магазин на главной странице, чтобы я мог получить доступ к вашим данным.")
                return

            st.session_state.chat_history.append({'role': 'user', 'content': user_input})
            with st.spinner("Думаю..."):
                try:
                    # Execute agent query
                    result = st.session_state.agent.execute(user_input)
                    response = _format_chat_response(result)
                    st.session_state.chat_history.append({'role': 'bot', 'content': response})
                except Exception as e:
                    logger.error(f"Chat execution error: {e}")
                    st.session_state.chat_history.append({
                        'role': 'bot', 
                        'content': f"❌ Произошла ошибка при выполнении запроса: {str(e)}"
                    })
            st.rerun()

    if col_clear.button("🗑 Очистить историю"):
        st.session_state.chat_history = []
        st.rerun()


def _format_chat_response(result) -> str:
    """Форматирование ответа агента в читаемый markdown."""
    if result is None:
        return "Не удалось получить данные. Пожалуйста, проверьте подключение к API Wildberries."

    try:
        if isinstance(result, dict):
            if "error" in result:
                return f"❌ Ошибка: {result['error']}"
            if "info" in result:
                return result['info']
            return f"```json\n{json.dumps(result, ensure_ascii=False, indent=2)}\n```"

        if isinstance(result, list):
            if not result:
                return "ℹ️ По вашему запросу ничего не найдено."
            
            # Formatting a list of results
            count = len(result)
            first_items = result[:5]
            
            formatted_items = []
            for item in first_items:
                if isinstance(item, BaseModel):
                    formatted_items.append(item.model_dump())
                elif hasattr(item, '__dict__'):
                    formatted_items.append(vars(item))
                else:
                    formatted_items.append(item)
            
            json_preview = json.dumps(formatted_items, ensure_ascii=False, indent=2)
            msg = f"✅ Найдено **{count}** записей. Вот первые из них:\n"
            msg += f"```json\n{json_preview}\n```"
            if count > 5:
                msg += f"\n\n_...и ещё {count - 5} объектов._"
            return msg

        return str(result)
    except Exception as e:
        logger.error(f"Response formatting error: {e}")
        return f"Данные получены, но возникла ошибка при их отображении: {str(e)}"
