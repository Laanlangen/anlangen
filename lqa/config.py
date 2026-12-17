"""默认配置。全部可用命令行或环境变量覆盖。

环境变量：
  ANLANGEN_ENDPOINT   主站地址（默认 http://127.0.0.1:8771）
  ANLANGEN_TOKEN      企业令牌（X-Anlangen-Admin）
  LQA_OLLAMA_BASE     本地翻译模型地址（默认 http://127.0.0.1:11434）
  LQA_LLM_KEY / LQA_LLM_BASE / LQA_LLM_MODEL   BYOK 云端翻译（可选）
"""
from __future__ import annotations

import os

ENDPOINT = os.environ.get("ANLANGEN_ENDPOINT", "http://127.0.0.1:8771").rstrip("/")
TOKEN = os.environ.get("ANLANGEN_TOKEN", "")
CONTRACT = 1
BATCH = 200
MAX_BATCH = 5000
TIMEOUT = 20.0
UA = "anlangen-lqa/0.1 (+https://github.com/Laanlangen/anlangen-lqa)"

SUPPORTED = ("txt", "md", "markdown", "html", "htm", "csv", "json", "srt", "vtt",
             "docx", "pptx", "xlsx", "pdf",
             "png", "jpg", "jpeg", "bmp", "tif", "tiff", "webp")

OLLAMA_BASE = os.environ.get("LQA_OLLAMA_BASE", "http://127.0.0.1:11434").rstrip("/")
LLM_KEY = os.environ.get("LQA_LLM_KEY", "")
LLM_BASE = os.environ.get("LQA_LLM_BASE", "").rstrip("/")
LLM_MODEL = os.environ.get("LQA_LLM_MODEL", "")
