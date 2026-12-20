"""Streamlit client for the MeetIntel API. Start the API and worker first."""

import datetime as dt
import os

import requests
import streamlit as st

st.set_page_config(page_title="MeetIntel", page_icon="◈", layout="wide")
API = os.getenv("MEETINTEL_API_URL", "http://127.0.0.1:8000").rstrip("/")
st.markdown(
    """<style>
.mi-brand{font-size:1.1rem;font-weight:700;color:#65d9ca;letter-spacing:.08em}
.mi-hero{padding:1.4rem 1.7rem;border:1px solid #304657;border-radius:18px;
background:linear-gradient(115deg,#142937,#1d2037);margin-bottom:1rem}
.mi-hero h1{margin:0;font-size:2.15rem}.mi-hero p{color:#b7c9d9;margin:.4rem 0 0}
[data-testid="stMetric"]{border:1px solid #304657;border-radius:14px;padding:1rem}
</style><div class="mi-brand">◈ &nbsp; MEETINTEL</div>""",
    unsafe_allow_html=True,
)

for key, default in {"token": "", "workspace": "", "conversation": "", "pending": []}.items():
    st.session_state.setdefault(key, default)


def call(method, path, **kwargs):
    headers = {"Authorization": "Bearer " + st.session_state.token} if st.session_state.token else {}
    try:
        response = requests.request(method, API + path, headers=headers, timeout=45, **kwargs)
        if not response.ok:
            try:
                detail = response.json().get("detail", "Request failed")
            except ValueError:
                detail = "Request failed"
            raise RuntimeError(f"{response.status_code}: {detail}")
        return response.json()
    except requests.RequestException as error:
        raise RuntimeError("Cannot reach the MeetIntel API. Start the API service and try again.") from error


def sign_in():
    st.markdown(
        '<div class="mi-hero"><h1>Meeting intelligence</h1>'
        "<p>Search decisions, follow commitments and inspect evidence across meetings.</p></div>",
        unsafe_allow_html=True,
    )
    login, register = st.tabs(["Sign in", "Create workspace"])
    for tab, create in ((login, False), (register, True)):
        with tab, st.form("register" if create else "login", clear_on_submit=True):
            email = st.text_input("Email", key=f"email-{create}")
            password = st.text_input("Password", type="password", key=f"password-{create}")
            name = st.text_input("Workspace name") if create else ""
            if st.form_submit_button("Create workspace" if create else "Sign in", type="primary"):
                try:
                    payload = {"email": email, "password": password}
                    if create:
                        payload["workspace"] = name
                    result = call("POST", "/auth/register" if create else "/auth/token", json=payload)
                    st.session_state.token = result["access_token"]
                    st.session_state.workspace = result.get("workspace_id", "")
                    st.rerun()
                except RuntimeError as error:
                    st.error(str(error))
    st.caption("New accounts need a password of at least 12 characters.")


def upload_file(content, filename, title, date, language="english"):
    result = call(
        "POST",
        f"/workspaces/{st.session_state.workspace}/meetings",
        data={"title": title, "meeting_date": date.isoformat(), "language": language},
        files={"file": (filename, content, "application/octet-stream")},
    )
    if result["job_id"]:
        st.session_state.pending.append(result["job_id"])
    return result


@st.fragment(run_every="3s")
def jobs_panel(workspace):
    for job_id in list(dict.fromkeys(st.session_state.pending)):
        try:
            job = call("GET", f"/workspaces/{workspace}/jobs/{job_id}")
            st.caption(f"Job {job_id[:8]} · {job['state']} · {job['progress']}")
            if job["state"] == "done" and job["next_job_id"]:
                st.session_state.pending.remove(job_id)
                st.session_state.pending.append(job["next_job_id"])
                st.rerun()
            elif job["state"] == "failed":
                st.error("Processing failed: " + str(job["error"]))
                if st.button("Retry", key=f"retry-{job_id}"):
                    call("POST", f"/workspaces/{workspace}/jobs/{job_id}/retry")
                    st.rerun()
                if st.button("Dismiss", key=f"dismiss-{job_id}"):
                    st.session_state.pending.remove(job_id)
                    st.rerun()
            elif job["state"] in {"done", "cancelled"}:
                st.session_state.pending.remove(job_id)
                st.rerun()
        except RuntimeError as error:
            st.error(str(error))


def show_source(base, segment_id, key):
    if st.button("View source", key=key):
        try:
            source = call("GET", base + "/segments/" + segment_id)
            st.caption(f"{source['meeting_title']} · {source['date']} · Version {source['version']}")
            st.write(source["text"])
        except RuntimeError as error:
            st.error(str(error))


