import google.generativeai as genai

genai.configure(api_key="GOOGLE_API_KEY")
# Try with an actual available model id (replace with one from list_models output)
model = genai.GenerativeModel("models/gemini-2.5-flash")  # or "gemini-2.5-flash"
resp = model.generate_content("Summarize India's EV market in 3 bullets")
print(resp.text)
