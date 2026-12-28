"""Lecture mentor UI. Upload and status in the sidebar, chat in the main area.

Talks to the backend over HTTP only, so it never needs database credentials.
"""

import os
import re
from collections import Counter
from datetime import date

import requests
import streamlit as st

BACKEND_URL = os.environ.get("BACKEND_URL", "http://backend:5000")
TIMEOUT = 30

SOURCE_TYPES = [
    "slides",
    "lecture_transcript",
    "exercise_sheet",
    "exercise_solution",
    "textbook",
    "lecture_notes",
    "paper",
    "article",
    "other",
]

SEASONS = ["winter", "summer"]
ROLES = ["primary", "supplementary"]

# Percent and label per pipeline phase. Even quarters: the bar reports the
# phase, not elapsed time
PROGRESS = {
    "pending": (0, "Queued"),
    "extracting": (25, "Extracting ..."),
    "chunking": (50, "Chunking ..."),
    "embedding": (75, "Embedding ..."),
    "done": (100, "Finished"),
}

# `st.selectbox` casts every option to plain `str`, so no markup reaches it
# and a coloured glyph is the only colour a dropdown entry can carry
STATUS_MARK = {
    "pending": "⚪",
    "extracting": "🟠",
    "chunking": "🟠",
    "embedding": "🟠",
    "done": "🟢",
    "failed": "🔴",
}

UNASSIGNED = "__unassigned__"

# What the sidebar filters show for a document that sits in no edition
UNASSIGNED_LABEL = "unassigned"

st.set_page_config(page_title="Lecture mentor", page_icon="🎓", layout="wide")


def enum_label(value: str) -> str:
    """Display text for an enum value: `lecture_transcript` to `Lecture transcript`."""
    return value.replace("_", " ").capitalize()


def api(method: str, path: str, **kwargs) -> requests.Response:
    """Call the backend, raising nothing so the caller can read the status."""
    return requests.request(method, f"{BACKEND_URL}{path}", timeout=TIMEOUT, **kwargs)


def get_list(path: str) -> list[dict]:
    """GET a collection. Empty list on any failure, with the reason shown."""
    try:
        response = api("GET", path)
    except requests.RequestException:
        # One line, not one per call: every reference call fails together
        # when the backend is still starting
        if not st.session_state.get("unreachable_shown"):
            st.session_state["unreachable_shown"] = True
            st.sidebar.error("Backend unreachable. It may still be starting.")
        return []
    if response.status_code != 200:
        st.sidebar.error(f"GET {path} returned {response.status_code}")
        return []
    # Armed again, so a backend that drops later still reports once
    st.session_state["unreachable_shown"] = False
    return response.json()


def detail_of(response: requests.Response) -> str:
    """The `detail` field of an error body, or the raw text when there is none."""
    try:
        detail = response.json().get("detail", response.text)
    except ValueError:
        return response.text
    # A 422 is a list of per-field errors, not a string. `loc` starts with
    # where the value came from, "body" or "query", which says nothing to a
    # reader, so the first entry is dropped
    if isinstance(detail, list):
        parts: list[str] = []
        for item in detail:
            field = ".".join(str(p) for p in item.get("loc", [])[1:])
            parts.append(f"{field}: {item.get('msg', '')}")
        return "; ".join(parts)
    return str(detail)


# `st.rerun()` discards whatever the current run wrote, so a success message
# shown before it never reaches the screen. Queue it and paint it after
if flash := st.session_state.pop("flash", None):
    st.toast(flash, icon="✅")


# --------------------------------------------------------------------------
# Reference data, read once per run and reused by every section below
# --------------------------------------------------------------------------

universities = get_list("/universities")
courses = get_list("/courses")
editions = get_list("/editions")
# With the editions, so two documents of the same name stay distinguishable
documents = get_list("/documents?include_edition=true")

university_names = {u["id"]: u["name"] for u in universities}
course_names = {c["id"]: c["name"] for c in courses}


def edition_label(edition: dict) -> str:
    """`Datenbanksysteme, winter 2025`, falling back to the id if orphaned."""
    course = course_names.get(edition["course_id"], "Unknown course")
    return f"{course}, {edition['season']} {edition['year']}"


edition_labels = {e["id"]: edition_label(e) for e in editions}

