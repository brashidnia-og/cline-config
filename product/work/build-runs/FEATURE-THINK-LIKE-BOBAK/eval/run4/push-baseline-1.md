**Recommendation: Use Firebase Cloud Messaging (FCM) with a lightweight, server-side trigger.**

Given your constraints—tiny data volume, peripheral feature, no hard deadline, and cross-platform mobile—**Firebase Cloud Messaging (FCM)** is the optimal choice. It is the industry standard for mobile push, requires minimal backend infrastructure, and handles both Android and iOS natively.

### Why FCM?
1. **Zero-Cost at Scale**: FCM is free for up to 100k messages/day. With ~5k daily players, you will never pay.
2. **Native Support**: Godot has excellent community plugins (e.g., `godot-fcm`) that wrap the native Android/iOS FCM SDKs.
3. **Simplicity**: No need to manage APNs (Apple Push Notification service) certificates or GCM (Google Cloud Messaging) keys manually. Firebase handles token management, device registration, and delivery.
4. **Peripheral Fit**: Since this is not a core gameplay feature, you don’t need a complex, high-availability custom backend. Firebase’s managed service reduces operational overhead.

### Implementation Strategy

#### 1. **Backend Trigger (Minimalist)**
You do **not** need a full game server for this. Use a lightweight, serverless function (e.g., **Firebase Cloud Functions**, **AWS Lambda**, or **Vercel Edge Functions**) to handle two events:
- **Friend Match Start**: When a player starts a match, your game client sends a lightweight event to the function (via HTTPS). The function looks up the friend’s FCM token (stored in a simple database like **Firebase Realtime Database** or **Firestore**) and sends a push notification.
- **Daily Reward**: Use a **scheduled Cloud Function** (cron job) that runs once per day. It queries the list of active players (or a subset) and sends a "Claim your daily reward" notification.

#### 2. **Data Storage**
- Store only **FCM tokens** and **player IDs** in a NoSQL database (Firebase Firestore/Realtime DB).
- Do **not** store heavy data. The payload is tiny: `{"type": "friend_match", "friend_id": "123"}` or `{"type": "daily_reward"}`.

#### 3. **Godot Integration**
- Use a **community FCM plugin** (e.g., `godot-fcm` by `m4theusio` or similar).
- On app launch:
  1. Request notification permission (iOS requires explicit user consent; Android 13+ also requires runtime permission).
  2. Register the device with FCM to get a token.
  3. Send the token to your backend (Cloud Function) to associate it with the player ID.
- Handle notification taps:
  - **Friend Match**: Open the game and navigate to the friend’s match lobby.
  - **Daily Reward**: Open the game and highlight the reward screen.

#### 4. **Edge Cases & Best Practices**
- **Token Expiration**: FCM tokens can expire. If a notification fails, your backend should mark the token as invalid and prompt the user to re-register on next app launch.
- **iOS Background**: Ensure your app is configured to handle background push notifications (required for iOS to receive notifications when the app is in the background).
- **User Consent**: Always respect user opt-out. If a user disables notifications, stop sending them.
- **Throttling**: For daily rewards, consider sending notifications in batches to avoid overwhelming Firebase’s rate limits (though 5k players is well within limits).

### Why Not Other Options?
- **OneSignal/Urban Airship**: Overkill for 5k players. They add cost and complexity without significant benefit at this scale.
- **Custom APNs/GCM Backend**: Too much operational overhead for a peripheral feature.
- **In-App Notifications Only**: Not suitable for "friend started a match" since the user may not be in the app.

### Final Step: Action Plan
1. **Set up Firebase Project**: Enable FCM, create a Cloud Function, and set up Firestore/Realtime DB for token storage.
2. **Integrate FCM Plugin in Godot**: Add the plugin, implement token registration, and handle notification taps.
3. **Write Cloud Functions**:
   - `onFriendMatchStart(playerId, friendId)`: Send push to friend.
   - `dailyRewardCron()`: Send push to all active players.
4. **Test on Devices**: Verify notifications arrive on both Android and iOS, including background and foreground states.
5. **Monitor**: Use Firebase Console to track delivery rates and handle token expiration.

This approach is **low-cost, low-maintenance, and scalable**, perfectly fitting your "peripheral feature" constraint.