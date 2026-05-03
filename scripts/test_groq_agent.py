import asyncio
import os
import json
import requests
from dotenv import load_dotenv
from openai import AsyncOpenAI

# Load environment variables
load_dotenv(".env.example")
api_key = os.getenv("GROQ_API_KEY")

def search_wikipedia(query: str) -> str:
    """A simple tool that searches Wikipedia and returns the top result snippet."""
    print(f"\n[Tool Execution] Searching Wikipedia for: '{query}'")
    url = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "format": "json",
        "utf8": "1"
    }
    headers = {"User-Agent": "GroqTestAgent/1.0"}
    try:
        response = requests.get(url, params=params, headers=headers)
        if response.status_code == 200:
            data = response.json()
            results = data.get("query", {}).get("search", [])
            if not results:
                return f"No Wikipedia results found for '{query}'."
            # Clean HTML tags from the snippet
            import re
            snippet = re.sub(r'<[^>]+>', '', results[0].get("snippet", ""))
            return f"Top result: {results[0].get('title')} - {snippet}"
        else:
            return f"Search failed with status code {response.status_code}."
    except Exception as e:
        return f"Error during search: {e}"

def search_reddit(query: str) -> str:
    """Searches Reddit and returns the top 3 post titles and selftext snippets."""
    print(f"\n[Tool Execution] Searching Reddit for: '{query}'")
    url = "https://www.reddit.com/search.json"
    params = {"q": query, "limit": 3, "sort": "relevance"}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) GroqTestAgent/1.0"}
    try:
        response = requests.get(url, params=params, headers=headers)
        if response.status_code == 200:
            data = response.json()
            posts = data.get("data", {}).get("children", [])
            if not posts:
                return f"No Reddit posts found for '{query}'."
            
            results = []
            for post in posts:
                p_data = post["data"]
                title = p_data.get("title", "")
                text = p_data.get("selftext", "")[:200]
                results.append(f"Title: {title}\nSnippet: {text}...\n---")
            return "\n".join(results)
        else:
            return f"Reddit search failed with status code {response.status_code}."
    except Exception as e:
        return f"Error during Reddit search: {e}"

async def run_agent_loop(user_prompt: str):
    if not api_key:
        print("Error: GROQ_API_KEY is missing.")
        return

    client = AsyncOpenAI(
        api_key=api_key,
        base_url="https://api.groq.com/openai/v1"
    )

    # 1. Define the tool for the model
    tools = [
        {
            "type": "function",
            "function": {
                "name": "search_wikipedia",
                "description": "Search Wikipedia for information on a specific topic, person, or event. Returns a summary of the topic.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query (e.g., 'Artificial intelligence', 'Eiffel Tower')",
                        }
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_reddit",
                "description": "Search Reddit to see what real people are saying or discussing about a specific topic, product, or event.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query (e.g., 'Groq AI chips', 'OpenAI Sora opinions')",
                        }
                    },
                    "required": ["query"],
                },
            },
        }
    ]

    messages = [
        {"role": "system", "content": "You are a research assistant. You MUST use either the search_wikipedia or search_reddit tool to answer the user's questions. Do not answer from memory."},
        {"role": "user", "content": user_prompt}
    ]

    print(f"\n[User] {user_prompt}")

    # 2. First API Call (Model decides whether to use the tool)
    response = await client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=messages,
        tools=tools,
        tool_choice="auto",
        temperature=0.1
    )

    response_message = response.choices[0].message
    messages.append(response_message) # Append the model's response to the conversation history

    # 3. Check if the model wants to call a tool
    if response_message.tool_calls:
        for tool_call in response_message.tool_calls:
            function_name = tool_call.function.name
            function_args = json.loads(tool_call.function.arguments)
            
            if function_name == "search_wikipedia":
                search_result = search_wikipedia(function_args.get("query"))
                print(f"[Tool Result] {search_result[:150]}...")
            elif function_name == "search_reddit":
                search_result = search_reddit(function_args.get("query"))
                print(f"[Tool Result] {search_result[:150]}...")
            else:
                search_result = f"Unknown tool: {function_name}"
                
            # 5. Add the tool's output back to the conversation
                messages.append({
                    "tool_call_id": tool_call.id,
                    "role": "tool",
                    "name": function_name,
                    "content": search_result,
                })
        
        # 6. Second API Call (Model reads the tool output and gives final answer)
        print("\n[Groq] Processing search results to generate final answer...")
        second_response = await client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=messages
        )
        
        final_answer = second_response.choices[0].message.content
        print(f"\n[Assistant] {final_answer}")
    else:
        # The model answered directly without needing a tool
        print(f"\n[Assistant] {response_message.content}")

if __name__ == "__main__":
    # Test the agent with a question that requires searching Reddit
    asyncio.run(run_agent_loop("Search Reddit and tell me what people are saying about Groq AI's inference speed."))
