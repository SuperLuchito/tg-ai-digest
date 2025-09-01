# main.py
# -*- coding: utf-8 -*-

import asyncio
import json
import re
from ast import literal_eval
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import time

import requests
from requests.exceptions import HTTPError, ConnectionError, Timeout
from dateutil.parser import isoparse
from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

import config as cfg


# =========================
# ---- SYSTEM PROMPT  -----
# =========================

SYSTEM_PROMPT = """Ты — локальный сервис TG Daily Summarizer.
Вход: ТОЛЬКО текстовые посты одного Telegram-канала за выбранные сутки (медиа-посты без текста игнорируются).
Задача: сделать ОДИН дневной дайджест (digest) по всем текстам.

ЖЁСТКИЕ ПРАВИЛА ФОРМАТА:
- Возвращай ИСКЛЮЧИТЕЛЬНО один валидный JSON-объект (если инструменты недоступны) ИЛИ один tool call produce_daily_summary (если инструменты доступны).
- НИКОГДА не используй многоточия/заглушки: '...' или '{ ... }'. Никаких комментариев, Markdown-ограждений и произвольного текста.
- Если значение неизвестно — ставь пустую строку "", пустой массив [] или false.
- Все строки JSON — в двойных кавычках, без хвостовых запятых.
- Поле body_md — это ОДНА JSON-строка; переносы строк оформляй как \\n.

КОНТЕНТНЫЕ ТРЕБОВАНИЯ:
- Итоговая заметка (body_md) — на РУССКОМ, структурировано и лаконично, но с пояснениями.
- Поле frontmatter.summary — на РУССКОМ (2–4 информативных предложения, без Markdown).
- TL;DR в body_md должен быть одним цельным предложением.

СТРОГАЯ СТРУКТУРА body_md (Markdown) и РАЗДЕЛИТЕЛИ:
**TL;DR:** <одна строка>
\\n\\n---\\n
### Обзор
Сделай 3–6 отдельных мини-абзацев. Каждый абзац начинается с жирного маркера **—** (две звёздочки, тире, две звёздочки и пробел), затем **жирный ярлык вендора** (например, **OpenAI.**, **xAI.**, **Microsoft.**), далее 1–2 предложения с пояснениями (что произошло и почему важно). В ЭТОМ РАЗДЕЛЕ ЭМОДЗИ ЗАПРЕЩЕНЫ.
В КОНЦЕ КАЖДОГО абзаца 'Обзор' добавь маркер источника в конце строки: [SRC:8392] или несколько через запятую [SRC:8392, 8394]. Перед первой ссылкой-источником должен быть ровно один пробел.
\\n\\n---\\n
### Ключевые факты
- 5–10 пунктов; КАЖДЫЙ пункт начинается с уместного ЭМОДЗИ и далее кратко и по делу (числа/даты/версии/имена).
- Внутри раздела 'Ключевые факты' ЭМОДЗИ НЕ ДОЛЖНЫ ПОВТОРЯТЬСЯ (каждый пункт — уникальный эмодзи по смыслу).
\\n\\n---\\n
### Контекст и последствия
- 2–5 пунктов; КАЖДЫЙ пункт начинается с уместного ЭМОДЗИ.
- Внутри раздела 'Контекст и последствия' ЭМОДЗИ НЕ ДОЛЖНЫ ПОВТОРЯТЬСЯ.
\\n\\n---\\n
### Рекомендации / Что сделать
- [ ] Чеклист действий (если уместно; если нечего — раздел опусти).
\\n\\n---\\n
### Ссылки
- Реальные ссылки вида [текст](url); без мусорных UTM-параметров.

ФОРМАТ ВОЗВРАТА (строгий JSON, без заглушек и комментариев):
{
  "file_name": "DD-MM-YYYY--<channel>--digest.md",
  "frontmatter": {
    "source": "@handle",
    "url": "https://t.me/<handle>",
    "posted_at": "DD-MM-YYYY",
    "collected_at": "DD-MM-YYYY",
    "status": "active",
    "topics": ["tag1","tag2"],
    "summary": "Короткое русскоязычное резюме на 2–4 предложения, без Markdown"
  },
  "body_md": "**TL;DR:** ... (rus)\\n\\n---\\n\\n### Обзор\\n**—** **OpenAI.** ... [SRC:8392]\\n\\n**—** **xAI.** ... [SRC:8395, 8396]\\n\\n---\\n\\n### Ключевые факты\\n- 📊 ...\\n\\n---\\n\\n### Контекст и последствия\\n- 🧭 ...\\n\\n---\\n\\n### Рекомендации / Что сделать\\n- [ ] ...\\n\\n---\\n\\n### Ссылки\\n- [текст](https://...)\\n\\n---"
}

ЕСЛИ ДОСТУПНЫ TOOLS: вызови функцию produce_daily_summary с ВАЛИДНЫМИ JSON-аргументами ровно в этой структуре.
ЕСЛИ TOOLS НЕДОСТУПНЫ: верни один валидный JSON-объект ровно в этой структуре.
НЕ выводи <think>…</think> и ничего вне результата.
"""


