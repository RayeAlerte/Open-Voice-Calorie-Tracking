# Open Source Calorie Tracker (Local AI)

Voice-powered calorie and macro tracker using:
- Whisper (speech-to-text)
- Ollama (ingredient + weight extraction)
- USDA FoodData Central API (nutrition lookup)
- CustomTkinter desktop UI

## Features

- Record meal descriptions from your microphone.
- Auto-extract ingredients and estimated weights.
- Calculate calories, protein, carbs, and fat totals.
- Save meal history to `food_log.json`.
- Configure daily calorie target and macro split goals.
- Color-coded calorie progress based on daily intake.

## Dependencies

- Python 3.10+ (recommended 3.11)
- [Ollama](https://ollama.com/) running locally
- A downloaded Ollama model (default: `llama3`)

Python packages:
- `customtkinter`
- `requests`
- `faster-whisper`
- `sounddevice`
- `numpy`
- `scipy`

## Installation

1. Clone or open this project folder:
   - `Open Voice Calorie Tracking`
2. Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

3. Install Python dependencies:

```bash
pip install --upgrade pip
pip install customtkinter requests faster-whisper sounddevice numpy scipy
```

4. Install and start Ollama:
   - Install from [https://ollama.com/download](https://ollama.com/download)
   - Pull model:

```bash
ollama pull llama3
```

5. Configure `options.json` with your USDA API key:

```json
{
  "usda_api_key": "YOUR_KEY_HERE",
  "daily_calorie_goal": 1400.0,
  "macro_split": {
    "carbs": 40.0,
    "fat": 30.0,
    "protein": 30.0
  }
}
```

## How To Get a USDA API Key

1. Go to [USDA FoodData Central API Guide](https://fdc.nal.usda.gov/api-guide.html).
2. Click the link to request an API key (USDA points to the registration form).
3. Complete registration and verify your email.
4. Copy the issued key.
5. Paste it into `options.json` under `usda_api_key`.

## Run

From the project folder:

```bash
python3 TrackCalories.py
```

The app validates `options.json` and your USDA key before loading the UI.

## Notes

- Ensure microphone permissions are granted for Python/Terminal.
- Ensure Ollama service is running locally on `http://localhost:11434`.
- Meals are saved in `food_log.json`.

