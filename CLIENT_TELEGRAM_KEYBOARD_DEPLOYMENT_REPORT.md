# CLIENT TELEGRAM REPLY KEYBOARD PRODUCTION DEPLOYMENT REPORT

**Deployment Date & Time:** 20 November 2026, 09:41 UTC+6  
**Target Repository:** `C:\Users\UseR\Sheikh-Ibrahim-PlayOrderBot-Client`  
**GitHub Remote:** `https://github.com/webdevoloper00001-arch/Sheikh-Ibrahim-PlayOrderBot-Client.git`  
**Branch:** `main`  
**Deployed Commit SHA:** `cd7383f07519f650b809cd740034d7b2e5f6ee98` (`cd7383f`)  
**Commit Message:** `fix: restore native Telegram reply keyboard toggle`  
**Render Service ID:** `srv-dbspb8rbc2fs73c6lq8g` (`playorderbot`)  
**Production URL:** [https://sheikh-ibrahim-playorderbot-client.onrender.com/](https://sheikh-ibrahim-playorderbot-client.onrender.com/)  
**Health Check Endpoint:** [https://sheikh-ibrahim-playorderbot-client.onrender.com/health](https://sheikh-ibrahim-playorderbot-client.onrender.com/health)  
**Main Reference Repository:** `C:\Users\UseR\PlayOrderBot` (Untouched, single source of truth)  
**Overall Deployment Status:** **DEPLOYED TO PRODUCTION & LIVE**

---

## 1. Executive Summary

The native Telegram Reply Keyboard toggle fix has been successfully deployed exclusively to the **Client Bot** (`Sheikh-Ibrahim-PlayOrderBot-Client`). The Main PlayOrderBot repository was kept strictly read-only and uncommitted.

All 9 mandatory pre-deployment verification gates passed:
1. Full Git diff reviewed and confirmed minimal (exactly 5 files, 5 insertions, 5 deletions).
2. `is_persistent=False`, `one_time_keyboard=False`, and `resize_keyboard=True` verified.
3. Persistent keyboard attachment to the chat session verified (no automatic dismissal on ordinary actions).
4. Zero occurrences of `ReplyKeyboardRemove` confirmed across all handlers.
5. Admin `MenuButtonWebApp` verified strictly restricted to authorized admin IDs.
6. Bot command clearing (`delete_my_commands`) verified without impacting application command handlers.
7. Full regression test suite passed (1,065 tests: 1,063 passed, 2 skipped, 0 failures, 0 errors).
8. Frontend Vite production build completed cleanly in 21.35s.
9. 100% bit-for-bit parity verified between `app/` and `functions/app/`.

---

## 2. Pre-Deployment Verification Checklist

| Gate | Check | Verification Method | Result | Status |
| :---: | :--- | :--- | :---: | :---: |
| **1** | Git Diff Review | `git diff --cached` | 5 files, 5 insertions, 5 deletions | **PASSED** |
| **2** | Keyboard Toggle Flags | Inspect `get_reference_reply_keyboard` | `is_persistent=False`, `resize_keyboard=True`, `one_time_keyboard=False` | **PASSED** |
| **3** | Ordinary Action Retention | Handler audit & unit test suite | Keyboard remains attached after actions | **PASSED** |
| **4** | No `ReplyKeyboardRemove` | Grep across `app/` and `functions/` | 0 occurrences found | **PASSED** |
| **5** | Admin WebApp Isolation | `configure_chat_menu_button` logic | Only authorized admins get `MenuButtonWebApp` | **PASSED** |
| **6** | Command Handlers Intact | `test_12_slash_command_handlers` | All 6 command handlers remain active | **PASSED** |
| **7** | Full Test Suite | `unittest discover -s tests` | 1,065 tests (1,063 passed, 2 skipped, 0 fail) | **PASSED** |
| **8** | Frontend Production Build | `npm run build` in `web/` | Vite v6.4.6 built cleanly in 21.35s | **PASSED** |
| **9** | Code Parity | `git diff --no-index app functions/app` | 0 diffs across all source files | **PASSED** |
| **10** | No Unrelated Files/Secrets | Staging audit | Zero untracked files or secrets staged | **PASSED** |

---

## 3. Git Provenance & Commit Record

- **Local Branch:** `main`
- **Commit SHA:** `cd7383f07519f650b809cd740034d7b2e5f6ee98`
- **Short SHA:** `cd7383f`
- **Author:** `WEBDEVOLOPER <webdevoloper00001@gmail.com>`
- **Date:** `Fri Nov 20 09:39:21 2026 +0600`
- **Commit Message:**
  ```text
  fix: restore native Telegram reply keyboard toggle
  ```
- **Files Committed:**
  1. `app/handlers/keyboards.py` (L69: `is_persistent=False`)
  2. `functions/app/handlers/keyboards.py` (L69: `is_persistent=False`)
  3. `tests/test_gpc_historical_reconciliation_audit.py` (L374: `assertFalse(kb.is_persistent)`)
  4. `tests/test_my_profile_screen.py` (L378: `assertFalse(reply_markup.is_persistent)`)
  5. `tests/test_telegram_native_menu_button.py` (L288: `assertFalse(kb.is_persistent)`)

- **Remote Synchronization:**
  - Pushed to `https://github.com/webdevoloper00001-arch/Sheikh-Ibrahim-PlayOrderBot-Client.git`
  - GitHub Remote `origin/main` confirmed at `cd7383f07519f650b809cd740034d7b2e5f6ee98`.

---

## 4. Live Render Production Deployment Verification

### 4.1 Service Overview
- **Service Name:** `playorderbot`
- **Service ID:** `srv-dbspb8rbc2fs73c6lq8g`
- **Host:** `https://sheikh-ibrahim-playorderbot-client.onrender.com`
- **Runtime:** Docker / Python 3.12.16 / FastAPI ASGI

### 4.2 Live Health Endpoint Probe
```bash
GET https://sheikh-ibrahim-playorderbot-client.onrender.com/health
```
- **HTTP Status:** `200 OK`
- **Response Headers:**
  - `Server: cloudflare`
  - `x-render-origin-server: PlayOrderBot-Webhook/1.0 Python/3.12.16`
  - `rndr-id: fb0e2817-497a-43c9` *(New container instance confirming redeployment)*
  - `Cache-Control: no-cache, no-store, must-revalidate`
- **Payload:**
  ```json
  {
    "status": "ok",
    "service": "PlayOrderBot"
  }
  ```

### 4.3 Live Admin Security Check
```bash
GET https://sheikh-ibrahim-playorderbot-client.onrender.com/api/admin/overview
```
- **HTTP Status:** `401 Unauthorized` (Fail-Closed Authentication verified)
- **Payload:**
  ```json
  {
    "success": false,
    "error": "missing_or_invalid_authorization",
    "message": "Valid administrator authentication session required."
  }
  ```

### 4.4 Live Admin Frontend Assets
```bash
GET https://sheikh-ibrahim-playorderbot-client.onrender.com/admin
```
- **HTTP Status:** `200 OK`
- **Served Build Assets:** Correctly references latest production bundle (`index-C0VC37di.js`, `index-BXWEKNcO.css`).

---

## 5. Main PlayOrderBot Repository Protection

- **Path:** `C:\Users\UseR\PlayOrderBot`
- **Status:** **Untouched & Undeployed**
- **Git Status:** 0 staged files. No commits made. No push to Main remote. Main Bot remains the single source of truth for reference.

---

## 6. Client Behavior & Manual Verification Notice

> [!IMPORTANT]
> **Manual Device Verification Status:** **PENDING MANUAL VERIFICATION**
>
> In accordance with deployment guidelines:
> - Automated testing confirms that the Telegram Bot API payload contains `is_persistent=False`, `resize_keyboard=True`, and `one_time_keyboard=False`.
> - Automated tests also confirm that registered commands are cleared (`delete_my_commands`), preventing the blue "Menu" commands text pill from appearing.
> - **Visual Toggle Confirmation:** Telegram Bot API cannot control client-side UI rendering directly; the visual appearance of the compact four-square toggle icon (⊞) and the smooth expand/collapse animation depend on Telegram client-side implementation.
> - **Final Confirmation Required:** Please test the bot directly in your Telegram client (Android / iOS / Desktop):
>   1. Send `/menu` to the bot.
>   2. Confirm the 9-button Reply Keyboard opens.
>   3. Tap the four-square toggle icon (⊞) in the message input field to collapse the keyboard.
>   4. Tap the toggle icon again to re-expand the keyboard.
