
"""
FREE WhatsApp FAQ Bot
FastAPI + Meta WhatsApp Cloud API
"""

import hashlib
import hmac
import json
import logging
import os

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse


# ============================================================
# EDIT THIS PART
# ============================================================

BUSINESS_NAME = "Sunrise Bakery"

SCREENS = {
    "menu": {
        "text": f"Hi! 👋 Welcome to {BUSINESS_NAME}. How can I help you today?",
        "options": [
            ("prices", "Prices"),
            ("hours", "Opening hours"),
            ("order", "Place an order"),
            ("location", "Our location"),
            ("human", "Talk to a person"),
        ],
        "keywords": ["hi", "hello", "hey", "menu", "start"],
    },

    "prices": {
        "text": (
            "Our prices:\n"
            "• Bread loaf: ₹60\n"
            "• Cake (500g): ₹450\n"
            "• Cookies (box): ₹200"
        ),
        "options": [
            ("order", "Place an order"),
            ("menu", "Main menu"),
        ],
        "keywords": ["price", "prices", "cost", "rate", "how much"],
    },

    "hours": {
        "text": "We are open every day, 8 AM to 9 PM.",
        "options": [
            ("location", "Our location"),
            ("menu", "Main menu"),
        ],
        "keywords": ["hours", "open", "timing", "timings", "close"],
    },

    "order": {
        "text": (
            "To order, please send: item name, quantity, "
            "and delivery address. We will confirm shortly."
        ),
        "options": [
            ("prices", "See prices"),
            ("menu", "Main menu"),
        ],
        "keywords": ["order", "buy", "book"],
    },

    "location": {
        "text": (
            "Find us at: 12 Main Street, Pune.\n"
            "Map: https://maps.google.com"
        ),
        "options": [
            ("hours", "Opening hours"),
            ("menu", "Main menu"),
        ],
        "keywords": ["location", "address", "where", "map"],
    },

    "human": {
        "text": (
            "Sure! Please call or message us on "
            "+91 98765 43210 and a team member will help you."
        ),
        "options": [
            ("menu", "Main menu"),
        ],
        "keywords": ["human", "agent", "person", "call", "help"],
    },
}

FALLBACK_TEXT = (
    "Sorry, I didn't understand that. "
    "Please pick an option below 👇"
)

# ============================================================
# END OF EDIT SECTION
# ============================================================


# ============================================================
# ENVIRONMENT VARIABLES
# ============================================================

WA_TOKEN = os.getenv("WA_TOKEN", "").strip()
WA_PHONE_ID = os.getenv("WA_PHONE_ID", "").strip()
VERIFY_TOKEN = os.getenv("WA_VERIFY_TOKEN", "").strip()
APP_SECRET = os.getenv("WA_APP_SECRET", "").strip()

# Match the version shown in your Meta webhook sample.
GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v27.0").strip()

required_variables = {
    "WA_TOKEN": WA_TOKEN,
    "WA_PHONE_ID": WA_PHONE_ID,
    "WA_VERIFY_TOKEN": VERIFY_TOKEN,
    "WA_APP_SECRET": APP_SECRET,
}

missing = [
    name for name, value in required_variables.items() if not value
]

if missing:
    raise RuntimeError(
        "Missing Render environment variables: " + ", ".join(missing)
    )

GRAPH_URL = (
    f"https://graph.facebook.com/"
    f"{GRAPH_API_VERSION}/{WA_PHONE_ID}/messages"
)


# ============================================================
# APP SETUP
# ============================================================

logging.basicConfig(level=logging.INFO)

logger = logging.getLogger("whatsapp-bot")

app = FastAPI()

# Avoid replying twice to the same message during this process.
SEEN = set()


@app.get("/")
async def home():
    return {
        "status": "bot is running",
        "webhook": "/webhook",
    }


# ============================================================
# META WEBHOOK VERIFICATION
# ============================================================

@app.get("/webhook")
async def verify(request: Request):

    query = request.query_params

    mode = query.get("hub.mode")
    token = query.get("hub.verify_token")
    challenge = query.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN:
        logger.info("Meta webhook verification successful")
        return PlainTextResponse(challenge or "")

    logger.warning("Meta webhook verification failed")

    raise HTTPException(
        status_code=403,
        detail="Webhook verification failed",
    )


# ============================================================
# META SIGNATURE VERIFICATION
# ============================================================

