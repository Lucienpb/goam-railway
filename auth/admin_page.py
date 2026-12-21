import streamlit as st

from auth.auth import create_user, delete_user, list_users, reset_password, update_user, verify_user


def show_admin_page(admin_username):
    st.title("User Management")
    approval_notice = st.session_state.pop("approval_notice", None)
    if approval_notice is not None:
        st.success("User approved.")

    with st.expander("Add User"):
        with st.form("create_user"):
            name = st.text_input("Full Name")
            username = st.text_input("Username (Name.Surname)", max_chars=120)
            password = st.text_input("Password", type="password")
            role = st.selectbox("Role", ["member", "admin"])
            create = st.form_submit_button("Create User")
        if create:
            try:
                assigned_username = create_user(name, username, password, role)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.success(f"User {assigned_username} created and verified.")

    for username, user in list_users().items():
        with st.expander(user.get("username_display", username)):
            st.write(f"Role: {user.get('role', 'member')} | Verified: {user.get('verified', False)}")
            st.text(f"HNA Membership Number: {user.get('hna_number') or 'Not provided'}")
            if username != admin_username:
                role = st.selectbox("Role", ["member", "admin"],
                                    index=1 if user.get("role") == "admin" else 0,
                                    key=f"role_{username}")
                if st.button("Update role", key=f"update_{username}"):
                    update_user(username, lambda record: record.update(role=role))
                    st.rerun()
            if not user.get("verified") and st.button("Verify user", key=f"verify_{username}"):
                try:
                    verify_user(username)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["approval_notice"] = True
                    st.rerun()
            password = st.text_input("New password", type="password", key=f"password_{username}")
            if st.button("Reset password", key=f"reset_{username}"):
                try:
                    reset_password(username, password)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.success("Password updated.")
            if username != admin_username and st.button("Delete user", key=f"delete_{username}"):
                delete_user(username)
                st.rerun()
