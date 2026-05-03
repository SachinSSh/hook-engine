import os
import requests
from dotenv import load_dotenv

load_dotenv(".env.example")
api_key = os.getenv("GROQ_API_KEY")

if not api_key:
    print("GROQ_API_KEY not found in .env.example")
else:
    print("Testing API Key starting with:", api_key[:10] + "...")
    
    # Let's test Groq's models endpoint
    url = "https://api.groq.com/openai/v1/models"
    headers = {
        "Authorization": f"Bearer {api_key}"
    }
    
    try:
        response = requests.get(url, headers=headers)
        if response.status_code == 200:
            print("Successfully connected to Groq API!")
            models = response.json().get("data", [])
            print("Available models:")
            for m in models:
                print(f"  - {m['id']}")
        else:
            print(f"Failed to connect. Status Code: {response.status_code}")
            print("Response:", response.text)
    except Exception as e:
        print("Error making request:", str(e))
