**Recommendation: Use Firebase Cloud Messaging (FCM) with a lightweight backend bridge.**

Given your constraints—tiny data, low player count (5k DAU), peripheral feature, and no hard deadline—**do not build a custom push infrastructure** and **do not use a heavy BaaS** (like AWS Amplify or Azure Mobile Apps) unless you already have them.

### Why FCM?
1.  **Native Support:** Godot has excellent, stable GDScript bindings for FCM on both Android and iOS (via plugins like `godot-fcm` or native plugin wrappers).
2.  **Cost:** Free for your scale.
3.  **Simplicity:** FCM handles device token management, delivery, and OS-level quirks (APNs vs. FCM) for you.
4.  **Flexibility:** You can send notifications from any backend (Node.js, Python, Go, etc.) using the FCM HTTP v1 API.

### Architecture
1.  **Client (Godot):**
    *   On first launch, request notification permission.
    *   Register for FCM to get a device token.
    *   Send the token to your backend (e.g., `POST /api/register-push-token`).
    *   Handle incoming notifications in the app (show local notification or trigger in-game event).

2.  **Backend (Lightweight):**
    *   Store `player_id` → `device_token` mapping in a simple database (SQLite, PostgreSQL, or even a JSON file if you’re truly minimal).
    *   When a friend starts a match, look up the friend’s token and send a notification via FCM HTTP v1 API.
    *   For daily rewards, use FCM’s **scheduled messages** or a simple cron job that sends a broadcast to all active tokens.

### Implementation Steps
1.  **Set up Firebase Project:** Enable FCM, create an API key, and download `google-services.json` (Android) and `GoogleService-Info.plist` (iOS).
2.  **Integrate Godot Plugin:** Use a well-maintained FCM plugin for Godot. Ensure it handles token refresh and permission requests.
3.  **Build Minimal Backend:** A small Node.js/Express or Python/FastAPI service with two endpoints:
    *   `POST /register-token`
    *   `POST /send-notification` (internal use)
4.  **Send Logic:**
    *   **Friend Match:** Triggered by your game server when a match starts.
    *   **Daily Reward:** A cron job that runs daily, queries all active player tokens, and sends a batch notification.

### Why Not Other Options?
*   **OneSignal/Airship:** Overkill for 5k DAU. They add cost and complexity for features you don’t need (analytics, segmentation).
*   **Custom APNs/FCM:** Too much work. FCM abstracts APNs for you.
*   **In-App Only:** Not acceptable for “friend started a match” since the user may not be in the app.

### Final Advice
Start with FCM. It’s the path of least resistance, scales effortlessly, and keeps your peripheral feature from becoming a maintenance burden. If you later need advanced segmentation or analytics, you can migrate to OneSignal, but for now, FCM is the right call.