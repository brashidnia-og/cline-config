**Recommendation: Execute the "Flagged Hack" (1-2 days) immediately.**

Here is the strategic breakdown for Bobak:

1.  **The Math is Absolute:**
    *   **Full Refactor (2 weeks):** Impossible. You will miss the demo by 5+ days.
    *   **Reduced Clean Version (4-5 days):** Leaves **0 days** for testing, QA, and buffer. In a business-critical scenario, zero buffer is a catastrophic risk. If one bug appears on Day 5, the demo fails.
    *   **Flagged Hack (1-2 days):** Leaves **3 days** for testing, stabilization, and polish. This is the only option that guarantees a shippable, stable build before the deadline.

2.  **Why the "Hack" is the Right Business Move:**
    *   **Publisher Perception:** Publishers care about *experience* and *stability*, not code elegance. A "clean" spectator mode that crashes or has latency issues during the demo is worse than a "hacky" one that works perfectly.
    *   **Risk Mitigation:** The 3-day buffer allows you to:
        *   Test edge cases (network drops, player disconnects).
        *   Fix any critical bugs introduced by the hack.
        *   Perform a final polish pass on the UI/UX of the spectator view.
    *   **Post-Demo Strategy:** Once the demo is successfully delivered and the deal is secured, you can schedule the 2-week refactor as a post-launch or post-contract milestone. The "hack" is a temporary bridge, not a permanent solution.

3.  **Execution Plan (Next 5 Days):**
    *   **Day 1-2:** Implement the flagged hack. Focus on making the live view functional and stable.
    *   **Day 3:** Intensive QA. Test spectator mode under load, with different player counts, and on target devices.
    *   **Day 4:** Bug fixes and performance tuning. Ensure no crashes or major visual glitches.
    *   **Day 5:** Final regression test, backup build creation, and preparation for the demo.

**Bottom Line:** Do not optimize for code cleanliness now. Optimize for **demo success**. Ship the hack, secure the deal, then refactor.