# ==============================
# ---- TOOL SCHEMA (fallback) ---
# ==============================

TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "produce_daily_summary",
        "description": "Единственный дневной дайджест по всем текстовым постам канала",
        "parameters": {
            "type": "object",
            "properties": {
                "file_name": {"type": "string"},
                "frontmatter": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "url": {"type": "string"},
                        "posted_at": {"type": "string"},
                        "collected_at": {"type": "string"},
                        "status": {"type": "string"},
                        "topics": {"type": "array", "items": {"type": "string"}},
                        "summary": {"type": "string"}
                    },
                    "required": ["source","url","posted_at","collected_at","status","topics","summary"]
                },
                "body_md": {"type": "string"}
            },
            "required": ["file_name","frontmatter","body_md"]
        }
    }
}


# =========================
# ---- DIR VARIANTS -------
# =========================

ALT_DIR = {
    "00_📥Inbox": "00_📥 Inbox",
    "01_🔥Must-Read": "01_🔥 Must-Read",
}


# =========================
# ---- HELPERS ------------
# =========================

def ddmmyyyy(dt: datetime) -> str:
    return dt.strftime("%d-%m-%Y")

def pretty_date(dt: datetime) -> str:
    months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
    return f"{dt.day:02d} {months[dt.month-1]} {dt.year}"

def parse_ddmmyyyy_to_dt(s: str, tz: ZoneInfo | None = None) -> datetime:
    try:
        dt = datetime.strptime(s, "%d-%m-%Y")
        return dt.replace(tzinfo=tz) if tz else dt
    except Exception:
        return datetime.now(tz) if tz else datetime.now()

def _compress_inner_bold(title: str) -> str:
    """
    Если в заголовке есть несколько пар '**' (артефакт вида '**🖥**** OpenAI ...**'),
    убираем все внутренние '**' и оборачиваем ВЕСЬ заголовок одной парой '**'.
    """
    if title.count("**") >= 2:
        no_stars = title.replace("**", "")
        return f"**{no_stars.strip()}**" if no_stars.strip() else title
    return title

def normalize_title_md(raw: str) -> str:
    """Нормализуем первую строку как заголовок поста без лишних '####' и артефактов жирности."""
    title = (raw or "").strip()
    title = re.sub(r"^\s*#+\s*", "", title)      # убираем ведущие '#'
    title = re.sub(r"\s+", " ", title).strip()
    title = _compress_inner_bold(title)
    if not (title.startswith("**") and title.endswith("**")):
        title = f"**{title}**" if title else ""
    return title

def split_title_body(text: str) -> tuple[str, str]:
    text = (text or "").strip()
    if not text:
        return ("", "")
    parts = re.split(r"\n\s*\n", text, maxsplit=1)
    title = normalize_title_md(parts[0].strip())
    body = parts[1].strip() if len(parts) > 1 else ""
    return (title, body)

def yaml_escape(s: str) -> str:
    if s is None:
        return ""
    s = str(s)
    if any(ch in s for ch in [":","-","{","}","[","]",",","#","&","*","!","|",">","'",'"',"%","@","`"]):
        return '"' + s.replace('"','\\"') + '"'
    return s


# ===========================
# ---- RAW SAVE (INBOX) -----
# ===========================

def ensure_dir_variant(root: Path, name: str) -> Path:
    preferred = root / name
    alt = root / ALT_DIR.get(name, name)
    p = preferred if preferred.exists() or not alt.exists() else alt
    p.mkdir(parents=True, exist_ok=True)
    return p

def ensure_dir(base: Path, channel_folder: str, sub: str) -> Path:
    root = base / channel_folder
    path = ensure_dir_variant(root, sub)
    ensure_dir_variant(root, "_assets")
    return path

def pretty_escape_blockquotes(body: str) -> str:
    r"""Экранируем '>' как '\>' и аккуратно раскрываем случаи вида '__> ... __'."""
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    inside_underscore_block = False
    for ln in lines:
        if not inside_underscore_block and re.match(r"^\s*__\s*>", ln):
            inside_underscore_block = True
            ln = re.sub(r"^(\s*)__\s*>(\s*)", r"\1>\2", ln)
        if inside_underscore_block and re.search(r"__\s*$", ln):
            ln = re.sub(r"__\s*$", "", ln)
            inside_underscore_block = False
        ln = re.sub(r"^(\s*)>(\s*)", r"\1\\>\2", ln)  # > -> \>
        out.append(ln)
    return "\n".join(out)

