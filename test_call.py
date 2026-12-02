"""
Minimal Twilio test call.

Reads settings from the .env file in the folder you run it from and places
a bare-bones call using Twilio's own demo message. It does not touch your
app's backend or database.

Run from the project root (the folder that contains .env):
    python test_call.py
"""
import base64
import sys
import urllib.error
import urllib.parse
import urllib.request

ENV_FILE = ".env"

env = {}
try:
    with open(ENV_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.split("#")[0].strip()
except FileNotFoundError:
    sys.exit(f"Could not find {ENV_FILE}. Run this from the folder that contains it.")

required = ["TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER", "SUPPORT_PHONE"]
missing = [k for k in required if not env.get(k)]
if missing:
    sys.exit(f"Missing values in {ENV_FILE}: {', '.join(missing)}")

sid = env["TWILIO_ACCOUNT_SID"]
token = env["TWILIO_AUTH_TOKEN"]

data = urllib.parse.urlencode({
    "To": env["SUPPORT_PHONE"],
    "From": env["TWILIO_FROM_NUMBER"],
    "Url": "http://demo.twilio.com/docs/voice.xml",  # Twilio's sample message
}).encode()

req = urllib.request.Request(
    f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json", data=data
)
auth = base64.b64encode(f"{sid}:{token}".encode()).decode()
req.add_header("Authorization", f"Basic {auth}")

print(f"Calling {env['SUPPORT_PHONE']} from {env['TWILIO_FROM_NUMBER']} ...")
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        print("OK", r.status)
        print(r.read().decode()[:500])
        print("\nIf your phone rings, a minimal call works on your account.")
except urllib.error.HTTPError as e:
    print("FAILED", e.code)
    print(e.read().decode())
except urllib.error.URLError as e:
    print("Network error:", e.reason)
