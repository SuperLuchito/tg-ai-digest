# config.py
# -*- coding: utf-8 -*-

from pathlib import Path
import os

# Подхват переменных из .env (если установлен python-dotenv)
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# Корень проекта
PROJECT_ROOT: Path = Path(__file__).resolve().parent

# =============== Telegram =================
API_ID: int = int(os.getenv("API_ID", "0"))           # обязательно укажи в .env
API_HASH: str = os.getenv("API_HASH", "")             # обязательно укажи в .env

# =============== LLM / LM Studio ==========
LM_BASE_URL: str = os.getenv("LM_BASE_URL", "http://127.0.0.1:1234/v1")
MODEL: str = os.getenv("MODEL", "qwen3-30b-a3b-thinking-2507-mlx")

TEMPERATURE: float = float(os.getenv("TEMPERATURE", "0.2"))
TOP_P: float = float(os.getenv("TOP_P", "0.9"))
MAX_OUTPUT_TOKENS: int = int(os.getenv("MAX_OUTPUT_TOKENS", "16384"))
REQUEST_TIMEOUT: int = int(os.getenv("REQUEST_TIMEOUT", "180"))

# Ограничения для thinking-сборок (если модель поддерживает)
REASONING_MAX_TOKENS: int = int(os.getenv("REASONING_MAX_TOKENS", "4096"))
REASONING_EFFORT: str = os.getenv("REASONING_EFFORT", "high")  # low|medium|high

# =============== Время и пути =============
TIMEZONE: str = os.getenv("TIMEZONE", "Asia/Yekaterinburg")
BASE_VAULT: str = os.getenv(
    "BASE_VAULT",
    "/Users/luchito/Obsidian/SuperLuchito/AI Telegram Digest",
)

# =============== Telethon session =========
# Относительный путь считается от корня проекта.
SESSION_FILE: Path = (PROJECT_ROOT / os.getenv("SESSION_FILE", ".sessions/tg-ai-digest")).resolve()
# Если хочешь строковую сессию — добавь в .env:
# SESSION_STRING="1AAABbCc...VeryLongString..."

# =============== Каналы ===================
CHANNELS = [
    {"handle": "@cgevent",                     "folder": "Метаверсище и ИИще"},
    {"handle": "@AIKaleidoscope",              "folder": "Нейронный Калейдоскоп"},
    {"handle": "@seeallochnaya",               "folder": "Сиолошная"},
    {"handle": "@ai_newz",                     "folder": "эйай ньюз"},
    {"handle": "@data_secrets",                "folder": "Data Secrets"},
    {"handle": "@denissexy",                   "folder": "Denis Sexy IT 🤖"},
    {"handle": "@ai_machinelearning_big_data", "folder": "Machinelearning"},
    {"handle": "@nobilix",                     "folder": "Refat Talks Tech & AI"},
    {"handle": "@ThePerceptronChannel",        "folder": "ThePerceptronChannel"},
]

# Сколько сообщений максимум итерировать на канал (фактически фильтруем по датам)
PER_CHANNEL_LIMIT: int = int(os.getenv("PER_CHANNEL_LIMIT", "400"))
