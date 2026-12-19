# Katopsis User Guide

Welcome! This guide explains how to use **Katopsis** in plain English — no deep command-line experience required.

## What Does Katopsis Do?

When you ask an AI assistant (like ChatGPT, Claude, Gemini, Cursor, or Antigravity) to help with a software project, the AI often wastes time guessing where files are or how things connect.

Katopsis scans your project folder and generates a single clean summary file called **`AI_CODEBASE_MAP.md`**. Think of it as an **architectural floor plan** of your project that any AI can read in seconds.

- **100% Private:** Everything happens locally on your computer. Your files are never uploaded anywhere.
- **100% Accurate:** Katopsis reads your real files directly — it never invents or guesses details.

---

## Step-by-Step with the Visual UI

### 1. Open Katopsis
- **Windows prebuilt binary:** Double-click `katopsis.exe`.
- **From terminal (Windows/macOS/Linux):**

```bash
katopsis ui
```

Your web browser will open automatically to the Katopsis interface.

### 2. Pick Your Project Folder
- Click **Browse** and select your project folder (or paste the folder path).
- Katopsis remembers your **Recent Projects** so you can switch between them with one click.

### 3. Choose a Detail Level
Pick one of the three presets:
- **Compact (4,000 tokens):** Best for quick questions or pasting into a short chat.
- **Balanced (10,000 tokens):** Recommended default for most projects and AI coding tools.
- **Detailed (20,000 tokens):** Best when planning big changes with models that have large context windows.

Click **Scan Project**.

### 4. Use the Generated Map with Your AI
You have two easy options in the top-right bar:

- **Using an AI coding editor (Cursor, Antigravity, Windsurf, Claude Code, Copilot):**
  Click **Save AI_CODEBASE_MAP.md**. This saves the map directly inside your project folder. Start your AI session by saying:
  > *"Read `AI_CODEBASE_MAP.md` first to understand the project structure."*

- **Using a web AI chat (ChatGPT, Claude, Gemini):**
  Click **Copy AI Prompt**. Paste it directly into a new chat, then type your question or task underneath.

---

## Understanding the Tabs

- **`AI_CODEBASE_MAP.md`:** The exact blueprint file that your AI will read.
- **`Hubs & Flow`:**
  - **Core Dependency Hubs** lists the most important backbone files that many other files rely on.
  - **Module / Layer Flow** shows how major folders connect to each other.
- **`Symbols & Routes`:** A searchable directory of every API endpoint (like `POST /api/login`) and public function/class in your project.
- **`Raw JSON`:** Structured data for developers and automation scripts.
- **`Guide & Help`:** Built-in offline reference right inside the app.

---

## Frequently Asked Questions

**Will Katopsis overwrite my `AGENTS.md`, `CLAUDE.md`, or `.cursorrules`?**
No. Katopsis only writes `AI_CODEBASE_MAP.md` and links to your human instruction files at the top so AI agents read them first.

**Does Katopsis read my `.env` passwords or API keys?**
No. Katopsis ignores `.env` files and only extracts variable names (never values) from template files like `.env.example`.

**When should I re-run Katopsis?**
Whenever you add new features, create new folders/routes, or before starting a new AI coding session after big changes.
