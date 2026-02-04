import os
from dotenv import load_dotenv

# Load the secrets from the .env file
load_dotenv()

# Get the key safely
api_key = os.getenv("OPENAI_API_KEY")

if not api_key:
    print("CRITICAL ERROR: No API Key found.")
else:
    print("Secure environment loaded. Ready to code.")