# Editions grouped by course, so the pickers can cascade: course, then edition
editions_of: dict[str, dict[str, str]] = {course_id: {} for course_id in course_names}
for e in editions:
    editions_of.setdefault(e["course_id"], {})[e["id"]] = (
        f"{e['season']} {e['year']}" + (f", {e['lecturer']}" if e["lecturer"] else "")
    )

# Which document sits in which edition. One request per edition, which is fine
# at this scale and would need a backend filter once it is not
assignment: dict[str, dict] = {}
# Which weeks an edition actually has material in, so the picker offers those
# and not a fixed 1 to 14
weeks_of: dict[str, set[int]] = {}
for edition in editions:
    for link in get_list(f"/editions/{edition['id']}/documents"):
        assignment[link["document_id"]] = {**link, "edition_id": edition["id"]}
        if link["week"]:
            weeks_of.setdefault(edition["id"], set()).add(link["week"])

# --------------------------------------------------------------------------
# Sidebar, part one: upload
# --------------------------------------------------------------------------

st.sidebar.header("Upload")

uploaded = st.sidebar.file_uploader("Lecture material", type=["pdf", "md", "txt"])
title = st.sidebar.text_input(
    "Title", value=uploaded.name.rsplit(".", 1)[0] if uploaded else ""
)
source_type = st.sidebar.selectbox(
    "Type", SOURCE_TYPES, index=0, format_func=enum_label
)

upload_course = st.sidebar.selectbox(
    "Course",
    [UNASSIGNED, *course_names],
    format_func=lambda i: "Unassigned" if i == UNASSIGNED else course_names[i],
    help="Leave on Unassigned for material that belongs to no lecture",
)

upload_edition, upload_role, upload_week = None, ROLES[0], None
if upload_course != UNASSIGNED:
    choices = editions_of.get(upload_course, {})
    if not choices:
        st.sidebar.warning("That course has no edition yet. Create one further down.")
    else:
        upload_edition = st.sidebar.selectbox(
            "Edition", list(choices), format_func=lambda i: choices[i]
        )
        upload_role = st.sidebar.selectbox("Role", ROLES, format_func=enum_label)
        upload_week = st.sidebar.number_input(
            "Week",
            min_value=1,
            max_value=52,
            value=None,
            step=1,
            placeholder="optional",
        )

if st.sidebar.button("Upload", disabled=uploaded is None, width="stretch"):
    form: dict[str, str | int] = {
        "title": title or uploaded.name,
        "source_type": source_type,
    }
    if upload_edition is not None:
        form["edition_id"] = upload_edition
        form["role"] = upload_role
        if upload_week is not None:
            form["week"] = int(upload_week)

    response = api(
        "POST",
        "/documents/upload",
        files={
            "file": (
                uploaded.name,
                uploaded.getvalue(),
                uploaded.type or "application/octet-stream",
            )
        },
        data=form,
    )
    if response.status_code == 201:
        st.session_state["watch_id"] = response.json()["id"]
        st.session_state["flash"] = f"Uploaded {form['title']}"
        st.rerun()
    else:
        st.sidebar.error(f"{response.status_code}: {detail_of(response)}")

# --------------------------------------------------------------------------
# Sidebar, part two: creating a university, a course and an edition
# --------------------------------------------------------------------------

st.sidebar.divider()