def dashboard(base):
    info = call("GET", base + "/intelligence")
    meetings = call("GET", base + "/meetings?limit=100")
    st.markdown(
        '<div class="mi-hero"><h1>Workspace memory</h1>'
        "<p>Decisions and commitments with their original meeting evidence.</p></div>",
        unsafe_allow_html=True,
    )
    a, b, c = st.columns(3)
    a.metric("Meetings", len(meetings))
    b.metric("Decision records", len(info["decisions"]))
    c.metric(
        "Open commitments", sum(x["status"] != "done" and x["status"] != "cancelled" for x in info["actions"])
    )
    st.subheader("Commitments")
    for item in info["actions"]:
        with st.expander(item["description"][:120]):
            st.caption(f"Owner: {item['owner'] or 'Unassigned'} · Due: {item['due_date'] or 'Not recorded'}")
            st.write(item["description"])
            show_source(base, item["segment_id"], "action-source-" + item["id"])
            with st.form("action-" + item["id"]):
                status = st.selectbox(
                    "Status",
                    ["open", "in_progress", "done", "cancelled"],
                    index=["open", "in_progress", "done", "cancelled"].index(item["status"]),
                )
                due = st.text_input("Due date (YYYY-MM-DD)", value=item["due_date"] or "")
                if st.form_submit_button("Save status"):
                    try:
                        call(
                            "PATCH",
                            base + "/actions/" + item["id"],
                            json={"revision": item["revision"], "status": status, "due_date": due or None},
                        )
                        st.rerun()
                    except RuntimeError as error:
                        st.error(str(error))
            if st.button("View history", key="history-" + item["id"]):
                st.json(call("GET", base + "/actions/" + item["id"] + "/history"))
    st.subheader("Decision timeline")
    for decision in info["decisions"]:
        st.write(f"**{decision['date']} · {decision['topic']}**")
        st.caption(decision["statement"])
        show_source(base, decision["segment_id"], "decision-source-" + decision["id"])
        if decision["supersedes_id"]:
            st.caption("Linked revision")
    if info["review_candidates"]:
        with st.expander("Potential decision changes for review"):
            for pair in info["review_candidates"]:
                for d in pair:
                    st.write(f"{d['date']} · {d['statement']}")
                st.divider()
    if info.get("contradiction_candidates"):
        with st.expander("Possible contradictions"):
            for candidate in info["contradiction_candidates"]:
                st.caption(candidate["reason"])
                for decision in (candidate["earlier"], candidate["later"]):
                    st.write(f"{decision['date']} · {decision['statement']}")
                st.divider()
    if info["deadline_candidates"]:
        with st.expander("Possible deadline changes"):
            for pair in info["deadline_candidates"]:
                for a in pair:
                    st.write(f"{a['due_date']} · {a['description']}")
                st.divider()
    if len(info["decisions"]) > 1:
        choices = {d["id"]: f"{d['date']} · {d['statement'][:70]}" for d in info["decisions"]}
        by_id = {d["id"]: d for d in info["decisions"]}
        with st.expander("Link a decision revision"):
            with st.form("link-decision"):
                old = st.selectbox("Earlier decision", list(choices), format_func=choices.get)
                new = st.selectbox("Later evidence", list(choices), format_func=choices.get)
                if st.form_submit_button("Confirm link"):
                    try:
                        call(
                            "POST",
                            base + "/decisions",
                            json={
                                "topic": by_id[old]["topic"],
                                "segment_id": by_id[new]["segment_id"],
                                "supersedes_id": old,
                            },
                        )
                        st.rerun()
                    except RuntimeError as error:
                        st.error(str(error))
    with st.expander("Blockers and source evidence"):
        for blocker in info["blockers"]:
            st.write(f"{blocker['date']} · {blocker['text']}")
        if info["recurring_blockers"]:
            st.caption("Possible recurring blockers (segment IDs)")
            st.json(info["recurring_blockers"])
    import json

    st.download_button(
        "Export workspace report",
        json.dumps(info, ensure_ascii=False, indent=2),
        file_name="meetintel-report.json",
        mime="application/json",
    )
    st.subheader("Meetings")
    for meeting in meetings:
        with st.expander(f"{meeting['title']} · {meeting['date']} · {meeting['status']}"):
            if meeting["status"] != "READY":
                continue
            versions = call("GET", base + "/meetings/" + meeting["id"] + "/versions")
            for version in versions:
                st.caption(f"Version {version['number']}" + (" · current" if version["current"] else ""))
                st.write("\n".join(s["text"] for s in version["segments"]))
            with st.form("revise-" + meeting["id"]):
                revised = st.text_area("Revised transcript")
                if st.form_submit_button("Queue revision"):
                    try:
                        result = call(
                            "POST",
                            base + "/meetings/" + meeting["id"] + "/versions",
                            json={"revision": meeting["revision"], "text": revised},
                        )
                        st.session_state.pending.append(result["job_id"])
                        st.rerun()
                    except RuntimeError as error:
                        st.error(str(error))
            if st.button("Rebuild index", key="reindex-" + meeting["id"]):
                try:
                    result = call(
                        "POST",
                        base + "/meetings/" + meeting["id"] + "/reindex",
                        json={"revision": meeting["revision"]},
                    )
                    st.session_state.pending.append(result["job_id"])
                    st.rerun()
                except RuntimeError as error:
                    st.error(str(error))