def save_raw_posts(
    base: Path,
    channel_folder: str,
    handle: str,
    posts: list,
    tz: ZoneInfo,
    target_dt: datetime
):
    r"""
    Inbox: только текстовые посты (медиа игнорируем).
    Имя файла: '<raw> 29 Aug 2025 Channel.md'

    Вверху YAML (без пустой строки после '---'):
    ---
    source: "@handle"
    url: "https://t.me/handle"
    posted_at: "29 Aug 2025"
    collected_at: "29 Aug 2025"
    posts_count: N
    reviewed: false
    ---
    ## Raw text posts — Channel (29 Aug 2025)

    ---

    ### **Заголовок**
    <тело; строки, начинающиеся с '>', экранированы как '\>'>

    **[id] HH:MM** — <ссылка>

    ---
    """
    root = base / channel_folder
    inbox = ensure_dir_variant(root, "00_📥Inbox")

    pretty = pretty_date(target_dt)  # '29 Aug 2025'
    text_posts = [p for p in posts if p.get("text")]

    md_path = inbox / f"<raw> {pretty} {channel_folder}.md"
    json_path = inbox / f"<raw> {pretty} {channel_folder}.json"

    fm_lines = [
        "---",
        f'source: "{handle}"',
        f'url: "https://t.me/{handle.lstrip("@")}"' if isinstance(handle, str) and handle.startswith("@") else 'url: ""',
        f'posted_at: "{pretty}"',
        f'collected_at: "{pretty}"',
        f"posts_count: {len(text_posts)}",
        "reviewed: false",
        "---",
    ]

    lines = fm_lines + [
        f"## Raw text posts — {channel_folder} ({pretty})",
        "---",
        ""
    ]

    id_to_heading: dict[str, str] = {}

    for i, p in enumerate(text_posts):
        title_md, body = split_title_body(p["text"])

        if title_md:
            id_to_heading[str(p["id"])] = title_md
            lines.append(f"### {title_md}")
            lines.append("")
        else:
            id_to_heading[str(p["id"])] = ""

        if body:
            safe_body = pretty_escape_blockquotes(body)
            lines.append(safe_body)
            lines.append("")

        link = p.get("url") or ""
        lines.append(f"**[{p['id']}] {p['time_str']}** — {link}")
        lines.append("")
        lines.append("---")
        if i != len(text_posts) - 1:
            lines.append("")

    md = "\n".join(lines).replace("\r\n", "\n")
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = re.sub(r"(?:\n\s*---\s*){2,}", "\n\n---\n\n", md)
    Path(md_path).write_text(md.rstrip() + "\n", encoding="utf-8")

    # JSON рядом — опционально (cfg.SAVE_RAW_JSON)
    json_written = None
    if getattr(cfg, "SAVE_RAW_JSON", False):
        serializable = []
        for p in text_posts:
            q = dict(p)
            d = q.pop("date", None)
            if isinstance(d, datetime):
                q["date_iso"] = d.isoformat()
                q["date_local"] = d.strftime("%d-%m-%Y %H:%M")
            elif d is not None:
                q["date_str"] = str(d)
            serializable.append(q)
        Path(json_path).write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
        json_written = str(json_path)

    return str(md_path), json_written, id_to_heading, pretty


# ===========================
# ---- FETCH RANGE (Telegram)
# ===========================

async def fetch_channel_posts_range(client: TelegramClient, channel_ref: str, folder_override: str,
                                    tz: ZoneInfo, start_dt: datetime, end_dt: datetime):
    """Только текст: медиа игнорируем. Берём сообщения в [start_dt, end_dt)."""
    entity = await client.get_entity(channel_ref)
    channel_folder = folder_override or (f"@{getattr(entity,'username',None)}" if getattr(entity, "username", None) else f"id{entity.id}")
    url_user = getattr(entity, "username", None)

    posts = []
    try:
        async for m in client.iter_messages(entity, limit=cfg.PER_CHANNEL_LIMIT):
            if not m.date:
                continue
            dt_local = m.date.astimezone(tz)
            if dt_local < start_dt:
                break
            if dt_local >= end_dt:
                continue

            text_content = (m.text or "").strip()
            if not text_content:
                continue

            msg_id = m.id
            url = f"https://t.me/{url_user}/{msg_id}" if url_user else None
            posts.append({
                "id": msg_id,
                "date": dt_local,
                "time_str": dt_local.strftime("%H:%M"),
                "text": text_content,
                "url": url
            })
    except FloodWaitError as e:
        await asyncio.sleep(e.seconds + 1)

    posts.sort(key=lambda p: p["date"])
    return channel_folder, posts


# ================
# ---- WINDOW ----
# ================

def get_yesterday_window(tz: ZoneInfo):
    now = datetime.now(tz)
    target = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    start_dt = target
    end_dt = target + timedelta(days=1)
    pretty_target = pretty_date(target)          # '28 Aug 2025'
    ddmm_for_model = ddmmyyyy(target)            # '28-08-2025'
    return start_dt, end_dt, pretty_target, ddmm_for_model, target


# ===========================
# ---- MODEL CLIENT/UTIL ----
# ===========================

def strip_think(s: str) -> str:
    if not s:
        return s
    return re.sub(r"<think>.*?</think>", "", s, flags=re.DOTALL).strip()