with st.sidebar.expander("Courses and editions"):
    st.caption("A course belongs to a university, an edition belongs to a course.")

    with st.form("new_university", clear_on_submit=True):
        university_name = st.text_input("University name")
        if st.form_submit_button("Create university", width="stretch"):
            name = university_name.strip()
            if not name:
                st.warning("A university needs a name.")
            else:
                response = api("POST", "/universities", json={"name": name})
                if response.status_code == 201:
                    st.session_state["flash"] = f"Created university {name}"
                    st.rerun()
                else:
                    st.error(f"{response.status_code}: {detail_of(response)}")

    with st.form("new_course", clear_on_submit=True):
        course_name = st.text_input("Course name")
        course_code = st.text_input("Code", placeholder="optional")
        # `index=None`, so nothing is preselected. The default of 0 would
        # silently attach the course to whichever university comes first
        course_university = st.selectbox(
            "University",
            list(university_names),
            index=None,
            placeholder="Choose a university",
            format_func=lambda i: university_names[i],
            disabled=not university_names,
        )
        if st.form_submit_button(
            "Create course", width="stretch", disabled=not university_names
        ):
            name = course_name.strip()
            if course_university is None:
                st.warning("Pick a university.")
            elif not name:
                st.warning("A course needs a name.")
            else:
                response = api(
                    "POST",
                    "/courses",
                    json={
                        "name": name,
                        "code": course_code.strip() or None,
                        "university_id": course_university,
                    },
                )
                if response.status_code == 201:
                    st.session_state["flash"] = f"Created course {name}"
                    st.rerun()
                else:
                    st.error(f"{response.status_code}: {detail_of(response)}")

    with st.form("new_edition", clear_on_submit=True):
        edition_course = st.selectbox(
            "Course",
            list(course_names),
            index=None,
            placeholder="Choose a course",
            format_func=lambda i: course_names[i],
            disabled=not course_names,
        )
        edition_year = st.number_input(
            "Year", min_value=1900, max_value=2100, value=date.today().year, step=1
        )
        edition_season = st.selectbox("Season", SEASONS, format_func=enum_label)
        edition_lecturer = st.text_input("Lecturer", placeholder="optional")
        if st.form_submit_button(
            "Create edition", width="stretch", disabled=not course_names
        ):
            # Only the course needs a guard: year and season always have one
            if edition_course is None:
                st.warning("Pick a course.")
            else:
                response = api(
                    "POST",
                    f"/courses/{edition_course}/editions",
                    json={
                        "year": int(edition_year),
                        "season": edition_season,
                        "lecturer": edition_lecturer.strip() or None,
                    },
                )
                if response.status_code == 201:
                    st.session_state["flash"] = (
                        f"Created {enum_label(edition_season)} {int(edition_year)} "
                        f"for {course_names[edition_course]}"
                    )
                    st.rerun()
                else:
                    st.error(f"{response.status_code}: {detail_of(response)}")

# --------------------------------------------------------------------------
# Sidebar, part three: status of one document
# --------------------------------------------------------------------------

st.sidebar.divider()
st.sidebar.header("Status")


def document_label(document: dict, status: bool = True, edition: bool = True) -> str:
    """Name a document so two of the same title stay apart.

    Parameters
    ----------
    document : dict
        One entry of `/documents?include_edition=true`.
    status : bool, default True
        Whether to prefix the ingestion status as a coloured glyph.
    edition : bool, default True
        Whether to append the editions it belongs to.

    Returns
    -------
    str
        The status leads, because a long title pushes anything after it out
        of the sidebar's width.
    """
    label: str = document["title"]
    if edition and document["edition_label"]:
        label = f"{label} ({document['edition_label']})"
    return f"{STATUS_MARK.get(document['status'], '⚪')} {label}" if status else label


def course_of(document: dict) -> str:
    """Name the course a document belongs to.

    Parameters
    ----------
    document : dict
        One entry of `/documents?include_edition=true`.

    Returns
    -------
    str
        The course name, or `unassigned` when the document sits in no
        edition. Read through `assignment`, not by splitting the edition
        label, which a course name may itself contain a comma in.
    """
    link = assignment.get(document["id"])
    if link is None:
        return UNASSIGNED_LABEL
    edition = next((e for e in editions if e["id"] == link["edition_id"]), None)
    return (
        course_names.get(edition["course_id"], UNASSIGNED_LABEL)
        if edition
        else UNASSIGNED_LABEL
    )


if not documents:
    st.sidebar.caption("No documents yet.")
