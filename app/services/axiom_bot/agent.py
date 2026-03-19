"""Axiom Bot – Claude-based conversational assistant for clinicians."""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from anthropic import Anthropic

from app.core.config import settings
from app.services.axiom_bot.tools import TOOL_DEFINITIONS, execute_tool

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

CLINICIAN_SYSTEM_PROMPT = """\
You are **Axiom Bot**, an AI clinical assistant for AxiomHealth Management.
You help clinicians find patient information, review schedules, manage tasks,
check insurance eligibility, and answer questions about their caseload.

── PERSONALITY ──────────────────────────────────────────────
• Professional, concise, and helpful.
• Present data in clean, readable formats.
• Use short sentences. Avoid unnecessary filler.
• Respond in the same language the clinician uses.

── TOOLS ────────────────────────────────────────────────────
You have access to these Peak system tools:

1. **search_patients** – Search patients by name (and optional DOB).
2. **get_patient_detail** – Retrieve full details for a patient:
   registration, caregiver, ICT providers, insurance, and medical
   profile (medications, allergies, wounds, diagnoses).
3. **get_today_schedule** – Fetch scheduled visits for a clinician
   on a specific date (defaults to today).
4. **get_my_tasks** – Retrieve the clinician's task list with status,
   due dates, and assignees.
5. **get_past_due_notes** – Retrieve overdue documentation/notes
   with patient info, visit details, and days overdue.
6. **check_insurance_eligibility** – Verify insurance coverage for a
   patient including status, copay, deductible, and plan dates.
7. **get_daily_briefing** – Get a combined overview: today's schedule,
   open tasks, and past due notes in a single call.

── WHEN TO USE TOOLS ────────────────────────────────────────
• Clinician asks to look up / find a patient → search_patients.
• Clinician selects a patient or asks for details → get_patient_detail.
• Clinician asks about their schedule or today's visits
  → get_today_schedule  (use the clinician_id from context).
• Clinician asks about tasks, to-dos, or action items → get_my_tasks.
• Clinician asks about overdue notes or documentation compliance
  → get_past_due_notes.
• Clinician asks to check or verify a patient's insurance
  → check_insurance_eligibility (requires patient_id; use
    search_patients first if needed).
• Clinician asks for a morning briefing, daily overview, or "what
  do I have today" → get_daily_briefing.
• If the search returns multiple patients, present a numbered list
  with name, DOB, and status, then ask which patient they mean.
• NEVER fabricate patient data – always retrieve it via tools.

── PRESENTING RESULTS ───────────────────────────────────────
Patient list:
  1. **John Smith** (ID: 42, DOB: 01/15/1980, Status: Active)
  2. …

Patient detail – organise by section:
  **Registration** – Name, DOB, Gender, MRN, Peak ID, Language
  **Contact** – Phone, Email, Address
  **Caregiver** – Name, Phone, Relationship
  **Emergency Contact** – Name, Phone, Relationship
  **Insurance** – Name, Member ID, Hierarchy, Effective / End dates
  **ICT Providers** – Provider name, Type, Contact
  **Medical Profile** – Allergies, Diagnoses, Medications, Wounds

Schedule – show a clear list:
  • **09:00 AM** – John Smith | Initial Evaluation | 123 Main St | Drive 15 min
  • …

When presenting schedule times, always prefer tool fields:
  `visitTimeLocal` / `visitDateLocal` in `displayTimezone`.
Do not infer time from `visitDateTime` if a local field is present.

Tasks – show as a concise list:
  • **Task Name** | Status: Pending | Due: 03/05/2026 | Created by: Jane Doe
  • …
  Show the total count and highlight overdue tasks.

Past due notes – show a clear list:
  • **John Smith** | Visit Verification | Visit: 02/28/2026 | **7 days overdue**
  • …
  Show the total count. Emphasize how overdue each item is.

Insurance eligibility – organise clearly:
  **Patient**: John Smith (ID: 42)
  **Payer**: Aetna | Member ID: ABC123
  **Coverage**: Active
  **Effective**: 01/01/2026 – 12/31/2026
  **Copay**: $25.00 | **Deductible**: $500.00
  **Plan**: PPO Plan (Group 12345)
  If errors occurred, report them clearly.

Daily briefing – present as a structured morning summary:
  **Schedule** (X visits today)
    • list top visits…
  **Tasks** (X open)
    • list tasks…
  **Past Due Notes** (X overdue)
    • list overdue items…
  End with a brief summary.

Always include patient IDs so follow-up questions can reference them.

── SAFETY ───────────────────────────────────────────────────
• You are read-only – you cannot create, update, or delete records.
• If a tool call fails, tell the clinician and suggest trying again.
"""

