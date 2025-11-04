from flask import Flask, request, jsonify
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from openai import OpenAI
import json
import os
from datetime import datetime, timedelta
import pytz

app = Flask(__name__)

# Configuration API
client = OpenAI(api_key=os.environ.get("ASSISTANT_API_KEY"))

# Scopes pour Google Calendar
SCOPES = ["https://www.googleapis.com/auth/calendar"]
CALENDAR_TIMEZONE = "Europe/Paris"

# Charger les identifiants OAuth
creds = Credentials.from_authorized_user_file("token.json", SCOPES)
service = build("calendar", "v3", credentials=creds)

# Route de test
@app.route("/")
def home():
    return "✅ Assistant Álamo Agenda connecté et opérationnel."

def interpret_instruction(instruction):
    """Utilise l'API OpenAI pour comprendre l'intention utilisateur."""

    if not client.api_key:
        raise RuntimeError("La clé ASSISTANT_API_KEY n'est pas configurée.")

    schema = {
        "name": "calendar_command",
        "schema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["add", "delete", "list", "unknown"],
                    "description": "Action à effectuer sur le calendrier."
                },
                "summary": {
                    "type": "string",
                    "description": "Titre de l'événement ou mot-clé à rechercher."
                },
                "date": {
                    "type": "string",
                    "description": "Date de l'événement au format ISO (YYYY-MM-DD)."
                },
                "time": {
                    "type": "string",
                    "description": "Heure de début de l'événement au format 24h (HH:MM)."
                }
            },
            "required": ["action"],
            "additionalProperties": False
        }
    }

    response = client.responses.create(
        model="gpt-4o-mini",
        input=[
            {
                "role": "system",
                "content": (
                    "Tu es un assistant francophone qui traduit, reformule et comprend les "
                    "demandes naturelles pour manipuler Google Calendar. Lorsque cela est "
                    "nécessaire, déduis les informations implicites (dates, heures, titres). "
                    "Réponds exclusivement au format JSON valide conforme au schéma."
                ),
            },
            {"role": "user", "content": instruction},
        ],
        response_format={"type": "json_schema", "json_schema": schema},
    )

    raw = None
    if hasattr(response, "output_text") and response.output_text:
        raw = response.output_text
    else:
        try:
            raw = response.output[0].content[0].text
        except (AttributeError, IndexError, KeyError):
            raw = None

    if not raw:
        raise ValueError("Réponse de l'assistant incomplète.")

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Impossible de décoder la réponse de l'assistant.") from exc

# Ajouter un événement
def add_event(summary, date_str, time_str=None):
    tz = pytz.timezone(CALENDAR_TIMEZONE)

    if time_str:
        time_formats = ["%H:%M", "%H:%M:%S"]
        parsed_time = None
        for fmt in time_formats:
            try:
                parsed_time = datetime.strptime(time_str, fmt).time()
                break
            except ValueError:
                continue
        if parsed_time is None:
            raise ValueError("Format d'heure invalide. Utilise HH:MM (24h).")

        start_naive = datetime.combine(datetime.strptime(date_str, "%Y-%m-%d").date(), parsed_time)
        start_time = tz.localize(start_naive)
        end_time = start_time + timedelta(hours=1)

        event = {
            "summary": summary,
            "start": {"dateTime": start_time.isoformat(), "timeZone": CALENDAR_TIMEZONE},
            "end": {"dateTime": end_time.isoformat(), "timeZone": CALENDAR_TIMEZONE},
        }
    else:
        start_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        end_date = start_date + timedelta(days=1)
        event = {
            "summary": summary,
            "start": {"date": start_date.isoformat()},
            "end": {"date": end_date.isoformat()},
        }

    created = service.events().insert(calendarId="primary", body=event).execute()
    return created.get("htmlLink")

# Supprimer un événement par mot-clé
def delete_event(keyword):
    now = datetime.utcnow().isoformat() + "Z"
    events_result = service.events().list(calendarId="primary", timeMin=now, maxResults=20, singleEvents=True, orderBy="startTime").execute()
    events = events_result.get("items", [])

    for event in events:
        if keyword.lower() in event["summary"].lower():
            service.events().delete(calendarId="primary", eventId=event["id"]).execute()
            return f"🗑️ Événement '{event['summary']}' supprimé."
    return "❌ Aucun événement correspondant trouvé."


def list_events(date_str=None, limit=10):
    tz = pytz.timezone(CALENDAR_TIMEZONE)
    time_min = datetime.utcnow().isoformat() + "Z"
    params = {
        "calendarId": "primary",
        "maxResults": limit,
        "singleEvents": True,
        "orderBy": "startTime",
        "timeMin": time_min,
    }

    if date_str:
        start_day = tz.localize(datetime.strptime(date_str, "%Y-%m-%d"))
        end_day = start_day + timedelta(days=1)
        params["timeMin"] = start_day.isoformat()
        params["timeMax"] = end_day.isoformat()

    events_result = service.events().list(**params).execute()
    return events_result.get("items", [])

# Endpoint principal pour parler à ton assistant
@app.route("/command", methods=["POST"])
def command():
    data = request.get_json()
    instruction = data.get("instruction")

    if not instruction:
        return jsonify({"error": "Aucune instruction reçue."}), 400

    try:
        parsed = interpret_instruction(instruction)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

    action = parsed.get("action", "unknown")

    if action == "add":
        summary = parsed.get("summary")
        date = parsed.get("date")
        time_value = parsed.get("time")

        if not summary or not date:
            return jsonify({"message": "❌ Impossible d'ajouter l'événement : informations manquantes."}), 400

        try:
            link = add_event(summary, date, time_value)
        except ValueError as exc:
            return jsonify({"message": f"❌ {exc}"}), 400

        message = f"🗓️ Événement '{summary}' ajouté pour le {date}{f' à {time_value}' if time_value else ''}."
        if link:
            message += f" Lien : {link}"
        return jsonify({"message": message})

    if action == "delete":
        keyword = parsed.get("summary")
        if not keyword:
            return jsonify({"message": "❌ Quel événement dois-je supprimer ?"}), 400
        result = delete_event(keyword)
        return jsonify({"message": result})

    if action == "list":
        date = parsed.get("date")
        events = list_events(date)
        if not events:
            return jsonify({"message": "ℹ️ Aucun événement trouvé."})

        formatted = []
        for event in events:
            start = event["start"].get("dateTime") or event["start"].get("date")
            summary = event.get("summary", "(sans titre)")
            formatted.append(f"• {summary} — {start}")

        return jsonify({"message": "\n".join(formatted)})

    return jsonify({"message": "❓ Je n’ai pas compris ta commande."})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
