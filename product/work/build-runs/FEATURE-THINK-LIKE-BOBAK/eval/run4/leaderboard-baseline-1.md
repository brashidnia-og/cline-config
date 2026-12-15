**Recommendation: Decouple the Leaderboard from the Game Server and Use a Managed Backend (e.g., Firebase or Supabase)**

Do **not** build the leaderboard logic into your existing Godot game server. Given your constraints (bursty traffic, infrequent usage, small scale), adding complex ranking logic to your game server will introduce unnecessary latency, complicate your codebase, and make scaling difficult during tournament spikes.

### Why this approach?
1.  **Separation of Concerns:** Your game server should handle real-time gameplay state. Leaderboards are a persistent, read-heavy, low-latency requirement that fits better in a dedicated data layer.
2.  **Bursty Traffic:** Managed backends (Firebase/Supabase) auto-scale instantly. Your small Godot server would need manual scaling or complex load balancing to handle tournament spikes, which is overkill for 5k daily players.
3.  **Complexity Reduction:** Implementing "friends' ranks" and "my rank" efficiently requires complex queries (sorting, filtering, pagination). Managed backends provide these out-of-the-box or via simple extensions.

### Architecture Plan

1.  **Data Store:** Use **Firebase Realtime Database** or **Supabase (Postgres)**.
    *   *Firebase:* Easier for real-time updates, but can get expensive at scale.
    *   *Supabase:* Better for complex queries (friends' ranks) and more cost-effective for your scale. **Recommended for Supabase** due to the "friends' ranks" requirement.
2.  **Client-Side Logic (Godot):**
    *   **Score Submission:** When a player finishes a game, send their score to the backend via a REST API or WebSocket. Do *not* send it to the game server for leaderboard purposes.
    *   **Leaderboard Fetch:** On the main menu or pause screen, fetch:
        *   Top 100 global scores.
        *   The player’s own rank (via a specific query: `SELECT rank FROM leaderboard WHERE user_id = ?`).
        *   Friends’ ranks (via a query: `SELECT rank, name FROM leaderboard WHERE user_id IN (friend_ids)`).
3.  **Backend Logic (Supabase/Firebase):**
    *   Store scores in a table: `user_id`, `score`, `timestamp`, `game_mode`.
    *   Use **database triggers** or **views** to calculate ranks efficiently.
    *   For "friends' ranks," use a `friends` table to join with the leaderboard.
4.  **Caching:**
    *   Cache the global top 100 leaderboard in the client for 5–10 minutes to reduce API calls.
    *   Do *not* cache personal rank or friends’ ranks; fetch these fresh each time the user views the leaderboard.

### Why Not Build It in the Godot Server?
*   **State Management:** Your game server is likely stateful (handling active games). Adding persistent leaderboard state complicates server restarts and data integrity.
*   **Query Performance:** Sorting 5k+ scores in real-time on a small server during a tournament spike will cause lag for active players.
*   **Maintenance:** You’ll spend time writing and debugging ranking algorithms instead of focusing on gameplay.

### Final Step: Implementation Checklist
1.  Set up Supabase (or Firebase) project.
2.  Create `leaderboard` and `friends` tables.
3.  Write a simple REST endpoint (or use Supabase’s auto-generated API) for score submission and leaderboard queries.
4.  In Godot, create a `LeaderboardService` that handles API calls and caches global data.
5.  Test with simulated tournament traffic to ensure the backend scales without impacting game server performance.

This approach keeps your game server lightweight, leverages managed infrastructure for scalability, and provides a robust, maintainable leaderboard system.