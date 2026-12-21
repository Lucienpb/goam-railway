from datetime import datetime
from pathlib import Path

import streamlit as st

from auth.auth import authenticate, get_player_name, normalize_username, register_user


def show_login_page():
    st.image(str(Path(__file__).resolve().parents[1] / "assets" / "goam_logo.png"), width=180)
    st.title("GOAM Login")
    st.markdown(
        '<style>[data-testid="stForm"] { max-width: 80ch; }</style>',
        unsafe_allow_html=True,
    )
    login_tab, register_tab = st.tabs(["Login", "Register"])
    with login_tab:
        with st.form("login", clear_on_submit=True):
            username = st.text_input("Username", max_chars=120)
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Login")
        if submitted:
            if not username.strip() or not password:
                st.error("Please enter both username and password.")
            else:
                user, error = authenticate(username, password)
                if error:
                    st.error(error)
                else:
                    username = normalize_username(username)
                    st.session_state.update(
                        authenticated=True,
                        username=username,
                        role=user["role"],
                        player_name=get_player_name(username, user),
                        last_activity=datetime.now(),
                        page="profile",
                    )
                    st.rerun()
    with register_tab:
        st.info("New accounts need administrator approval before you can sign in.")
        with st.form("register", clear_on_submit=True):
            name = st.text_input("Full Name")
            register_username = st.text_input(
                "Username (Name.Surname)", key="register_username", max_chars=120
            )
            hna_number = st.text_input(
                "HNA Membership Number (optional)",
                key="register_hna_number",
                max_chars=32,
                help="Enter it as shown by HNA. Leading zeroes are preserved.",
            )
            new_password = st.text_input("Password", type="password", key="register_password")
            confirm_password = st.text_input(
                "Confirm Password", type="password", key="register_password_confirm"
            )
            register_submitted = st.form_submit_button("Create Account")
        if register_submitted:
            if new_password != confirm_password:
                st.error("Passwords do not match.")
            else:
                try:
                    assigned_username = register_user(
                        name, register_username, new_password, hna_number
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.success(
                        f"Registration received. Your username is {assigned_username}. "
                        "An administrator must approve your account before you can sign in."
                    )
