"""
FREE WhatsApp FAQ bot (no AI, no paid services).
Customers see tappable buttons/menus. You only edit the section marked
"EDIT THIS PART" below. Everything else can stay as it is.
"""
import hashlib, hmac, json, os
import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

# =====================  EDIT THIS PART  =====================
BUSINESS_NAME = "Sunrise Bakery"

# Each entry = one "screen" the customer can see.
#   text     : the message shown
#   options  : tappable choices -> (id, label). Label max 20 characters.
#              The id must match the name of another entry below.
#   keywords : if the customer TYPES one of these words, show this screen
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
        "text": "Our prices:\n• Bread loaf: ₹60\n• Cake (500g): ₹450\n• Cookies (box): ₹200",
        "options": [("order", "Place an order"), ("menu", "Main menu")],
        "keywords": ["price", "prices", "cost", "rate", "how much"],
    },
    "hours": {
        "text": "We are open every day, 8 AM to 9 PM.",
        "options": [("location", "Our location"), ("menu", "Main menu")],
        "keywords": ["hours", "open", "timing", "timings", "close"],
    },
    "order": {
        "text": "To order, please send: item name, quantity, and delivery address. "
                "We will confirm shortly.",
        "options": [("prices", "See prices"), ("menu", "Main menu")],
        "keywords": ["order", "buy", "book"],
    },
    "location": {
        "text": "Find us at: 12 Main Street, Pune.\nMap: https://maps.google.com",
        "options": [("hours", "Opening hours"), ("menu", "Main menu")],
        "keywords": ["location", "address", "where", "map"],
    },
    "human": {
        "text": "Sure! Please call or message us on +91 98765 43210 and a "
                "team member will help you.",
        "options": [("menu", "Main menu")],
        "keywords": ["human", "agent", "person", "call", "help"],
    },
}
FALLBACK_TEXT = "Sorry, I didn't understand that. Please pick an option below 👇"
# ===================  END OF EDIT SECTION  ===================

WA_TOKEN = os.environ["WA_TOKEN"]
WA_PHONE_ID = os.environ["WA_PHONE_ID"]
VERIFY_TOKEN = os.environ["WA_VERIFY_TOKEN"]
APP_SECRET = os.environ["WA_APP_SECRET"]
GRAPH_URL = f"https://graph.facebook.com/v21.0/{WA_PHONE_ID}/messages"

app = FastAPI()
SEEN: set[str] = set()


@app.get("/")
async def home():
    return {"status": "bot is running"}


@app.get("/webhook")  # Meta calls this once when you connect the webhook
async def verify(request: Request):
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == VERIFY_TOKEN:
        return PlainTextResponse(q["hub.challenge"])
    raise HTTPException(403)


@app.post("/webhook")  # Meta calls this for every customer message
async def incoming(request: Request, tasks: BackgroundTasks):
    raw = await request.body()
    sig = request.headers.get("X-Hub-Signature-256", "")
    good = "sha256=" + hmac.new(APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good):
        raise HTTPException(403)

    value = json.loads(raw)["entry"][0]["changes"][0]["value"]
    for msg in value.get("messages", []):
        if msg["id"] in SEEN:
            continue
        SEEN.add(msg["id"])
        tasks.add_task(reply, msg["from"], msg)
    return {"ok": True}


def pick_screen(msg: dict) -> tuple[str, bool]:
    """Returns (screen_id, understood)."""
    if msg["type"] == "interactive":
        i = msg["interactive"]
        chosen = (i.get("button_reply") or i.get("list_reply"))["id"]
        return (chosen, True) if chosen in SCREENS else ("menu", False)
    if msg["type"] == "text":
        words = msg["text"]["body"].lower()
        for sid, s in SCREENS.items():
            if any(k in words for k in s["keywords"]):
                return sid, True
    return "menu", False


async def reply(to: str, msg: dict):
    screen_id, ok = pick_screen(msg)
    screen = SCREENS[screen_id]
    text = screen["text"] if ok else f"{FALLBACK_TEXT}\n\n{screen['text']}"
    opts = screen["options"]

    if len(opts) <= 3:  # buttons (max 3)
        interactive = {
            "type": "button",
            "body": {"text": text[:1024]},
            "action": {"buttons": [
                {"type": "reply", "reply": {"id": i, "title": t[:20]}} for i, t in opts
            ]},
        }
    else:  # list menu (max 10 rows)
        interactive = {
            "type": "list",
            "body": {"text": text[:1024]},
            "action": {
                "button": "Choose an option",
                "sections": [{"title": "Options", "rows": [
                    {"id": i, "title": t[:24]} for i, t in opts
                ]}],
            },
        }

    body = {"messaging_product": "whatsapp", "to": to,
            "type": "interactive", "interactive": interactive}
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(GRAPH_URL, json=body,
                         headers={"Authorization": f"Bearer {WA_TOKEN}"})
        if r.status_code >= 400:
            print("Send error:", r.status_code, r.text)
