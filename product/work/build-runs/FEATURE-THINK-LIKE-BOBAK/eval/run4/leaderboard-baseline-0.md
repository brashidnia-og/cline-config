**Recommendation: Decouple the Leaderboard from the Game Server using a Managed Backend (e.g., Firebase or Supabase) with a Caching Layer.**

Do **not** build a custom leaderboard database inside your existing Godot game server. Your current infrastructure is optimized for real-time, low-latency, stateful gameplay (bursty, infrequent, small scale). A global leaderboard is a high-read, low-write, eventually consistent data problem that requires different scaling characteristics.

Here is the specific architecture and implementation strategy:

### 1. Architecture: The "Sidecar" Pattern
Keep your Godot server focused on gameplay logic. Introduce a lightweight, managed backend service specifically for persistent, non-real-time data like leaderboards.

*   **Primary Store:** Use **Firebase Realtime Database** or **Supabase (Postgres + Realtime)**.
    *   *Why Firebase:* It offers native, real-time updates to clients without polling. If Player A scores, Player B’s leaderboard view updates instantly. It handles the "bursty" nature of tournaments well because it scales automatically.
    *   *Why Supabase:* If you prefer SQL, use Postgres for the source of truth and Supabase’s Realtime features for push updates. It’s more flexible for complex queries (e.g., "friends' ranks") but requires more setup for real-time client sync.
    *   *Recommendation:* **Firebase** is the lower-friction choice for a 5k DAU mobile game. It handles the "my rank" and "friends' ranks" queries efficiently with its security rules and client SDKs.

### 2. Data Model Design
Structure your data to support the three required views:

*   **`scores/{player_id}`**:
    *   `score`: int
    *   `timestamp`: int
    *   `game_version`: string (for fairness)
    *   `friends`: [array of friend_ids] (or use a separate `friendships` table)
*   **`leaderboard/global`**:
    *   Use a **sorted list** or **sparse index** if using Firebase. Firebase doesn’t have native sorted lists, so you’ll need to use a **Cloud Function** to maintain a top-N list (e.g., top 100) or use a **Firestore** collection with composite indexes.
    *   *Alternative:* Use **Supabase** with a `materialized view` or a trigger that updates a `top_100` table whenever a new high score is inserted.

### 3. Handling "My Rank" and "Friends' Ranks"
This is the hardest part. You cannot scan 5k+ players on every client request.

*   **For "My Rank":**
    *   Use a **Cloud Function** (Firebase) or **Edge Function** (Supabase) that runs on score submission.
    *   When a player submits a score, the function:
        1.  Updates the player’s score.
        2.  Queries the database for the number of players with a higher score.
        3.  Stores the `rank` in the player’s profile.
    *   *Optimization:* For 5k DAU, this is cheap. If you scale to 50k+, use a **Redis sorted set** (ZSET) for O(log N) rank lookups.

*   **For "Friends' Ranks":**
    *   Do **not** query all friends’ scores on every leaderboard load.
    *   Instead, when a player’s friends list changes or a friend’s score updates, use a **Cloud Function** to update a `friends_leaderboard/{player_id}` collection with the top 10 friends’ scores and ranks.
    *   The client only reads this pre-computed, small collection.

### 4. Client-Side Implementation (Godot)
*   **Do not poll.** Use the Firebase/Supabase SDK for Godot (or a lightweight HTTP client with WebSocket for Supabase Realtime).
*   **Cache Locally:** Store the last known leaderboard in `user://` or `save/` so the UI can render instantly on app launch.
*   **Update Strategy:**
    *   On app start: Fetch the cached data, then fetch the latest from the backend.
    *   On score submission: Optimistically update the local UI, then wait for the backend confirmation.
    *   On leaderboard tab open: Fetch the latest "my rank" and "friends' ranks" from the pre-computed collections.

### 5. Why Not Build It in Godot?
*   **State Management:** Your Godot server is likely stateful (managing player sessions, game state). Leaderboards are stateless, persistent data. Mixing them complicates your server’s lifecycle and scaling.
*   **Security:** Leaderboards are prone to cheating. A managed backend with server-side validation (Cloud Functions) is harder to bypass than a client-to-server score submission.
*   **Cost:** Running a custom leaderboard DB on your Godot server increases your server’s memory and CPU load during tournaments, risking gameplay stability. A managed service scales independently.

### Final Step: Implementation Checklist
1.  **Set up Firebase Project** (or Supabase).
2.  **Create Collections:** `players`, `scores`, `friendships`, `leaderboard_top_100`, `friends_leaderboard/{player_id}`.
3.  **Write Cloud Functions:**
    *   `onScoreSubmit`: Validate score, update player, update top-100, update friends’ leaderboards.
    *   `onFriendshipChange`: Update affected friends’ leaderboard collections.
4.  **Integrate with Godot:**
    *   Add Firebase SDK for Godot (or use HTTP/WebSocket).
    *   Create a `LeaderboardService` singleton in Godot that handles fetching and caching.
5.  **Test with 5k Simulated Users:** Use a load-testing tool to simulate tournament bursts. Ensure Cloud Functions don’t hit rate limits (they won’t at 5k DAU).

This approach gives you a robust, scalable, and secure leaderboard without burdening your existing game server.