def ingest(base):
    st.header("Add a meeting")
    with st.form("upload"):
        title = st.text_input("Meeting title")
        date = st.date_input("Meeting date", dt.date.today())
        language = st.selectbox("Recording language", ["english", "hinglish"])
        file = st.file_uploader(
            "Recording or UTF-8 transcript",
            type=["txt", "wav", "mp3", "m4a", "mp4", "mov", "webm", "ogg", "flac"],
            help="Maximum 50 MiB per file and 60 minutes per recording.",
        )
        if st.form_submit_button("Queue analysis", type="primary") and file and title.strip():
            try:
                result = upload_file(file.getvalue(), file.name, title, date, language)
                st.success("Already present." if result["duplicate"] else "Queued for processing.")
            except RuntimeError as error:
                st.error(str(error))
    with st.expander("Try a fictional sample"):
        if st.button("Add sample meetings"):
            try:
                for day, title, content in [
                    (
                        dt.date(2026, 6, 1),
                        "Release planning",
                        b"Decision: Launch the dashboard to a pilot group.\nAction: Mira will confirm the pilot list by 2026-06-04.\nBlocker: Monitoring alerts are missing.",
                    ),
                    (
                        dt.date(2026, 6, 5),
                        "Release review",
                        b"Decision: Keep the launch limited to the pilot group.\nAction: Dev will configure monitoring by 2026-06-09.\nBlocker: Monitoring alerts are missing.",
                    ),
                ]:
                    upload_file(content, "sample.txt", title, day)
                st.success("Sample meetings queued.")
            except RuntimeError as error:
                st.error(str(error))
    jobs_panel(st.session_state.workspace)


def ask(base):
    st.header("Ask across meetings")
    meetings = [m for m in call("GET", base + "/meetings?limit=100") if m["status"] == "READY"]
    names = {m["id"]: m["title"] for m in meetings}
    selected = st.multiselect("Limit to meetings (empty searches all)", list(names), format_func=names.get)
    use_model = st.checkbox("Use configured Mistral generation", value=False)
    if st.button("Start new conversation"):
        st.session_state.conversation = ""
        st.rerun()
    if st.session_state.conversation:
        for message in call("GET", base + "/conversations/" + st.session_state.conversation):
            with st.chat_message(message["role"]):
                st.write(message["content"])
                if message["citations"]:
                    with st.expander("Source excerpts"):
                        for c in message["citations"]:
                            st.caption(
                                f"{names.get(c['meeting_id'], 'Meeting')} · {c['date']} · {c['segment_id'][:8]}"
                            )
                            st.write(c["quote"])
    if question := st.chat_input("Ask about decisions or commitments"):
        try:
            with st.spinner("Retrieving evidence"):
                result = call(
                    "POST",
                    base + "/query",
                    json={
                        "question": question,
                        "meeting_ids": selected or None,
                        "conversation_id": st.session_state.conversation or None,
                        "use_model": use_model,
                    },
                )
            st.session_state.conversation = result["conversation_id"]
            st.session_state["trace"] = {
                k: result[k]
                for k in (
                    "mode",
                    "trace",
                    "tool_calls",
                    "model_calls",
                    "context_tokens",
                    "full_tokens",
                    "usage",
                )
            }
            st.rerun()
        except RuntimeError as error:
            st.error(str(error))
    if st.session_state.get("trace"):
        with st.expander("Execution trace"):
            st.json(st.session_state.trace)


def settings_page(base):
    st.header("Workspace members")
    st.dataframe(call("GET", base + "/members"), use_container_width=True)
    with st.form("member"):
        email = st.text_input("Registered user email")
        role = st.selectbox("Role", ["viewer", "editor", "admin"])
        if st.form_submit_button("Set membership"):
            try:
                call("PUT", base + "/members", json={"email": email, "role": role})
                st.success("Membership updated.")
            except RuntimeError as error:
                st.error(str(error))


if not st.session_state.token:
    sign_in()
    st.stop()
try:
    workspaces = call("GET", "/workspaces")
    names = {w["id"]: w["name"] for w in workspaces}
    if not names:
        st.error("No workspace membership.")
        st.stop()
    with st.sidebar:
        selected = st.selectbox(
            "Workspace",
            list(names),
            format_func=names.get,
            index=list(names).index(st.session_state.workspace) if st.session_state.workspace in names else 0,
        )
        if selected != st.session_state.workspace:
            st.session_state.workspace, st.session_state.conversation = selected, ""
            st.session_state.pending = []
        page = st.radio("Navigation", ["Dashboard", "Add meeting", "Ask", "Members"])
        if st.button("Sign out"):
            for key in ("token", "workspace", "conversation", "trace", "pending"):
                st.session_state.pop(key, None)
            st.rerun()
    base = "/workspaces/" + st.session_state.workspace
    {"Dashboard": dashboard, "Add meeting": ingest, "Ask": ask, "Members": settings_page}[page](base)
except RuntimeError as error:
    st.error(str(error))
    if st.button("Return to sign in"):
        st.session_state.token = ""
        st.rerun()
