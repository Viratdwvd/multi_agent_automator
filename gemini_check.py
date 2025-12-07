import os
import google.generativeai as genai

genai.configure(api_key=os.getenv("GOOGLE_API_KEY"))

print("Listing available models for this API key:\n")

for m in genai.list_models():
    # Many models have generateContent capability, we only care about those
    supports = getattr(m, "supported_generation_methods", [])
    print(m.name, " | supports:", supports)