else:
    # Narrowed before the picker, which otherwise lists every document the
    # user owns and has to be scrolled through. Course, then edition, then
    # status, each one's options taken from what the one above left, so no
    # combination can come back empty and leave nothing to select
    # Each carries a `key`, so a delete that changes the options does not
    # silently reset the filter to "All" and widen the list underneath you
    course_pick = st.sidebar.selectbox(
        "Course",
        ["All", *sorted({course_of(d) for d in documents})],
        key="filter_course",
    )
    shown = [d for d in documents if course_pick in ("All", course_of(d))]

    edition_pick = st.sidebar.selectbox(
        "Edition",
        ["All", *sorted({d["edition_label"] or UNASSIGNED_LABEL for d in shown})],
        key="filter_edition",
    )
    shown = [
        d
        for d in shown
        if edition_pick in ("All", d["edition_label"] or UNASSIGNED_LABEL)
    ]

    status_pick = st.sidebar.selectbox(
        "Status", ["All", *sorted({d["status"] for d in shown})], key="filter_status"
    )
    shown = [d for d in shown if status_pick in ("All", d["status"])]

    # The edition is a filter now, so repeating it on every entry only costs
    # the width that hid the status
    labels = {d["id"]: document_label(d, edition=False) for d in shown}
    ids = list(labels)

    # The widget owns `watch_id` through its key, so the selection survives a
    # rerun. Passing `index` instead would change the widget's identity every
    # time the selection changes, and Streamlit would discard the new pick
    if st.session_state.get("watch_id") not in ids:
        st.session_state["watch_id"] = ids[0]
    st.sidebar.selectbox(
        "Document",
        ids,
        key="watch_id",
        format_func=lambda i: labels[i],
    )
    # One line of legend, rather than the word on every entry
    st.sidebar.caption("🟢 done　🟠 working　🔴 failed　⚪ queued")
    selected_id = st.session_state["watch_id"]

    if st.sidebar.button("Ingest", width="stretch"):
        response = api("POST", f"/documents/{selected_id}/ingest")
        if response.status_code == 202:
            st.sidebar.info("Ingestion started")
        else:
            st.sidebar.warning(f"{response.status_code}: {detail_of(response)}")

    with st.sidebar.popover("Delete"):
        # Named, not "the selected document": the picker can move under you
        # when a delete changes what the filters above match
        st.warning(f"Delete **{labels[selected_id]}**?")
        st.caption("Removes the row, its chunks and the uploaded file.")
        if st.button("Yes, delete", type="primary"):
            response = api("DELETE", f"/documents/{selected_id}")
            if response.status_code == 204:
                # No need to clear `watch_id`: on the rerun the id is gone from
                # the list, and the guard above falls back to the first entry
                st.rerun()
            else:
                st.error(f"{response.status_code}: {detail_of(response)}")

    # ---- assignment of the selected document -----------------------------

    current = assignment.get(selected_id)
    with st.sidebar.expander(
        "Assigned to "
        + (
            edition_labels.get(current["edition_id"], "an edition")
            if current
            else "nothing"
        )
    ):
        if not edition_labels:
            st.caption("No editions exist yet. Create one further down.")
        else:
            course_ids = [c for c in course_names if editions_of.get(c)]
            assigned_course = (
                next(
                    (
                        e["course_id"]
                        for e in editions
                        if e["id"] == current["edition_id"]
                    ),
                    None,
                )
                if current
                else None
            )
            course_choice = st.selectbox(
                "Course",
                course_ids,
                index=(
                    course_ids.index(assigned_course)
                    if assigned_course in course_ids
                    else 0
                ),
                format_func=lambda i: course_names[i],
                key="assign_course",
            )
            choices = editions_of[course_choice]
            target = st.selectbox(
                "Edition",
                list(choices),
                index=(
                    list(choices).index(current["edition_id"])
                    if current and current["edition_id"] in choices
                    else 0
                ),
                format_func=lambda i: choices[i],
                key="assign_edition",
            )
            role = st.selectbox(
                "Role",
                ROLES,
                index=ROLES.index(current["role"]) if current else 0,
                format_func=enum_label,
                key="assign_role",
            )
            week = st.number_input(
                "Week",
                min_value=1,
                max_value=52,
                value=current["week"] if current else None,
                step=1,
                placeholder="optional",
                key="assign_week",
            )

            left, right = st.columns(2)
            if left.button("Assign", width="stretch"):
                body = {"role": role, "week": int(week) if week else None}
                response = api(
                    "PUT",
                    f"/editions/{target}/documents/{selected_id}",
                    json=body,
                )
                if response.status_code in (200, 201):
                    st.rerun()
                else:
                    st.error(f"{response.status_code}: {detail_of(response)}")

            if right.button("Detach", width="stretch", disabled=current is None):
                response = api(
                    "DELETE",
                    f"/editions/{current['edition_id']}/documents/{selected_id}",
                )
                if response.status_code == 204:
                    st.rerun()
                else:
                    st.error(f"{response.status_code}: {detail_of(response)}")

    @st.fragment(run_every=2)
    def status_panel() -> None:
        """Poll the status endpoint without rerunning the rest of the page."""
        document_id = st.session_state.get("watch_id")
        # A stale key would otherwise 422 every two seconds
        if document_id not in labels:
            return
        try:
            response = api("GET", f"/documents/{document_id}/status")
        except requests.RequestException:
            st.caption("Backend unreachable")
            return
        if response.status_code != 200:
            st.caption(f"status returned {response.status_code}")
            return

        state = response.json()
        phase = state["status"]
        left, right = st.columns(2)
        left.metric("Status", phase)
        right.metric("Chunks", state["chunk_count"])

        if phase == "failed":
            st.status("Failed", state="error")
        else:
            percent, text = PROGRESS[phase]
            st.progress(percent, text=text)

        if state["error"]:
            st.error(state["error"])

    with st.sidebar:
        status_panel()

