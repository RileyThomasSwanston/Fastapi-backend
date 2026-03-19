# app/extract.py
import anthropic, json, textwrap
from typing import Tuple, Dict
from ...core.config import settings

SYSTEM = "You are a strict information extractor. Return ONLY valid JSON. Do not invent data."

def build_prompt(ocr_text: str) -> str:
    return textwrap.dedent(f"""
    Extract patient registration fields, emergency contact information, and ICT (In Case of Trouble) contacts in STRICT JSON.

    Rules:
    - If a field is missing or unreadable, return null.
    - Use formats: dates as YYYY-MM-DD, phone in E.164 if possible, ZIP 5 or 9.
    - Do not guess. Do not add fields.
    - Include "field_confidence" with 0..1 floats per field (your best calibrated estimate).
    - Also include a short "source" string for each field (e.g., nearby label or a short snippet).
    - For emergency contacts: extract ALL emergency contacts, caregivers, or emergency contact persons found in the document.
      Return as an array. If none found, return empty array [].
    - For contactType: determine if the contact is "Emergency Contact", "Caregiver", or "Both" based on context in the document.
      If it's clearly an emergency contact, use "Emergency Contact". If it's clearly a caregiver, use "Caregiver".
      If the document indicates the person serves both roles, use "Both". If unclear, use "Emergency Contact" as default.
    - For relationshipToPatient: extract the relationship and normalize to one of these exact values:
      "None", "Aunt", "Caretaker", "Cousin", "Daughter", "Fiancé", "Friend", "Other", "Parent", "Relative", "Sibling", "Son", "Spouse".
      Common variations: "Mom"/"Mother" → "Parent", "Dad"/"Father" → "Parent", "Wife"/"Husband" → "Spouse", 
      "Brother"/"Sister" → "Sibling", "Son"/"Daughter" → keep as is, "Uncle" → "Relative", etc.
    - For ICT contacts: extract ALL referring physicians, authorizing PCPs, specialists, insurance case managers, and other medical/insurance contacts.
      Return as an array. If none found, return empty array [].
    - For ICT type: determine the type based on context and normalize to one of these exact values:
      "Authorizing PCP", "Referring PCP", "Specialist", "Insurance CM", or null if unclear.
      Look for keywords like: "referring physician", "referring doctor", "referring PCP" → "Referring PCP";
      "authorizing physician", "authorizing doctor", "authorizing PCP", "PCP" → "Authorizing PCP";
      "specialist", "specialty", "specialist doctor" → "Specialist";
      "insurance case manager", "case manager", "insurance CM", "CM" → "Insurance CM".
      If the document mentions insurance information but no specific contact, you may still extract insurance-related contacts as "Insurance CM".
    - For ICT contacts, extract: name, group (practice group, clinic name, or organization), email, phone number, and fax number if available.
    - For insurance information: extract ALL insurance information found in the document (insurance cards, policy information, etc.).
      Return as an array. Members can have up to 4 insurances. If none found, return empty array [].
    - For insurance extraction, look for:
      - Insurance/Payer name (e.g., "Humana", "United Health", "CarePlus", "Devoted", "Medicare", "Medicaid")
      - Member ID / Subscriber ID (NOTE: For Medicare/Straight Medicare plans, this ID might actually be the Original Medicare ID/MBI)
      - Original Medicare ID (universal ID - if available separately from plan ID, or if the Member ID shown is actually the Medicare ID)
      - Group Number (if applicable)
      - Plan Type indicators: Look for keywords like "Medicare Advantage", "MA", "MAPD", "PPO MAPD", "Medicaid", "MCD", "Commercial", "D-SNP", "DSNP", "Dual", "Gold", "Choice", "Original Medicare", "Traditional Medicare", "Straight Medicare"
      - Effective Date (coverage start date)
      - Termination/End Date (coverage end date - if applicable)
      - Subscriber Relationship (Self, Spouse, Child, etc.) - normalize to lowercase: "self", "spouse", "child"
      - Subscriber Information (if different from patient): First Name, Last Name, DOB
    - Plan Type detection: Use keywords found in the document to determine plan type:
      - "Medicare Advantage", "MA", "MAPD", "PPO MAPD", "Gold", "Choice" → "Medicare Advantage"
      - "Medicaid", "MCD" → "Medicaid"
      - "Commercial", "Group", "Employer" → "Commercial"
      - "D-SNP", "DSNP", "Dual", "Dual Eligible" → "D-SNP"
      - "Medicare", "Original Medicare", "Traditional Medicare", "Straight Medicare" → "Straight Medicare"
    - IMPORTANT: For Medicare/Straight Medicare plans, the "Member ID" field on the card is often the Original Medicare ID (MBI - Medicare Beneficiary Identifier).
      If you see a Medicare plan and the Member ID looks like an MBI (11 characters, alphanumeric), you should:
      - Put that ID in BOTH memberId AND originalMedicareId fields, OR
      - Put it in originalMedicareId and leave memberId empty if there's no separate plan-specific ID
    - For multiple insurances: Extract all insurance cards/sections separately. Maintain hierarchy if indicated (Primary, Secondary, etc.).

    JSON schema keys (exactly these):
    {{
      "data": {{
        "firstName": null, "lastName": null, "psMRN": null, "receivedDate": null,
        "dob": null, "gender": null, "preferredLanguage": null,
        "addressInformation": {{
          "streetNumber": null, "streetName": null, "unit": null, "city": null,
          "county": null, "state": null, "zipCode": null, "country": null
        }},
        "homePhone": null, "mobilePhone": null, "workPhone": null,
        "email": null, "allergies": null,
        "emergencyContacts": [
          {{
            "contactType": null,
            "name": null,
            "email": null,
            "phoneNumber": null,
            "relationshipToPatient": null
          }}
        ],
        "ictContacts": [
          {{
            "type": null,
            "name": null,
            "group": null,
            "emailAddress": null,
            "phoneNumber": null,
            "faxPhone": null
          }}
        ],
        "insuranceInfo": [
          {{
            "payerName": null,
            "memberId": null,
            "groupNumber": null,
            "planType": null,
            "originalMedicareId": null,
            "effectiveDate": null,
            "terminationDate": null,
            "subscriberRelationship": null,
            "subscriberFirstName": null,
            "subscriberLastName": null,
            "subscriberDob": null
          }}
        ]
      }},
      "field_confidence": {{}},
      "field_source": {{}}
    }}

    OCR TEXT START
    {ocr_text}
    OCR TEXT END
    """)

def run_claude(ocr_text: str) -> Dict:
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    msg = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=4000,  # Increased to accommodate emergency contact, ICT contact, and insurance data
        temperature=0,
        system=SYSTEM,
        messages=[{"role": "user", "content": build_prompt(ocr_text)}]
    )
    txt = msg.content[0].text if msg.content else "{}"
    
    # Try to parse JSON directly
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        # Fallback: extract JSON from text if it's wrapped in markdown or other text
        start_idx = txt.find("{")
        end_idx = txt.rfind("}") + 1
        if start_idx >= 0 and end_idx > start_idx:
            try:
                return json.loads(txt[start_idx:end_idx])
            except json.JSONDecodeError:
                pass
    
    # If all parsing fails, return empty structure
    return {"data": {}, "field_confidence": {}, "field_source": {}}
