from datetime import datetime, timedelta
import logging
from pathlib import Path

import streamlit as st

from admin.data_manager_page import show_data_manager_page
from admin.annual_caps_page import show_annual_caps_page
from admin.course_manager_page import show_course_manager_page
from admin.user_data_page import show_user_data_page
from apps.course_map import show_course_map
from apps.pairing_app import run as run_pairing_app
from apps.scores_app import run_scores_app
from apps.handicap_lookup import show_batch_lookup, show_single_lookup
from auth.admin_page import show_admin_page
from auth.auth import get_user
from auth.login_page import show_login_page
from auth.profile_page import show_profile_page
from utils.handicap_calculator import load_course_data, render_course_tee_selector
from utils.handicap_math import calculate_rounded_course_handicap
from utils.storage import UsernameMigrationRequired, initialize


LOGO_PATH = Path(__file__).parent / "assets" / "goam_logo.png"

st.set_page_config(
    page_title="GOAM Admin" if st.session_state.get("authenticated") else "GOAM Login",
    page_icon=str(LOGO_PATH),
    layout="wide",
    initial_sidebar_state="expanded",
)
st.markdown("""
    <style>
    html, body, [class*="css"] { font-family: 'Segoe UI', sans-serif; }
    .main { background-color: #f7f9fc; }
    section[data-testid="stSidebar"] { background-color: #D6ECFF; color: #003366; }
    .stButton > button {
        background-color: #0b3d91;
        color: white;
        border-radius: 6px;
        padding: 0.6rem 1rem;
        border: none;
        font-weight: 600;
    }
    .stButton > button:hover { background-color: #0a357f; color: #e6e6e6; }
    span[data-baseweb="tag"] { background-color: #90EE90 !important; color: #1a1a1a !important; }
    span[data-baseweb="tag"] span { color: #1a1a1a !important; }
    </style>
""", unsafe_allow_html=True)


@st.cache_resource
def initialize_storage():
    initialize()
    return True


try:
    initialize_storage()
except UsernameMigrationRequired:
    st.error("Accounts require the offline username migration before this app can start.")
    st.stop()
except Exception as exc:
    logging.error("PostgreSQL initialization failed (%s)", type(exc).__name__)
    st.error("Cannot initialize PostgreSQL. Check the application configuration and deployment logs.")
    st.stop()

if st.session_state.get("authenticated") and not st.session_state.get("username"):
    st.session_state.clear()

if not st.session_state.get("authenticated"):
    show_login_page()
    st.stop()

last_activity = st.session_state.get("last_activity")
if last_activity is None or datetime.now() - last_activity > timedelta(hours=1):
    st.session_state.clear()
    st.rerun()
st.session_state.last_activity = datetime.now()

user = get_user(st.session_state.username)
if not user or not user.get("verified"):
    st.session_state.clear()
    st.warning("Your account is no longer available.")
    st.stop()
if st.session_state.get("credential_version") != user.get("credential_version"):
    st.session_state.clear()
    st.warning("Your password was reset. Please sign in again.")
    st.stop()
role = user.get("role", "member")
st.session_state.role = role

st.sidebar.image(str(LOGO_PATH), width="stretch")
st.sidebar.markdown("---")
if st.sidebar.button("👤 My Profile", key="page_profile"):
    st.session_state.page = "profile"
st.sidebar.markdown("---")

page = st.session_state.get("page", "profile")
groups = {
    "📘 Scores": {"Leaderboards": "leaderboards", "Scorecards": "scorecards", "Poster Scoreboard": "poster"},
    "🏌️ Handicap": {
        "Single Player Lookup": "handicap_single",
        "Calculator": "handicap",
        "Course Map": "course_map",
    },
    "⛳ Pairings": {"Matrix": "matrix"},
}
if role == "admin":
    groups["🏌️ Handicap"]["Batch Lookup"] = "handicap_batch"
    groups["⛳ Pairings"]["4-Ball Generation"] = "generator"
    groups["🛠️ Admin"] = {
        "User Management": "users",
        "Course Manager": "course_manager",
        "Data Manager": "data",
        "Player Manager": "user_data",
        "Annual HI Caps": "annual_caps",
    }

for group, items in groups.items():
    with st.sidebar.expander(group, expanded=page in items.values()):
        for label, destination in items.items():
            if st.button(label, key=f"page_{destination}"):
                st.session_state.page = destination

st.sidebar.markdown("---")
if st.sidebar.button("🚪 Logout"):
    st.session_state.clear()
    st.rerun()

page = st.session_state.get("page", "profile")
if page != "profile" and not any(page in items.values() for items in groups.values()):
    page = "profile"
if page == "profile":
    show_profile_page(st.session_state.username)
elif page == "leaderboards":
    run_scores_app("leaderboards")
elif page == "scorecards":
    run_scores_app("scorecards")
elif page == "poster":
    run_scores_app("scoreboard_poster")
elif page in ("matrix", "generator"):
    run_pairing_app(page)
elif page in ("handicap_single", "handicap_batch"):
    course_data = load_course_data()
    if page == "handicap_single":
        show_single_lookup(course_data)
    else:
        show_batch_lookup(course_data)
elif page == "course_map":
    show_course_map(user)
elif page == "handicap":
    st.header("Handicap Calculator")
    index = st.number_input("Handicap Index", min_value=0.0, max_value=54.0, step=0.1)
    course_data = load_course_data()
    if course_data is not None and not course_data.empty:
        _, _, tee = render_course_tee_selector(course_data, "calc")
        if tee is not None:
            handicap = calculate_rounded_course_handicap(
                index, tee["Slope Rating"], tee["Course Rating"], tee["Par"]
            )
            st.metric("Course Handicap", handicap if handicap is not None else "N/A")
    else:
        st.info("Import course data in Data Manager.")
elif page == "users":
    show_admin_page(st.session_state.username)
elif page == "course_manager":
    show_course_manager_page()
elif page == "data":
    show_data_manager_page()
elif page == "user_data":
    show_user_data_page()
elif page == "annual_caps":
    show_annual_caps_page()