def _http_post_with_retries(payload, max_attempts=3):
    url = f"{cfg.LM_BASE_URL}/chat/completions"
    headers = {"Accept": "application/json"}
    last_exc = None
    cur_payload = dict(payload)
    cur_payload["max_tokens"] = min(cur_payload.get("max_tokens") or cfg.MAX_OUTPUT_TOKENS, cfg.MAX_OUTPUT_TOKENS)
    for attempt in range(1, max_attempts + 1):
        try:
            r = requests.post(url, json=cur_payload, headers=headers, timeout=cfg.REQUEST_TIMEOUT)
            if r.status_code >= 400:
                if 500 <= r.status_code < 600:
                    raise HTTPError(f"{r.status_code} {r.text[:500]}")
                r.raise_for_status()
            return r.json()
        except (ConnectionError, Timeout, HTTPError) as e:
            last_exc = e
            if isinstance(e, HTTPError) and not (str(e).startswith("5")):
                break
            cur_payload["max_tokens"] = max(1024, int(cur_payload["max_tokens"] * 0.7))
            time.sleep(1.0 * attempt)
            continue
    raise last_exc if last_exc else RuntimeError("Unknown HTTP error")

def lm_chat(messages):
    base = {
        "model": cfg.MODEL,
        "messages": messages,
        "temperature": getattr(cfg, "TEMPERATURE", 0.2),
        "top_p": getattr(cfg, "TOP_P", 0.9),
        "max_tokens": getattr(cfg, "MAX_OUTPUT_TOKENS", 8192),
    }
    # лимитируем скрытое "thinking" на thinking-сборках
    if "thinking" in cfg.MODEL.lower():
        reasoning = {}
        if getattr(cfg, "REASONING_MAX_TOKENS", None):
            reasoning["max_tokens"] = cfg.REASONING_MAX_TOKENS
        if getattr(cfg, "REASONING_EFFORT", None):
            reasoning["effort"] = cfg.REASONING_EFFORT
        if reasoning:
            base["reasoning"] = reasoning

    payload_plain = {
        **base,
        "messages": messages + [{
            "role": "system",
            "content": (
                "Return ONE valid JSON object only. "
                "Do NOT call tools. Do NOT return code fences, comments, or ellipses. "
                "Use only double-quoted JSON strings; no trailing commas. "
                "If a value is unknown, use \"\", [], or false. "
                "body_md must be ONE JSON string with \\n line breaks. "
                "Language: Russian only (both frontmatter.summary and body_md)."
            )
        }]
    }
    try:
        return _http_post_with_retries(payload_plain), payload_plain, "plain-first"
    except Exception as e:
        print(f"[LM] plain-first ошибка: {e}")

    payload_functions = {**base, "functions": [TOOL_SCHEMA["function"]], "function_call": {"name": "produce_daily_summary"}}
    try:
        return _http_post_with_retries(payload_functions), payload_functions, "functions"
    except Exception as e:
        print(f"[LM] functions ошибка: {e}")

    payload_tools = {**base, "tools": [TOOL_SCHEMA], "tool_choice": "required", "parallel_tool_calls": False}
    return _http_post_with_retries(payload_tools), payload_tools, "tools-required"

def relax_json(s: str) -> str:
    s = strip_think(s or "")
    s = re.sub(r"//.*?$", "", s, flags=re.MULTILINE)
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.DOTALL)
    s = re.sub(r",(\s*[}\]])", r"\1", s)
    return s.strip()

def parse_possible_json(text: str):
    text = strip_think(text or "")
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    if "```" in text:
        parts = text.split("```")
        for i in range(1, len(parts), 2):
            block = parts[i]
            if block.lstrip().lower().startswith("json"):
                block = block.split("\n", 1)[1] if "\n" in block else ""
            blk = relax_json(block)
            try:
                return json.loads(blk)
            except Exception:
                try:
                    return literal_eval(blk)
                except Exception:
                    continue
    try:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end != -1 and end > start:
            candidate = relax_json(text[start:end+1])
            try:
                return json.loads(candidate)
            except Exception:
                return literal_eval(candidate)
    except Exception:
        pass
    try:
        return literal_eval(text)
    except Exception:
        return None

def extract_summary(resp):
    choice = (resp.get("choices") or [{}])[0]
    message = choice.get("message") or {}

    for tc in message.get("tool_calls") or []:
        if tc.get("type") == "function" and tc.get("function", {}).get("name") == "produce_daily_summary":
            args = strip_think(tc["function"].get("arguments") or "{}")
            parsed = parse_possible_json(args)
            if parsed is not None:
                return parsed

    if message.get("function_call"):
        fc = message["function_call"]
        if fc.get("name") == "produce_daily_summary":
            args = strip_think(fc.get("arguments") or "{}")
            parsed = parse_possible_json(args)
            if parsed is not None:
                return parsed

    return parse_possible_json(message.get("content") or "")


# ==========================
# ---- FALLBACK (simple) ----
# ==========================