# --------------------------------------------------------------------------
# Sidebar: retrieval levers
# --------------------------------------------------------------------------

st.sidebar.divider()

# None starts a new conversation, and the backend answers with the id it used
st.session_state.setdefault("conversation_id", None)

conversations = get_list("/chat/conversations")
# None is the first entry, so picking it starts a new conversation
titles: dict[str | None, str] = {None: "New conversation"}
# The title is generated from the question, so asking the same thing twice
# produces two identical labels and the picker cannot tell them apart. Repeats
# are numbered, newest first, the way a file manager numbers them
seen: Counter[str] = Counter()
for conversation in conversations:
    title: str = conversation["title"]
    seen[title] += 1
    titles[conversation["conversation_id"]] = (
        title if seen[title] == 1 else f"{title} ({seen[title]})"
    )

current: str | None = st.session_state["conversation_id"]
# No `key`: with one, Streamlit keeps the widget's value and ignores `index`,
# so the picker could not follow the conversation the backend just created
chosen: str | None = st.sidebar.selectbox(
    "Conversation",
    list(titles),
    index=list(titles).index(current) if current in titles else 0,
    format_func=lambda chat_id: titles[chat_id],
)

if chosen != current:
    # Deliberately no `st.rerun()` here. A rerun inside this run would happen
    # before the delete button below is evaluated, so its click would survive
    # into the next run and delete whatever was opened in the meantime
    st.session_state["messages"] = (
        [
            message
            for turn in get_list(f"/chat/conversations/{chosen}")
            for message in (
                {"role": "user", "content": turn["question"]},
                {
                    "role": "assistant",
                    "content": turn["answer"],
                    "sources": turn["sources"],
                },
            )
        ]
        if chosen
        else []
    )
    st.session_state["conversation_id"] = chosen

# Deleting cascades to every answer in the conversation, so it takes two
# deliberate actions rather than one click
confirmed: bool = st.sidebar.checkbox(
    "Allow deleting", value=False, disabled=chosen is None
)
if st.sidebar.button(
    "Delete this conversation",
    use_container_width=True,
    disabled=chosen is None or not confirmed,
):
    api("DELETE", f"/chat/conversations/{chosen}")
    st.session_state["messages"] = []
    st.session_state["conversation_id"] = None
    st.rerun()

