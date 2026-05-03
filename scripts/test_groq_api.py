import asyncio
import os
import json
from dotenv import load_dotenv
from openai import AsyncOpenAI

# Load environment variables (to get GROQ_API_KEY if present in .env or .env.example)
load_dotenv()
load_dotenv(".env.example")  # Fallback to see the key you just pasted

async def main():
    # 1. Setup the AsyncOpenAI client specifically for Groq
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key or "your_groq" in api_key:
        print("Error: GROQ_API_KEY is missing or invalid.")
        return

    print("Found GROQ_API_KEY")
    
    client = AsyncOpenAI(
        api_key=api_key,
        base_url="https://api.groq.com/openai/v1"
    )
    
    # 2. Define a simple tool
    tools = [
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Get the current weather in a given location",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "location": {
                            "type": "string",
                            "description": "The city and state, e.g. San Francisco, CA",
                        },
                        "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]},
                    },
                    "required": ["location"],
                },
            },
        }
    ]

    # 3. Call the model
    print("Sending request to Groq (llama-3.3-70b-versatile) with tool calling...")
    try:
        response = await client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": "You are a helpful assistant. Use the supplied tools if needed."},
                {"role": "user", "content": "What's the weather like in Paris today?"}
            ],
            tools=tools,
            tool_choice="auto",
            temperature=0.1,
            max_tokens=500
        )
        
        # 4. Check the response
        message = response.choices[0].message
        print("\nResponse Received:")
        if message.tool_calls:
            print("Tool Call Requested by Model!")
            for tool_call in message.tool_calls:
                print(f"   Tool Name: {tool_call.function.name}")
                print(f"   Arguments: {tool_call.function.arguments}")
        else:
            print("No tool calls were made. Model replied:")
            print(f"   {message.content}")

    except Exception as e:
        print(f"\nError during API call: {e}")

if __name__ == "__main__":
    asyncio.run(main())
