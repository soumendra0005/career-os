"""Native Streamlit forms for the local planner."""

import sqlite3
from datetime import date

import streamlit as st

from career_os.config import load_config
from career_os.db.migrations import GOAL_STATUSES, TASK_PRIORITIES, TASK_STATUSES
from career_os.planning import Planner
from career_os.health import database_error_message


def _label(value: str) -> str:
    return value.replace("_", " ").title()


def _calendar_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _editor(planner: Planner, kind: str, row: dict, goals: dict) -> None:
    task = kind == "task"
    statuses = TASK_STATUSES if task else GOAL_STATUSES
    date_key = "due_date" if task else "target_date"
    action = "Save" if row else "Create"
    version = st.session_state.get("planner_version", 0)
    prefix = f"{kind}-{row.get('id', 'new')}-{version}"
    with st.form(prefix):
        title = st.text_input("Title", row.get("title", ""), key=prefix + "-title")
        description = st.text_area(
            "Description", row.get("description", ""), key=prefix + "-description"
        )
        left, right = st.columns(2)
        status = left.selectbox(
            "Status", statuses, statuses.index(row.get("status", statuses[0])),
            format_func=_label, key=prefix + "-status",
        )
        # A None default keeps the native clear button available on edits too.
        calendar_key = prefix + "-date"
        if calendar_key not in st.session_state:
            st.session_state[calendar_key] = _calendar_date(row.get(date_key))
        day = right.date_input(
            f"{_label(date_key)} (optional)", value=None, key=calendar_key,
            min_value=date.min, max_value=date.max, format="DD/MM/YYYY",
        )
        fields = dict(title=title, description=description, status=status)
        fields[date_key] = day
        if task:
            fields["priority"] = left.selectbox(
                "Priority", TASK_PRIORITIES,
                TASK_PRIORITIES.index(row.get("priority", "medium")),
                format_func=_label, key=prefix + "-priority",
            )
            fields["goal_id"] = right.selectbox(
                "Goal", list(goals), list(goals).index(row.get("goal_id") or 0),
                format_func=goals.get, key=prefix + "-goal",
            ) or None
        submitted = st.form_submit_button(f"{action} {kind}", type="primary")

    if submitted:
        if row:
            update = planner.update_task if task else planner.update_goal
            saved = update(row["id"], **fields)
        else:
            create = planner.create_task if task else planner.create_goal
            saved = create(**fields)
        st.session_state.planner_version = version + 1
        st.session_state.planner_notice = (
            f"{kind.title()} #{saved['id']} {'updated' if row else 'created'}. "
            "Filters may hide this record."
        )
        st.rerun()


def _workspace(planner: Planner) -> None:
    kind = st.radio("Manage", ["goal", "task"], format_func=_label, horizontal=True)
    task = kind == "task"
    goals = {0: "Unassigned"}
    for goal in planner.list_goals():
        goals[goal["id"]] = f"#{goal['id']} {goal['title']} ({goal['status']})"

    statuses = TASK_STATUSES if task else GOAL_STATUSES
    columns = st.columns(3)
    status = columns[0].selectbox(
        "Filter by status", ("all", *statuses), format_func=_label, key=kind + "-filter"
    )
    filters = {} if status == "all" else {"status": status}
    if task:
        priority = columns[1].selectbox(
            "Filter by priority", ("all", *TASK_PRIORITIES), format_func=_label
        )
        if priority != "all":
            filters["priority"] = priority
        choices = {"all": "All goals", **goals}
        selection = columns[2].selectbox(
            "Filter by goal", list(choices), format_func=choices.get
        )
        if selection != "all":
            filters["goal_id"] = selection or None
    rows = planner.list_tasks(**filters) if task else planner.list_goals(**filters)
    selected = {}
    if rows:
        display = []
        date_label = "Due" if task else "Target"
        for row in rows:
            item = {"ID": row["id"], "Title": row["title"], "Status": _label(row["status"])}
            if task:
                item.update(Priority=_label(row["priority"]), Goal=goals[row["goal_id"] or 0])
            item[date_label] = _calendar_date(row["due_date" if task else "target_date"])
            display.append(item)
        st.dataframe(
            display, hide_index=True, width="stretch",
            column_config={date_label: st.column_config.DateColumn(format="DD/MM/YYYY")},
        )
        labels = {0: f"New {kind}"}
        labels.update({r["id"]: f"#{r['id']} {r['title']}" for r in rows})
        record_id = st.selectbox(
            "Create or edit", list(labels), format_func=labels.get, key=kind + "-edit"
        )
        selected = next((r for r in rows if r["id"] == record_id), {})
    elif filters:
        st.info(f"No matching {kind}s. Try clearing the filters.")
    else:
        st.info(f"No {kind}s yet. Create your first one below.")

    st.subheader(f"{'Edit' if selected else 'New'} {kind}")
    st.caption("Choose Cancelled to keep task history." if task else
               "Choose Archived to keep the goal and its linked tasks.")
    _editor(planner, kind, selected, goals)


def page_goals_and_tasks() -> None:
    st.title("Goals & Tasks")
    if not st.session_state.get("db_ready"):
        st.error(st.session_state.get("db_error") or "Database unavailable. Check System Health.")
        return
    notice = st.session_state.pop("planner_notice", None)
    if notice:
        st.success(notice)
    try:
        _workspace(Planner(load_config().db_path))
    except (ValueError, LookupError) as exc:
        st.error(str(exc))
    except (sqlite3.Error, OSError) as exc:
        st.error(database_error_message(exc))
