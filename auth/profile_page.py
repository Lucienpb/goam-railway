import io

import streamlit as st
from PIL import Image, UnidentifiedImageError

from auth.auth import (
    change_password, create_recovery_code, get_photo, get_player_name, get_user, save_photo, update_user,
)
from backend.goam_calculator import GOAMCalculator
from utils.json_utils import load_json
from utils.annual_caps import CAPS_START_YEAR, confirmed_cap, current_goam_year
from utils.player_records import (
    ambiguous_recorded_names, find_account_player, player_name_map, resolve_player_name,
)


def show_profile_page(username):
    user = get_user(username)
    if user is None:
        st.error("User not found.")
        return
    player_name = get_player_name(username, user)
    photo = get_photo(username)
    if photo and player_name:
        photo_column, title_column = st.columns([1, 6])
        with photo_column:
            st.image(photo, width=80)
        with title_column:
            st.title(f"Profile of {player_name}")
    else:
        if photo:
            st.image(photo, width=80)
        st.title(f"👤 Profile of {player_name}" if player_name else "👤 My Profile")
    st.write(f"Username: {user.get('username_display', username)} | Role: {user.get('role', 'member')}")

    st.subheader("📊 My GOAM Stats")
    if player_name:
        players = load_json("data/players.json")
        if not isinstance(players, list):
            st.error("Player data is unavailable.")
            return
        player = find_account_player(players, user)
        if player is None:
            st.warning("No unique player matches this account's name and HNA number.")
            return
        linked_name = player.get("name") or player_name
        st.text(f"HNA Membership: {user.get('hna_number') or player.get('membership', 'N/A')}")
        year = current_goam_year()
        cap = confirmed_cap(player, year) if year >= CAPS_START_YEAR else player.get("handicap_index")
        cap_display = cap if cap is not None else f"Awaiting {year} confirmation"
        st.markdown(
            f"📏 **Handicap Index Cap:** {cap_display}  "
            f"🏌️ **LIV Team:** {player.get('team', 'N/A')}"
        )
        season = GOAMCalculator.build_from_json(load_json("data/goam_scores.json"))
        if not season.empty:
            ambiguous = ambiguous_recorded_names(season["Name"], players)
            if ambiguous:
                st.warning("Some recorded score names are ambiguous and cannot be linked automatically: " + ", ".join(ambiguous))
            names = player_name_map(players)
            season["Name"] = season["Name"].map(lambda value: resolve_player_name(value, names))
            rounds = season[season["Name"].str.lower() == linked_name.lower()]
            if not rounds.empty:
                max_ips = season.groupby("Course")["IPS"].transform("max")
                min_ips = season.groupby("Course")["IPS"].transform("min")
                matching = season["Name"].str.lower() == linked_name.lower()
                wins = int((matching & (season["IPS"] == max_ips)).sum())
                ox_count = int((matching & (season["IPS"] == min_ips)).sum())
                leaderboard = season.groupby("Name")["IPS"].sum().sort_values(ascending=False)
                position = next(i for i, name in enumerate(leaderboard.index, 1)
                                if name.lower() == linked_name.lower())
                st.markdown(
                    f"📊 **IPS: Avg.** {rounds['IPS'].mean():.1f}  \n"
                    f"📉 **Strokes: Avg.** {rounds['Strokes'].mean():.1f}  \n"
                    f"🎯 **Games Played:** {len(rounds)}  \n"
                    f"🏆 **Games Won:** {wins}  \n"
                    f"📈 **Log Position:** {position}  \n"
                    f"🐂 **OX Nau:** {ox_count}"
                )
            else:
                st.info("No GOAM rounds found for your profile.")
        else:
            st.info("No GOAM rounds found for your profile.")
    else:
        st.info("No player is linked to your account.")
        if user.get("hna_number"):
            st.text(f"HNA Membership: {user['hna_number']}")

    st.divider()
    st.subheader("📷 Profile Photo")
    uploaded = st.file_uploader("Upload a photo", type=["jpg", "jpeg", "png"])
    if uploaded is not None and st.button("Save photo"):
        try:
            image = uploaded.getvalue()
            if len(image) > 5 * 1024 * 1024:
                raise ValueError("Photo must be at most 5 MB.")
            with Image.open(io.BytesIO(image)) as parsed:
                parsed.verify()
            save_photo(username, image)
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            st.error(f"Could not save photo: {exc}")
        else:
            st.success("Photo saved.")
            st.rerun()

    st.subheader("Update Profile Details")
    with st.form("profile"):
        name = st.text_input("Full Name", value=user.get("name", ""))
        phone = st.text_input("Phone Number", value=user.get("phone", ""))
        save = st.form_submit_button("Save Profile")
    if save:
        update_user(username, lambda record: record.update(name=name, phone=phone))
        st.success("Profile updated.")
        st.rerun()

    st.subheader("Change Password")
    with st.form("change_password"):
        current = st.text_input("Current password", type="password")
        new = st.text_input("New password", type="password")
        confirm = st.text_input("Confirm password", type="password")
        change = st.form_submit_button("Update Password")
    if change:
        if new != confirm:
            st.error("Passwords do not match.")
        else:
            try:
                change_password(username, current, new)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.success("Password changed. Create a new recovery code if you need one.")

    if user.get("role") == "member" and user.get("verified"):
        st.subheader("Password Recovery")
        st.info(
            "Save a recovery code in a safe place. It can be used once to reset your "
            "password. Creating a new code replaces any previous code."
        )
        with st.form("create_recovery_code", clear_on_submit=True):
            recovery_password = st.text_input(
                "Current password for recovery code", type="password"
            )
            create_code = st.form_submit_button("Create recovery code")
        if create_code:
            try:
                code = create_recovery_code(username, recovery_password)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.warning("Copy this code now; it will not be shown again.")
                st.code(code)