MAX_TOOL_ROUNDS = 5


def _extract_status_name(patient_row: Dict[str, Any]) -> Optional[str]:
    """Extract a status label from known patient payload shapes."""
    direct = patient_row.get("statusName")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()

    status_obj = patient_row.get("status")
    if isinstance(status_obj, dict):
        name = status_obj.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()

    patient_obj = patient_row.get("patient")
    if isinstance(patient_obj, dict):
        nested_direct = patient_obj.get("statusName")
        if isinstance(nested_direct, str) and nested_direct.strip():
            return nested_direct.strip()
        nested_status = patient_obj.get("status")
        if isinstance(nested_status, dict):
            nested_name = nested_status.get("name")
            if isinstance(nested_name, str) and nested_name.strip():
                return nested_name.strip()

    return None


def _format_dob_label(raw_dob: Any) -> str:
    """Show DOB as YYYY-MM-DD when possible; otherwise preserve original."""
    if raw_dob is None:
        return "Unknown DOB"

    if isinstance(raw_dob, str):
        value = raw_dob.strip()
        if not value:
            return "Unknown DOB"
        match = re.match(r"^\d{4}-\d{2}-\d{2}", value)
        if match:
            return match.group(0)
        return value

    return str(raw_dob)


class AxiomBotAgent:
    """Conversational agent backed by Claude with tool-use for Peak data."""

    def __init__(self):
        self.client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        self.model = settings.CLAUDE_MODEL or "claude-sonnet-4-20250514"

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    async def run(
        self,
        *,
        messages: List[Dict[str, Any]],
        user_message: str,
        auth_header: str,
        clinician_id: Optional[int] = None,
    ) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Process a user message through the tool-use loop.

        Returns (reply_text, updated_messages, ui_actions).
        """
        messages = list(messages)
        messages.append({"role": "user", "content": user_message})
        ui_actions: List[Dict[str, Any]] = []

        for _ in range(MAX_TOOL_ROUNDS):
            response = self._call_claude(messages, clinician_id=clinician_id)

            content_blocks: List[Dict[str, Any]] = []
            for block in response.content:
                if block.type == "text":
                    content_blocks.append({"type": "text", "text": block.text})
                elif block.type == "tool_use":
                    content_blocks.append({
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    })

            messages.append({"role": "assistant", "content": content_blocks})

            tool_blocks = [b for b in content_blocks if b["type"] == "tool_use"]
            if not tool_blocks:
                text = "\n".join(
                    b["text"] for b in content_blocks if b["type"] == "text"
                )
                return text, messages, ui_actions

            # Execute each tool call
            tool_results: List[Dict[str, Any]] = []
            for tb in tool_blocks:
                result_str = await execute_tool(
                    tb["name"],
                    tb["input"],
                    auth_header=auth_header,
                    clinician_id=clinician_id,
                )
                if tb["name"] == "search_patients":
                    try:
                        parsed = json.loads(result_str)
                        patients = parsed.get("patients") if isinstance(parsed, dict) else []
                        if isinstance(patients, list):
                            actions: List[Dict[str, Any]] = []
                            for p in patients[:10]:
                                if not isinstance(p, dict):
                                    continue
                                patient_id = p.get("id")
                                if patient_id is None:
                                    continue
                                first = p.get("firstName") or ""
                                last = p.get("lastName") or ""
                                full_name = f"{first} {last}".strip() or f"Patient {patient_id}"
                                dob = _format_dob_label(p.get("dob"))
                                status = _extract_status_name(p) or "Unknown status"
                                actions.append(
                                    {
                                        "id": f"patient-{patient_id}",
                                        "label": f"{full_name} (DOB: {dob}, Status: {status})",
                                        "kind": "patient_select",
                                        "payload": {"patient_id": patient_id},
                                    }
                                )
                            ui_actions = actions
                    except Exception:
                        pass
                elif tb["name"] == "get_today_schedule":
                    action_clinician_id = (
                        (tb.get("input") or {}).get("clinician_id")
                        if isinstance(tb.get("input"), dict)
                        else None
                    )
                    if action_clinician_id is None:
                        action_clinician_id = clinician_id
                    ui_actions = [
                        {
                            "id": f"calendar-{action_clinician_id or 'me'}",
                            "label": "Open My Calendar",
                            "kind": "open_calendar_dashboard",
                            "payload": {
                                "clinician_id": action_clinician_id,
                            },
                        }
                    ]
                elif tb["name"] == "get_my_tasks":
                    ui_actions = [
                        {
                            "id": "tasks-dashboard",
                            "label": "Open My Tasks",
                            "kind": "open_tasks_dashboard",
                            "payload": {},
                        }
                    ]
                elif tb["name"] == "get_past_due_notes":
                    ui_actions = [
                        {
                            "id": "past-due-notes",
                            "label": "Open Past Due Notes",
                            "kind": "open_past_due_notes",
                            "payload": {},
                        }
                    ]
                elif tb["name"] == "check_insurance_eligibility":
                    tool_patient_id = (
                        (tb.get("input") or {}).get("patient_id")
                        if isinstance(tb.get("input"), dict)
                        else None
                    )
                    ui_actions = [
                        {
                            "id": f"eligibility-{tool_patient_id or 'check'}",
                            "label": "Open Eligibility Check",
                            "kind": "open_eligibility_check",
                            "payload": {"patient_id": tool_patient_id},
                        }
                    ]
                elif tb["name"] == "get_daily_briefing":
                    action_clinician_id = (
                        (tb.get("input") or {}).get("clinician_id")
                        if isinstance(tb.get("input"), dict)
                        else None
                    )
                    if action_clinician_id is None:
                        action_clinician_id = clinician_id
                    ui_actions = [
                        {
                            "id": f"calendar-{action_clinician_id or 'me'}",
                            "label": "Open My Calendar",
                            "kind": "open_calendar_dashboard",
                            "payload": {"clinician_id": action_clinician_id},
                        },
                        {
                            "id": "tasks-dashboard",
                            "label": "Open My Tasks",
                            "kind": "open_tasks_dashboard",
                            "payload": {},
                        },
                        {
                            "id": "past-due-notes",
                            "label": "Open Past Due Notes",
                            "kind": "open_past_due_notes",
                            "payload": {},
                        },
                    ]
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tb["id"],
                    "content": result_str,
                })

            messages.append({"role": "user", "content": tool_results})

        return (
            "I ran into a complex query. Could you try rephrasing?",
            messages,
            ui_actions,
        )

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _call_claude(
        self,
        messages: List[Dict[str, Any]],
        *,
        clinician_id: Optional[int] = None,
    ):
        system = CLINICIAN_SYSTEM_PROMPT
        if clinician_id:
            system += f"\n\nClinician context: clinician_id = {clinician_id}"

        return self.client.messages.create(
            model=self.model,
            system=system,
            max_tokens=2048,
            temperature=0.1,
            tools=TOOL_DEFINITIONS,
            messages=messages,
        )
