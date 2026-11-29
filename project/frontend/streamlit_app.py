"""First version of the frontend: a streaming refinement chat."""

import os
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from api_client import ChatClientError, ChatStream

load_dotenv(Path(__file__).with_name(".env"))
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8001")
# Secret: never show it, log it or put it in st.session_state
BACKEND_API_KEY = os.getenv("BACKEND_API_KEY", "").strip()

st.set_page_config(page_title="Software Estimator")
st.title("Software Estimator")

# The backend only accepts printable ASCII keys, and other text cannot go in a header
if not (
    BACKEND_API_KEY and BACKEND_API_KEY.isascii() and BACKEND_API_KEY.isprintable()
):
    st.error(
        "BACKEND_API_KEY is missing or invalid. Set it to the backend's key and "
        "restart the app."
    )
    st.stop()

# messages: what is shown on screen. The backend keeps the conversation itself, under
# session_id, which is None until the first reply arrives.
st.session_state.setdefault("messages", [])
st.session_state.setdefault("session_id", None)
st.session_state.setdefault("context_ready", False)

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        if message.get("is_error"):
            st.error(message["content"])
        else:
            st.markdown(message["content"])

if st.session_state.context_ready:
    placeholder = "The project context is ready. Reload the page to start over."
elif st.session_state.session_id:
    placeholder = "Answer the questions"
else:
    placeholder = "Paste a meeting transcript"

if prompt := st.chat_input(placeholder, disabled=st.session_state.context_ready):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    stream = ChatStream(
        API_BASE_URL, prompt, st.session_state.session_id, api_key=BACKEND_API_KEY
    )

    with st.chat_message("assistant"):
        try:
            reply = st.write_stream(stream)
        except ChatClientError as exc:
            # The backend saved nothing, so the same message can be sent again
            error = str(exc)
            if exc.code in ("session_not_found", "session_closed"):
                st.session_state.session_id = None
                error += " Paste the transcript again."
            st.error(error)
            st.session_state.messages.append(
                {"role": "assistant", "content": error, "is_error": True}
            )
        else:
            st.session_state.messages.append({"role": "assistant", "content": reply})
            st.session_state.last_final = stream.final
            st.session_state.session_id = stream.final["session_id"]
            st.session_state.context_ready = stream.final["status"] == "context"
    # Redraws the input with the placeholder for the new state
    st.rerun()