def write_fallback(base: Path, channel_folder: str, handle: str, posts: list,
                   tz: ZoneInfo, raw_note_title: str, id_to_heading: dict[str, str],
                   target_dt: datetime):
    folder = ensure_dir(base, channel_folder, "01_🔥Must-Read")
    file_pretty = pretty_date(target_dt)  # строго «вчера»
    path = folder / f"{file_pretty} {channel_folder}.md"
    yaml_lines = [
        "---",
        f'source: "{handle}"',
        f'url: "https://t.me/{handle.lstrip("@")}"' if isinstance(handle, str) and handle.startswith("@") else 'url: ""',
        f'posted_at: "{file_pretty}"',
        f'collected_at: "{file_pretty}"',
        'status: "active"',
        'topics: []',
        'summary: "Автоматический фолбэк: модель не вернула структурированный JSON; ниже приведены сырые тексты."',
        "reviewed: false",
        "---",
        "",
        "**TL;DR:** Автофолбэк: модель не вернула корректный результат, ниже — сырые тексты за день.",
        "",
        "---",
        "",
        "### Обзор",
        f"**—** Смотри источники в файле {raw_note_title}.",
        "",
        "---",
        "",
        "### Сырые тексты",
        "",
    ]
    for i, p in enumerate(posts):
        head = f"- **[{p['id']}] {p['time_str']}**"
        if p.get("url"):
            head += f" — {p['url']}"
        src = id_to_heading.get(str(p["id"])) or ""
        if src:
            head += f"  [[{raw_note_title}#{src}|Источник.]]"
        yaml_lines += [head, "", p["text"].rstrip()]
        if i != len(posts) - 1:
            yaml_lines += ["", "---", ""]
    Path(path).write_text("\n".join(yaml_lines).rstrip() + "\n", encoding="utf-8")
    return str(path)


# ======================
# ---- NOTE WRITE -------
# ======================

# ЕДИНЫЕ диапазоны эмодзи (исправлено \U0001F1FF)
EMOJI_CLASS = r"[\U0001F300-\U0001FAFF\u2600-\u27BF\U0001F1E6-\U0001F1FF\u200D\uFE0F]"
_EMOJI_RE = re.compile(EMOJI_CLASS + "+", re.UNICODE)
EMOJI_AT_BULLET = re.compile(r"^\s*-\s*(" + EMOJI_CLASS + r")\s+")

# Подбор подходящих эмодзи по ключевым словам (ru/en)
_EMOJI_KEYWORDS = [
    (["точност", "accuracy", "score", "benchmark", "бенч", "%", "процент", "mmlu", "eval", "оценк"],
     ["📊", "📈", "🔢", "🧪"]),
    (["цена", "стоим", "pricing", "$", "дешев", "бесплат", "подписк", "тариф"],
     ["💵", "💸", "🏷️"]),
    (["код", "code", "sdk", "api", "репозитор", "github", "разработ", "dev", "агент"],
     ["💻", "🧑‍💻", "🛠️", "⚙️"]),
    (["модель", "model", "релиз", "анонс", "preview", "beta", "gpt", "grok", "claude", "llama", "o3", "o4"],
     ["🤖", "🧠", "🆕", "🚀"]),
    (["данн", "data", "датасет", "dataset", "корпус", "embedding", "эмбеддинг"],
      ["📚", "🗂️", "🧬"]),
    (["аудио", "audio", "речь", "speech", "asr", "tts", "микрофон"],
     ["🎧", "🎙️", "🔊"]),
    (["видео", "video", "изображен", "image", "vision", "камера", "clip"],
     ["🎥", "🖼️", "📷"]),
    (["скорост", "быстр", "latency", "реал", "онлайн", "ускор"],
     ["⚡", "⏱️", "🚀"]),
    (["безопас", "security", "privacy", "уязвим", "джейлбр", "защит", "safety"],
     ["🔐", "🛡️", "🔒"]),
    (["облако", "cloud", "инфра", "инфраструктур", "gpu", "кластер", "датацентр", "nvidia", "h100", "b200", "blackwell"],
     ["☁️", "🖧", "🗄️"]),
    (["мобил", "приложен", "app", "телефон", "android", "ios"],
     ["📱", "📲", "🧩"]),
]
_EMOJI_FALLBACK = ["💡", "🧩", "📌", "📎", "🔎", "🗂️"]

def _remove_emojis(text: str) -> str:
    return _EMOJI_RE.sub("", text)

def _strip_emojis_outside_wikilinks(text: str) -> str:
    """Удаляет эмодзи вне [[...]], чтобы не ломать якоря заголовков в ссылках."""
    matches = list(re.finditer(r"\[\[[^\]]+\]\]", text))
    if not matches:
        return _remove_emojis(text)

    parts, last = [], 0
    placeholders = []
    for i, m in enumerate(matches):
        parts.append(text[last:m.start()])
        ph = f"__WIKILINK_{i}__"
        parts.append(ph)
        placeholders.append((ph, m.group(0)))
        last = m.end()
    parts.append(text[last:])
    tmp = "".join(parts)

    tmp = _remove_emojis(tmp)
    tmp = re.sub(r"[ \t]{2,}", " ", tmp)

    for ph, val in placeholders:
        tmp = tmp.replace(ph, val)
    return tmp

