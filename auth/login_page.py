from datetime import datetime

import streamlit as st

from auth.auth import authenticate, get_player_name, normalize_email


def show_login_page():
    st.title("GOAM Admin Login")
    st.markdown(
        '<style>[data-testid="stForm"] { max-width: 80ch; }</style>',
        unsafe_allow_html=True,
    )
    with st.form("login"):
        email = st.text_input("Email Address")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Login")
    if not submitted:
        return
    if not email.strip() or not password:
        st.error("Please enter both email and password.")
        return
    user, error = authenticate(email, password)
    if error:
        st.error(error)
        return
    email = normalize_email(email)
    st.session_state.update(
        authenticated=True,
        email=email,
        role=user["role"],
        player_name=get_player_name(email, user),
        last_activity=datetime.now(),
        page="profile",
    )
    st.rerun()
