import streamlit as st

from auth.auth import create_user, delete_user, list_users, reset_password, update_user, verify_user


def show_admin_page(admin_email):
    st.title("User Management")
    approval_notice = st.session_state.pop("approval_notice", None)
    if approval_notice is not None:
        st.success("User approved.")
        for warning in approval_notice:
            st.warning(warning)

    with st.expander("Add User"):
        with st.form("create_user"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            role = st.selectbox("Role", ["member", "admin"])
            create = st.form_submit_button("Create User")
        if create:
            try:
                create_user(email, password, role)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.success("User created and verified.")
                st.rerun()

    for email, user in list_users().items():
        with st.expander(email):
            st.write(f"Role: {user.get('role', 'member')} | Verified: {user.get('verified', False)}")
            st.text(f"HNA Membership Number: {user.get('hna_number') or 'Not provided'}")
            if email != admin_email:
                role = st.selectbox("Role", ["member", "admin"],
                                    index=1 if user.get("role") == "admin" else 0,
                                    key=f"role_{email}")
                if st.button("Update role", key=f"update_{email}"):
                    update_user(email, lambda record: record.update(role=role))
                    st.rerun()
            if not user.get("verified") and st.button("Verify user", key=f"verify_{email}"):
                try:
                    email_warnings = verify_user(email)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["approval_notice"] = email_warnings
                    st.rerun()
            password = st.text_input("New password", type="password", key=f"password_{email}")
            if st.button("Reset password", key=f"reset_{email}"):
                try:
                    reset_password(email, password)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.success("Password updated.")
            if email != admin_email and st.button("Delete user", key=f"delete_{email}"):
                delete_user(email)
                st.rerun()