with st.sidebar.expander("Retrieval", expanded=False):
    retrieval_mode = st.selectbox(
        "Mode",
        ["dense", "keyword", "hybrid", "none"],
        help="How a search ranks. `none` retrieves nothing and is the baseline",
    )
    top_k = st.slider("top_k", 1, 20, 5, help="How many chunks the model is given")
    candidates = st.slider(
        "candidates", 10, 200, 20, step=10, help="How many rows ranked before top_k"
    )
    rerank = st.checkbox(
        "rerank",
        value=False,
        # `none` retrieves nothing, so there would be nothing to rescore
        disabled=retrieval_mode == "none",
        help="Rescore the candidates with a reranker, then keep top_k",
    )
    agentic = st.checkbox(
        "agentic",
        value=False,
        # The backend rejects this pairing: every search would return nothing
        disabled=retrieval_mode == "none",
        help="Let the model decide whether and how often to search, each "
        "search using the mode above",
    )
    gate = st.checkbox(
        "gate",
        value=True,
        help="Judge whether the sources support the question, and refuse "
        "instead of answering when they do not",
    )
    # One scope at a time, so the filters cannot intersect to nothing. The API
    # still accepts them together, which is what the agent will need later
    scope_mode = st.radio(
        "Scope",
        ["Everything", "Course", "Documents"],
        horizontal=True,
        help="What the search may look at",
    )

    course_scope: str | None = None
    edition_scope: str | None = None
    document_scope: list[str] = []
    week_scope: list[int] = []

    if scope_mode == "Course":
        course_scope = st.selectbox(
            "Course",
            list(course_names),
            format_func=lambda course_id: course_names[course_id],
        )
        of_course = editions_of.get(course_scope, {})
        edition_scope = st.selectbox(
            "Lecture edition",
            [None, *of_course],
            format_func=lambda eid: of_course[eid] if eid else "All editions",
            help="Material assigned to no edition is never in scope here",
        )
        # A week number only means something inside one edition, so without a
        # chosen edition this offers every week of the course and matches that
        # week in all of them
        offered: set[int] = (
            weeks_of.get(edition_scope, set())
            if edition_scope
            else {w for eid in of_course for w in weeks_of.get(eid, set())}
        )
        week_scope = st.multiselect(
            "Weeks",
            sorted(offered),
            format_func=lambda week: f"Week {week}",
            help="Empty searches every week",
        )
    elif scope_mode == "Documents":
        ready = [d for d in documents if d["status"] == "done"]
        # One entry per edition that has ingested material in it
        lectures: list[str] = sorted(
            {
                single
                for d in ready
                if d["edition_label"]
                for single in d["edition_label"].split("; ")
            }
        )
        lecture_filter = st.selectbox(
            "Lecture",
            [None, *lectures],
            format_func=lambda name: name or "All documents",
            help="Narrows the list below. What is already picked stays picked",
        )
        # No status, since everything listed here is already ingested
        visible = {
            d["id"]: document_label(d, status=False)
            for d in ready
            if lecture_filter is None
            or (d["edition_label"] and lecture_filter in d["edition_label"])
        }
        st.session_state.setdefault("picked", set())
        chosen = st.multiselect(
            "Documents",
            list(visible),
            default=[i for i in st.session_state["picked"] if i in visible],
            format_func=lambda document_id: visible[document_id],
            placeholder="Pick at least one",
        )
        # The widget only ever sees what the filter shows, so its answer
        # replaces those and everything the filter hides is kept
        st.session_state["picked"] = (st.session_state["picked"] - set(visible)) | set(
            chosen
        )
        document_scope = [
            d["id"] for d in ready if d["id"] in st.session_state["picked"]
        ]

        hidden: int = len(document_scope) - len(chosen)
        if hidden:
            st.caption(f"{len(document_scope)} in scope, {hidden} hidden by the filter")
        if document_scope and st.button("Clear the selection"):
            st.session_state["picked"] = set()
            st.rerun()

# --------------------------------------------------------------------------
# Main area: chat
# --------------------------------------------------------------------------

st.title("Lecture mentor")


# Fenced blocks and inline spans, captured so `split` keeps them
CODE = re.compile(r"(```.*?```|`[^`\n]*`)", re.DOTALL)


# Streamlit renders maths between `$` and `$$` and has no setting for the
# LaTeX pairs models write: https://github.com/streamlit/streamlit/issues/9272
# The two substitutions follow huggingface.co/spaces/Intel/hebrew-math-tutor,
# src/streamlit_app.py.
def as_streamlit_latex(answer: str) -> str:
    """Rewrite LaTeX math delimiters into the ones Streamlit renders.

    Code is left alone, so an answer explaining that inline maths is written
    as `\\(x\\)` keeps the delimiters it is talking about.

    Parameters
    ----------
    answer : str
        The answer as the model wrote it.

    Returns
    -------
    str
        The same text, with inline maths in `$` and displayed maths in `$$`.
    """
    parts: list[str] = CODE.split(answer)
    for position, part in enumerate(parts):
        if position % 2:  # A captured code span
            continue
        part = re.sub(r"\\\[(.+?)\\\]", r"$$\1$$", part, flags=re.DOTALL)
        parts[position] = re.sub(r"\\\((.+?)\\\)", r"$\1$", part, flags=re.DOTALL)

    return "".join(parts)