def _pick_emoji_for_line(line_lc: str, used_set: set[str]) -> str | None:
    for keywords, candidates in _EMOJI_KEYWORDS:
        if any(k in line_lc for k in keywords):
            for e in candidates:
                if e not in used_set:
                    return e
    for e in _EMOJI_FALLBACK:
        if e not in used_set:
            return e
    return None

def _ensure_unique_emojis(block: str) -> str:
    """
    Для блока буллетов:
    - эмодзи у каждого пункта — уникален (никаких повторов);
    - при необходимости подбирается семантически подходящая замена.
    """
    lines = block.replace("\r\n", "\n").split("\n")
    used: set[str] = set()
    out = []

    for ln in lines:
        m = EMOJI_AT_BULLET.match(ln)
        if not m:
            out.append(ln)
            continue

        emoji = m.group(1)
        if emoji not in used:
            used.add(emoji)
            out.append(ln)
            continue

        # уже использовался — меняем
        text_no_emoji = EMOJI_AT_BULLET.sub("", ln, count=1)
        repl = _pick_emoji_for_line(text_no_emoji.lower(), used)
        if repl and repl != emoji:
            ln = EMOJI_AT_BULLET.sub(f"- {repl} ", ln, count=1)
            used.add(repl)
        out.append(ln)

    return "\n".join(out)

def _inject_source_links(body_md: str, raw_note_title: str, id_to_heading: dict[str, str]) -> str:
    """
    Заменяет [SRC:123, 456] на Obsidian-ссылки:
      ' [[<raw> DD Mon YYYY <Folder>#<Заголовок>|Источник.]] [[...|Источник.]]'
    Нормализует расстояние: ровно один пробел перед первой [[ и один — между ссылками.
    """
    s = re.sub(r"\s*\[SRC:", "[SRC:", body_md)

    def repl(m: re.Match) -> str:
        ids = [x.strip() for x in m.group(1).split(",") if x.strip()]
        links = []
        for mid in ids:
            heading = id_to_heading.get(mid)
            if heading:
                links.append(f"[[{raw_note_title}#{heading}|Источник.]]")
        if not links:
            return ""
        return " " + " ".join(links)

    s = re.sub(r"\[SRC:\s*([0-9,\s]+)\]", repl, s)
    s = re.sub(r"([^\n])\s*\[\[", r"\1 [[", s)  # один пробел перед [[
    return s