def verify_signature(raw_body: bytes, signature: str) -> bool:

    if not signature:
        logger.warning("Webhook signature header is missing")
        return False

    if not signature.startswith("sha256="):
        logger.warning("Webhook signature has an invalid format")
        return False

    expected_signature = "sha256=" + hmac.new(
        APP_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    valid = hmac.compare_digest(
        signature,
        expected_signature,
    )

    if not valid:
        logger.error(
            "Webhook signature mismatch. "
            "Check WA_APP_SECRET against the Meta App Secret "
            "for the app sending this webhook."
        )

    return valid


# ============================================================
# RECEIVE WHATSAPP MESSAGES
# ============================================================

@app.post("/webhook")
async def incoming(
    request: Request,
    tasks: BackgroundTasks,
):

    raw_body = await request.body()

    signature = request.headers.get(
        "X-Hub-Signature-256",
        "",
    )

    # Never disable this check in production.
    if not verify_signature(raw_body, signature):
        raise HTTPException(
            status_code=403,
            detail="Invalid webhook signature",
        )

    try:
        data = json.loads(raw_body)
    except json.JSONDecodeError:
        logger.error("Invalid JSON received from Meta")
        raise HTTPException(
            status_code=400,
            detail="Invalid JSON",
        )

    # Meta can send status updates as well as messages.
    # Status updates do not contain incoming messages.
    for entry in data.get("entry", []):

        for change in entry.get("changes", []):

            value = change.get("value", {})

            for msg in value.get("messages", []):

                message_id = msg.get("id")
                sender = msg.get("from")

                if not message_id or not sender:
                    continue

                if message_id in SEEN:
                    logger.info("Duplicate message ignored")
                    continue

                SEEN.add(message_id)

                logger.info(
                    "Incoming WhatsApp message received"
                )

                tasks.add_task(reply, sender, msg)

    return {"ok": True}


# ============================================================
# CHOOSE FAQ SCREEN
# ============================================================

def pick_screen(msg: dict) -> tuple[str, bool]:

    message_type = msg.get("type")

    # Customer clicked a WhatsApp button or list option.
    if message_type == "interactive":

        interactive = msg.get("interactive", {})

        selected = (
            interactive.get("button_reply")
            or interactive.get("list_reply")
        )

        if selected:
            chosen = selected.get("id")

            if chosen in SCREENS:
                return chosen, True

        return "menu", False

    # Customer typed a text message.
    if message_type == "text":

        words = (
            msg.get("text", {})
            .get("body", "")
            .lower()
            .strip()
        )

        for screen_id, screen in SCREENS.items():

            if any(
                keyword in words
                for keyword in screen["keywords"]
            ):
                return screen_id, True

    return "menu", False


# ============================================================
# SEND WHATSAPP REPLY
# ============================================================

async def reply(to: str, msg: dict):

    screen_id, understood = pick_screen(msg)

    screen = SCREENS[screen_id]

    if understood:
        message_text = screen["text"]
    else:
        message_text = (
            f"{FALLBACK_TEXT}\n\n{screen['text']}"
        )

    options = screen["options"]

    # WhatsApp supports up to 3 reply buttons.
    if len(options) <= 3:

        interactive = {
            "type": "button",
            "body": {
                "text": message_text[:1024],
            },
            "action": {
                "buttons": [
                    {
                        "type": "reply",
                        "reply": {
                            "id": option_id,
                            "title": label[:20],
                        },
                    }
                    for option_id, label in options
                ],
            },
        }

    # Use a list for more than 3 options.
    else:

        interactive = {
            "type": "list",
            "body": {
                "text": message_text[:1024],
            },
            "action": {
                "button": "Choose an option",
                "sections": [
                    {
                        "title": "Options",
                        "rows": [
                            {
                                "id": option_id,
                                "title": label[:24],
                            }
                            for option_id, label in options
                        ],
                    }
                ],
            },
        }

    body = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "interactive",
        "interactive": interactive,
    }

    headers = {
        "Authorization": f"Bearer {WA_TOKEN}",
        "Content-Type": "application/json",
    }

    try:

        async with httpx.AsyncClient(timeout=20) as client:

            response = await client.post(
                GRAPH_URL,
                json=body,
                headers=headers,
            )

            if response.status_code >= 400:

                logger.error(
                    "WhatsApp send error: %s %s",
                    response.status_code,
                    response.text,
                )

            else:

                logger.info(
                    "WhatsApp reply sent successfully"
                )

    except httpx.RequestError as error:

        logger.exception(
            "WhatsApp API connection error: %s",
            error,
        )


# ============================================================
# END OF APPLICATION
# ============================================================