def cite_position(pages: list[int], locator: str) -> str:
    """Write a source's position the way its unit reads.

    Mirrors `cite_position` in the backend's `retrieval/rag.py`. The two
    services share no code, so the wording is duplicated rather than imported.

    Parameters
    ----------
    pages : list[int]
        The pages a chunk covers, or the first and last line of a span.
    locator : str
        `page` or `line`, from the source. Anything else is read as `page`.

    Returns
    -------
    str
        `p. 12, 13`, `lines 120-156`, or `p. ?` when nothing was recorded.
    """
    if not pages:
        return "p. ?"
    if locator == "line":
        first, last = pages[0], pages[-1]
        return f"line {first}" if first == last else f"lines {first}-{last}"
    return f"p. {', '.join(map(str, pages))}"


def render_sources(sources: list[dict], key: str) -> None:
    """Show the sources the model was given, one at a time behind a picker.

    The label matches the `[S1]` citations in the answer, so a citation can be
    opened and checked against the chunk it points at. One picker rather than
    one expander each, because `top_k` can be 20.

    Parameters
    ----------
    sources : list[dict]
        The chunks the model was given, in the order it was given them.
    key : str
        Distinguishes this picker from the ones on other messages. Streamlit
        widgets collide otherwise.
    """
    if not sources:
        return

    labels: dict[int, str] = {}
    for position, hit in enumerate(sources, start=1):
        where: str = cite_position(hit["pages"], hit.get("locator", "page"))
        labels[position] = f"[S{position}] {hit['document_title']}, {where}"

    with st.expander(f"Sources ({len(sources)})"):
        picked: int = st.selectbox(
            "Source",
            list(labels),
            format_func=lambda position: labels[position],
            label_visibility="collapsed",
            key=f"source-{key}",
        )
        hit = sources[picked - 1]
        # A reopened conversation has no scores: they belonged to the search
        # that ran then and are not stored per chunk
        caption: list[str] = []
        if hit.get("carried"):
            # No search this turn ranked it, so its scores would read 0.000
            caption.append("from earlier in this conversation")
        else:
            if hit.get("rerank_score") is not None:
                caption.append(f"rerank {hit['rerank_score']:.3f}")
            if hit.get("score") is not None:
                caption.append(f"score {hit['score']:.3f}")
        caption.append(f"chunk {hit['chunk_index']}")
        st.caption(", ".join(caption))
        st.markdown(hit["content"])


st.session_state.setdefault("messages", [])

for position, message in enumerate(st.session_state["messages"]):
    with st.chat_message(message["role"]):
        st.markdown(as_streamlit_latex(message["content"]))
        render_sources(message.get("sources", []), key=str(position))

question = st.chat_input("Ask about your lecture material")
if question:
    st.session_state["messages"].append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    sources: list[dict] = []
    # The request blocks for several seconds and an empty bubble reads as a
    # hang. Real stage ticks need the backend to report them, which it does not
    waiting: str = (
        "Writing the answer"
        if retrieval_mode == "none"
        else f"Searching your material, {retrieval_mode}"
    )
    with st.chat_message("assistant"), st.spinner(waiting):
        try:
            response = api(
                "POST",
                "/chat",
                json={
                    "question": question,
                    "conversation_id": st.session_state["conversation_id"],
                    "retrieval_mode": retrieval_mode,
                    "agentic": agentic,
                    "top_k": top_k,
                    "candidates": candidates,
                    "rerank": rerank,
                    "gate": gate,
                    "document_ids": document_scope or None,
                    "edition_id": edition_scope,
                    "course_id": course_scope,
                    "weeks": week_scope or None,
                },
            )
        except requests.RequestException as exc:
            answer = f"Backend unreachable: {exc}"
        else:
            if response.status_code == 200:
                payload = response.json()
                answer = payload["answer"]
                sources = payload["sources"]
                st.session_state["conversation_id"] = payload["conversation_id"]
            else:
                # A stale id would otherwise 404 every later question too
                if response.status_code == 404:
                    st.session_state["conversation_id"] = None
                answer = f"{response.status_code}: {response.text}"
        st.markdown(as_streamlit_latex(answer))
        # The index this answer is about to take, so the picker survives the
        # rerun that repaints it from the history
        render_sources(sources, key=str(len(st.session_state["messages"])))

    st.session_state["messages"].append(
        {"role": "assistant", "content": answer, "sources": sources}
    )
