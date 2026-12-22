from datetime import datetime
from pathlib import Path

import streamlit as st

from auth.auth import (
    authenticate, get_player_name, normalize_username, recover_password, register_user,
    username_from_name,
)


def show_login_page():
    st.image(str(Path(__file__).resolve().parents[1] / "assets" / "goam_logo.png"), width=180)
    st.title("GOAM Login")
    st.markdown(
        '<style>[data-testid="stForm"] { max-width: 80ch; }</style>',
        unsafe_allow_html=True,
    )
    login_tab, register_tab, recovery_tab = st.tabs(["Login", "Register", "Forgot Password"])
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
                        credential_version=user.get("credential_version"),
                        player_name=get_player_name(username, user),
                        last_activity=datetime.now(),
                        page="profile",
                    )
                    st.rerun()
    with register_tab:
        st.info("New accounts need administrator approval before you can sign in.")
        name = st.text_input(
            "Full Name", max_chars=120,
            help="Use letters and hyphens, with one space between names and surname. "
                 "Your username is created from all names.",
        )
        try:
            username_preview = username_from_name(name)
        except ValueError:
            username_preview = ""
        st.text_input("Username (preview)", value=username_preview, disabled=True)
        st.caption(
            "Enter a valid full name to see your username. If it is already taken, "
            "a number will be added; your final username is shown after registration."
        )
        with st.form("register", clear_on_submit=True):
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
                    assigned_username = register_user(name, new_password, hna_number)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.success(
                        f"Registration received. Your username is {assigned_username}. "
                        "An administrator must approve your account before you can sign in."
                    )
    with recovery_tab:
        st.info(
            "Members can reset their password using a recovery code saved from My Profile. "
            "If you don't have a code, or you are an administrator, contact an administrator."
        )
        with st.form("recover_password", clear_on_submit=True):
            recovery_username = st.text_input("Username", key="recovery_username", max_chars=120)
            recovery_code = st.text_input(
                "Recovery code", type="password", max_chars=100
            )
            recovery_password = st.text_input("New password", type="password", key="recovery_password")
            recovery_confirm = st.text_input(
                "Confirm new password", type="password", key="recovery_confirm"
            )
            recover = st.form_submit_button("Reset Password")
        if recover:
            if recovery_password != recovery_confirm:
                st.error("Passwords do not match.")
            else:
                try:
                    recover_password(recovery_username, recovery_code, recovery_password)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.success("Password reset. Sign in with your new password and create a new recovery code.")
