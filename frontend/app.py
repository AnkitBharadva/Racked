import json
import os
from datetime import UTC, datetime, time

import requests
import streamlit as st

API_URL = os.environ.get("RACKED_API_URL", "http://api:8000").rstrip("/")
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD") if os.getenv("RACKED_DEMO_SWITCH") == "1" else None
DEMO_USERS = ("alice", "bob", "carol", "dave", "eve", "mallory")


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def request(method, path, token=None, **kwargs):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with requests.Session() as client:
            client.trust_env = False
            response = client.request(method, API_URL + path, headers=headers,
                                      timeout=(3, 90), allow_redirects=False, **kwargs)
        if response.ok:
            return response.json()
        raise APIError(response.status_code, {
            401: "Sign-in required or expired.",
            403: "This action is unavailable for your account.",
            404: "Item not found.", 413: "The file is too large.",
            415: "This file format is unsupported.", 422: "Check the fields and try again.",
            429: "Query limit reached. Try again in a minute.",
        }.get(response.status_code, "Racked is temporarily unavailable."))
    except (requests.RequestException, ValueError) as error:
        raise APIError(503, "Racked is temporarily unavailable.") from error


def reset_session(token=None):
    st.session_state.clear()
    if token:
        st.session_state["token"] = token
    st.rerun()


def authenticated(method, path, **kwargs):
    try:
        return request(method, path, st.session_state["token"], **kwargs)
    except APIError as error:
        if error.status == 401:
            reset_session()
        raise


def sign_in(username, password):
    try:
        result = request("POST", "/auth/login", json={"username": username, "password": password})
    except APIError as error:
        st.error("Invalid username or password." if error.status == 401 else str(error))
        return
    reset_session(result["access_token"])


def demo_switch():
    if DEMO_PASSWORD:
        demo_user = st.selectbox("Demo account", DEMO_USERS, key="demo_account")
        if st.button("Switch demo account", key="demo_switch"):
            sign_in(demo_user, DEMO_PASSWORD)


def citation_panel(citations):
    for citation in citations:
        with st.expander(f"[{citation['source_id']}] Source", expanded=True):
            st.text(citation["source_name"])
            st.text(citation["locator"])
            for location in citation["locations"]:
                bbox = ", ".join(f"{coordinate:.2f}" for coordinate in location["bbox"])
                st.text(f"Page {location['page']} · ({bbox}) {citation['bbox_unit'] or ''}")
            if citation["machine_read"]:
                st.badge("Machine-read", color="orange")
            st.text(citation["snippet"])


def search():
    st.title("Search")
    conversation, sources = st.columns([3, 2], gap="large")
    history = st.session_state.setdefault("history", [])
    with conversation:
        if question := st.chat_input("Ask your documents", max_chars=2000, key="ask"):
            try:
                with st.spinner("Checking sources…"):
                    result = authenticated("POST", "/query", json={"question": question})
                history.append((question, result))
                del history[:-20]
                st.session_state["citation_turn"] = len(history) - 1
            except APIError as error:
                st.error(str(error))
        for question, result in history:
            with st.chat_message("user"):
                st.text(question)
            with st.chat_message("assistant"):
                st.text(result["answer"])
                if result["degraded"]:
                    st.warning("Some retrieval or verification features were unavailable.")
    with sources:
        st.subheader("Citations")
        if history:
            turn = st.selectbox("Answer", list(reversed(range(len(history)))), key="citation_turn",
                                format_func=lambda index: f"Answer {index + 1}")
            if history[turn][1]["citations"]:
                citation_panel(history[turn][1]["citations"])
            else:
                st.caption("This answer has no citations.")
        else:
            st.caption("Citations appear here with the answer.")


def documents():
    st.title("Documents")
    page = st.number_input("Page", min_value=1, step=1, key="document_page")
    try:
        rows = authenticated("GET", "/documents", params={"offset": (page - 1) * 50})
    except APIError as error:
        st.error(str(error))
        return
    if rows:
        st.dataframe([{
            "Document": row["source_name"], "Format": row["source_type"],
            "Clearance": row["classification"], "Added": row["created_at"],
        } for row in rows], hide_index=True)
    else:
        st.info("No accessible documents on this page.")


def upload(profile):
    st.title("Upload")
    with st.form("upload", clear_on_submit=True):
        file = st.file_uploader(
            "File", type=["pdf", "png", "jpg", "jpeg", "mp3", "wav", "flac", "ogg"],
        )
        level = st.number_input("Classification", 0, profile["clearance"], step=1)
        groups = st.text_input("Group IDs, separated by commas")
        share_with_self = st.checkbox("Grant access to my account", value=True)
        submitted = st.form_submit_button("Upload file", type="primary")
    try:
        if submitted and file is None:
            st.error("Choose a file to upload.")
        if submitted and file is not None:
            job = authenticated("POST", "/ingest", data={
                "classification": str(level),
                "allowed_groups": json.dumps([group.strip() for group in groups.split(",")
                                              if group.strip()]),
                "allowed_users": json.dumps([profile["user_id"]] if share_with_self else []),
            }, files={"file": (file.name, file.getvalue(), file.type)})
            st.session_state["upload_job"] = job["job_id"]
        if job_id := st.session_state.get("upload_job"):
            st.button("Refresh upload status")
            status = authenticated("GET", f"/ingest/{job_id}")
            st.text(f"Upload status · {status['status']}")
    except APIError as error:
        st.error(str(error))


def audit():
    st.title("Query audit")
    user = st.text_input("User ID", max_chars=128)
    since = st.date_input("From date (UTC)", value=None)
    params = {"user_id": user.strip()} if user.strip() else {}
    if since:
        params["since"] = datetime.combine(since, time.min, tzinfo=UTC).isoformat()
    try:
        rows = authenticated("GET", "/audit", params=params)
    except APIError as error:
        st.error(str(error))
        return
    if rows:
        st.dataframe([{
            "Time": row["created_at"], "User": row["user_id"], "Question": row["query"],
            "Claims": row["claim_count"], "Degraded": row["degraded"], "Request": row["request_id"],
        } for row in rows], hide_index=True)
    else:
        st.info("No matching query records.")


def main():
    st.set_page_config(page_title="Racked", layout="wide")
    if "token" not in st.session_state:
        st.title("Racked")
        with st.form("login", clear_on_submit=True):
            username = st.text_input("Username", max_chars=128)
            password = st.text_input("Password", type="password", max_chars=1024)
            if st.form_submit_button("Sign in", type="primary"):
                sign_in(username, password)
        demo_switch()
        return
    try:
        identity = authenticated("GET", "/auth/me")
    except APIError as error:
        st.error(str(error))
        if st.button("Sign out"):
            reset_session()
        return

    if st.session_state.get("profile", identity) != identity:
        reset_session(st.session_state["token"])
    st.session_state["profile"] = identity
    views = {"Search": search, "Documents": documents}
    if identity["role"] in {"admin", "uploader"}:
        views["Upload"] = lambda: upload(identity)
    if identity["role"] == "admin":
        views["Audit"] = audit
    with st.sidebar:
        st.header("Racked")
        st.text(f"{identity['user_id']} · {identity['tenant_id']}")
        view = st.radio("Workspace", list(views), label_visibility="collapsed", key="view")
        st.divider()
        demo_switch()
        if st.button("Sign out", key="sign_out"):
            reset_session()
    views[view]()


main()
