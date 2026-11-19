
# # import os
# # from pathlib import Path

# # # Read .env
# # env = {}
# # for line in open('.env'):
# #     line = line.strip()
# #     if line and not line.startswith('#') and '=' in line:
# #         k, _, v = line.partition('=')
# #         env[k.strip()] = v.strip().strip('"').strip("'")

# # key = env.get('OLLAMA_API_KEY', 'NOT FOUND')
# # print('Key prefix:', key[:15], '...')
# # print('Key length:', len(key))



# import requests

# key = None

# with open(".env", "r", encoding="utf-8") as f:
#     for line in f:
#         line = line.strip()

#         if line.startswith("OLLAMA_API_KEY="):
#             key = line.split("=", 1)[1].strip().strip("\"'")
#             break

# if not key:
#     raise ValueError("OLLAMA_API_KEY not found in .env")

# print("Testing with key:", key[:12], "...")

# r = requests.get(
#     "https://api.ollama.com/v1/models",
#     headers={
#         "Authorization": f"Bearer {key}"
#     },
#     timeout=30
# )

# print("Status:", r.status_code)
# print("Response:", r.text[:300])

import os
import requests
from dotenv import load_dotenv

load_dotenv()

key = os.getenv("OLLAMA_API_KEY")

payload = {
    "model": "gpt-oss:120b",
    "messages": [
        {"role": "user", "content": "Say hello"}
    ]
}

r = requests.post(
    "https://api.ollama.com/v1/chat/completions",
    headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    },
    json=payload,
    timeout=60,
)

print(r.status_code)
print(r.text[:1000])