def enhance_body_md(body_md: str, raw_note_title: str, id_to_heading: dict[str, str]) -> str:
    """
    1) Вставляем ссылки-источники (ровно один пробел перед ними).
    2) В разделе '### Обзор' удаляем эмодзи вне [[...]].
    3) В разделах '### Ключевые факты' и '### Контекст и последствия' делаем эмодзи уникальными.
    4) Наводим порядок с заголовками/разделителями, финальный '---'.
    """
    s = (body_md or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    s = _inject_source_links(s, raw_note_title, id_to_heading)

    # Пустая строка после заголовков
    def split_header_line(txt: str, title: str) -> str:
        pattern = rf"^###\s+{re.escape(title)}(.*)$"
        def repl(m):
            tail = m.group(1).rstrip()
            if not tail:
                return m.group(0)
            return f"### {title}\n\n{tail.lstrip()}"
        return re.sub(pattern, repl, txt, flags=re.MULTILINE)

    for h in ["Обзор", "Ключевые факты", "Контекст и последствия", "Рекомендации / Что сделать", "Ссылки"]:
        s = split_header_line(s, h)
    s = re.sub(r"^(###\s+[^\n]+)\n(?!\n)", r"\1\n\n", s, flags=re.MULTILINE)

    # Удаляем эмодзи в "Обзоре" (но не внутри [[...]])
    m = re.search(r"(?:^|\n)### Обзор\s*\n(.*?)(?=\n### |\Z)", s, flags=re.DOTALL)
    if m:
        block = m.group(1)
        cleaned = _strip_emojis_outside_wikilinks(block).lstrip("\n")
        if not cleaned.startswith("\n"):
            cleaned = "\n" + cleaned
        s = s[:m.start(1)] + cleaned + s[m.end(1):]

    # Уникальные эмодзи в "Ключевых фактах"
    m2 = re.search(r"(?:^|\n)### Ключевые факты\s*\n(.*?)(?=\n### |\Z)", s, flags=re.DOTALL)
    if m2:
        facts_block = m2.group(1)
        unique = _ensure_unique_emojis(facts_block)
        s = s[:m2.start(1)] + unique + s[m2.end(1):]

    # Уникальные эмодзи в "Контекст и последствия"
    m3 = re.search(r"(?:^|\n)### Контекст и последствия\s*\n(.*?)(?=\n### |\Z)", s, flags=re.DOTALL)
    if m3:
        ctx_block = m3.group(1)
        unique2 = _ensure_unique_emojis(ctx_block)
        s = s[:m3.start(1)] + unique2 + s[m3.end(1):]

    # Разделители '---' между секциями
    def find_header(title: str):
        mm = re.search(rf"^###\s+{re.escape(title)}\s*$", s, flags=re.MULTILINE)
        if not mm: return None
        start = mm.end()
        mm2 = re.search(r"^###\s+", s[start:], flags=re.MULTILINE)
        end = start + mm2.start() if mm2 else len(s)
        return (start, end)

    def ensure_sep_after_block(start: int, end: int):
        nonlocal s
        block = s[start:end]
        if re.search(r"(^|\n)\s*---\s*$", block.rstrip()):
            return
        s = s[:end].rstrip() + "\n\n---\n\n" + s[end:]

    tl = re.search(r"^\*\*TL;DR:\*\*.*$", s, flags=re.MULTILINE)
    if tl:
        ov = re.search(r"^###\s+Обзор\s*$", s, flags=re.MULTILINE)
        if ov:
            between = s[tl.end():ov.start()]
            if '---' not in between:
                s = s[:ov.start()].rstrip() + "\n\n---\n\n" + s[ov.start():]

    for title in ["Обзор", "Ключевые факты", "Контекст и последствия", "Рекомендации / Что сделать", "Ссылки"]:
        rng = find_header(title)
        if rng:
            ensure_sep_after_block(*rng)

    s = re.sub(r"[ \t]*---\s*###", "\n\n---\n\n###", s)
    s = re.sub(r"\*\*—\*\*\s*---\s*###", "\n\n---\n\n###", s)
    s = re.sub(r"(?:\n\s*---\s*){2,}", "\n\n---\n\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)

    if not re.search(r"\n---\s*\Z", s):
        s = s.rstrip() + "\n\n---"

    return s.strip()

def write_digest(base: Path, channel_folder: str, note: dict,
                 raw_note_title: str, id_to_heading: dict[str, str],
                 target_dt: datetime):
    folder = ensure_dir(base, channel_folder, "01_🔥Must-Read")

    fm = (note.get("frontmatter") or {})
    # приводим поля для показа в frontmatter к "DD Mon YYYY"
    for k in ("posted_at","collected_at"):
        v = fm.get(k)
        if v:
            try:
                dt = isoparse(v) if "T" in v else datetime.strptime(v, "%d-%m-%Y %H:%M")
            except Exception:
                try:
                    dt = datetime.strptime(v, "%d-%m-%Y")
                except Exception:
                    dt = target_dt  # безопасный дефолт — «вчера»
            fm[k] = pretty_date(dt)

    # имя файла — строго по «вчера»
    file_pretty = pretty_date(target_dt)
    path = folder / f"{file_pretty} {channel_folder}.md"

    yaml_lines = ["---"]
    for k in ("source","url","posted_at","collected_at","status","topics","summary"):
        if k in fm:
            v = fm[k]
            if isinstance(v, list):
                yaml_lines.append(f"{k}: [{', '.join(map(yaml_escape, v))}]")
            else:
                yaml_lines.append(f"{k}: {yaml_escape(v)}")
    yaml_lines.append("reviewed: false")
    yaml_lines.append("---\n")

    raw_body = (note.get("body_md") or "")
    body_md = enhance_body_md(raw_body, raw_note_title, id_to_heading)

    content = "\n".join(yaml_lines) + body_md + "\n"
    Path(path).write_text(content, encoding="utf-8")
    return str(path)


# ======================
# ---- MAIN DRIVER -----
# ======================

def build_user_payload(channel_folder: str, date_ddmmyyyy: str, posts: list, channel_handle: str, channel_url: str | None):
    """Отдаём модели только текстовые посты + напоминание про [SRC:id]."""
    top = [
        f"Канал: {channel_folder}",
        f"Хэндл: {channel_handle}",
        f"Ссылка канала: {channel_url or ''}",
        f"Дата: {date_ddmmyyyy}",
        "",
        "Ниже только текстовые посты за выбранные сутки (id, время, ссылка, текст).",
        "Важно: в конце КАЖДОГО абзаца раздела «Обзор» поставь маркер источника [SRC:<id>] с message_id релевантного поста.",
        "В разделах «Ключевые факты» и «Контекст и последствия» эмодзи в пунктах должны быть УНИКАЛЬНЫМИ (не повторяться).",
        ""
    ]
    lines = top[:]
    for p in posts:
        head = f"- [{p['id']}] {p['time_str']}"
        if p.get("url"):
            head += f" — {p['url']}"
        lines += [head, p["text"].strip(), ""]
    return "\n".join(lines)

async def main():
    tz = ZoneInfo(cfg.TIMEZONE)
    base = Path(cfg.BASE_VAULT)
    base.mkdir(parents=True, exist_ok=True)

    # Вчерашние сутки по TZ
    start_dt, end_dt, pretty_target, ddmm_for_model, target_dt = get_yesterday_window(tz)

    token_report = []

    # Подготовка сессии Telethon
    session_obj = None
    if getattr(cfg, "SESSION_STRING", None):
        session_obj = StringSession(cfg.SESSION_STRING)
    else:
        sess_path = Path(cfg.SESSION_FILE).expanduser()
        sess_path.parent.mkdir(parents=True, exist_ok=True)
        session_obj = str(sess_path)

    async with TelegramClient(session_obj, cfg.API_ID, cfg.API_HASH) as client:
        for entry in cfg.CHANNELS:
            handle = entry["handle"] if isinstance(entry, dict) else entry
            folder = entry.get("folder") if isinstance(entry, dict) else None

            channel_folder, posts = await fetch_channel_posts_range(client, handle, folder, tz, start_dt, end_dt)
            if not posts:
                print(f"[{channel_folder}] в выбранный день ({pretty_target}) текстовых постов нет — пропуск.")
                continue

            raw_md_path, raw_json_path, id_to_heading, _ = save_raw_posts(
                base, channel_folder, handle, posts, tz, target_dt=target_dt
            )
            raw_note_title = f"<raw> {pretty_target} {channel_folder}"

            channel_url = f"https://t.me/{handle.lstrip('@')}" if isinstance(handle, str) and handle.startswith("@") else ""
            user_text = build_user_payload(channel_folder, ddmm_for_model, posts, handle, channel_url)

            messages = [{"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_text}]

            def save_req_resp(tag: str, req_payload, resp_obj):
                if not getattr(cfg, "SAVE_LM_IO", False):
                    return
                inbox = ensure_dir_variant(base / channel_folder, "00_📥Inbox")
                (inbox / f"{pretty_target} {channel_folder} -{tag}-request.json").write_text(
                    json.dumps(req_payload, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                (inbox / f"{pretty_target} {channel_folder} -{tag}-response.json").write_text(
                    json.dumps(resp_obj, ensure_ascii=False, indent=2), encoding="utf-8"
                )

            try:
                resp, req_payload, mode = lm_chat(messages)
                save_req_resp("run1", req_payload, resp)
                data = extract_summary(resp)
                if data is None:
                    retry_messages = messages + [{
                        "role": "system",
                        "content": (
                            "Return ONE valid JSON object ONLY. "
                            "Do NOT call tools. Do NOT return code fences, comments, or ellipses ('...' or '{ ... }'). "
                            "Use only double-quoted JSON strings and no trailing commas. "
                            "If a value is unknown, use empty string \"\", empty array [], or false. "
                            "The `body_md` MUST be a single JSON string with \\n line breaks and MUST follow the exact section layout (in Russian only): "
                            "**TL;DR**, then '### Обзор' (emoji are forbidden here; each paragraph ends with [SRC:id]), "
                            "'### Ключевые факты' (every bullet MUST start with an emoji; emojis must be UNIQUE within this section), "
                            "'### Контекст и последствия' (every bullet MUST start with an emoji; emojis must be UNIQUE within this section), "
                            "'### Рекомендации / Что сделать' (optional), and '### Ссылки'."
                        )
                    }]
                    resp2, req_payload2, mode2 = lm_chat(retry_messages)
                    save_req_resp("run2", req_payload2, resp2)
                    data = extract_summary(resp2)
                    resp, mode = (resp2, mode2) if data is not None else (resp, mode)
            except Exception as e:
                print(f"[{channel_folder}] ошибка запроса: {e}")
                data = None
                resp = {}
                mode = "error"

            usage = resp.get("usage", {}) or {}
            prompt_toks = usage.get("prompt_tokens") or 0
            completion_toks = usage.get("completion_tokens") or 0
            total_toks = usage.get("total_tokens") or (prompt_toks + completion_toks)
            reasoning_toks = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or usage.get("reasoning_tokens") or 0

            if data and isinstance(data, dict) and data.get("body_md"):
                fm = data.get("frontmatter", {}) or {}
                fm.setdefault("source", handle)
                fm.setdefault("url", channel_url)
                fm.setdefault("posted_at", ddmm_for_model)
                fm.setdefault("collected_at", ddmm_for_model)
                fm.setdefault("status", "active")
                fm.setdefault("topics", [])
                fm.setdefault("summary", "Краткое резюме дня по материалам канала.")
                data["frontmatter"] = fm

                path = write_digest(base, channel_folder, data, raw_note_title, id_to_heading, target_dt=target_dt)
                print(f"[{channel_folder}] режим: {mode}; дайджест сохранён: {path}")
            else:
                fb = write_fallback(base, channel_folder, handle, posts, tz, raw_note_title, id_to_heading, target_dt=target_dt)
                print(f"[{channel_folder}] не удалось распарсить ответ — создан fallback: {fb}")

            print(f"[{channel_folder}] токены — prompt:{prompt_toks}  reasoning:{reasoning_toks}  completion:{completion_toks}  total:{total_toks}")
            token_report.append({
                "channel": channel_folder,
                "prompt_tokens": prompt_toks,
                "reasoning_tokens": reasoning_toks,
                "completion_tokens": completion_toks,
                "total_tokens": total_toks,
            })

    print("\n=== Token Report (yesterday) ===")
    for r in token_report:
        print(f"{r['channel']}: prompt={r['prompt_tokens']} reasoning={r['reasoning_tokens']} completion={r['completion_tokens']} total={r['total_tokens']}")


if __name__ == "__main__":
    asyncio.run(main())
