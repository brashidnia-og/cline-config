# Design examples (illustrative)

These are explicitly illustrative patterns, not APIs from a real project. Each states what varies, what was chosen, what was rejected, and the resulting contract.

## 1. Provider endpoints — data, not classes

What varies: same algorithm (connect, send, retry with backoff, disconnect), different endpoints, timeouts, and limits.

- **Chosen:** one `providers` table (endpoint, timeout, max retries) read by a single connection implementation.
- **Rejected:** `AlphaProvider`, `BetaProvider`, … — five forwarding classes duplicating the same algorithm; every fix is made five times.
- **Contract:** `connect(provider) -> session`; configuration is data, the algorithm is code; unknown/invalid entries fail at load with a named error.

## 2. Transports — strategy behind a common contract

What varies: different algorithms (in-process, socket, message queue) behind one `send / recv / close` contract.

- **Chosen:** a small interface with two or more real implementations; a registry picks by name at construction; lifecycle state (open/closed, in-flight messages) belongs to each transport.
- **Rejected:** one class with `if transport == …` branches in every method — branches multiply with each addition and each implementation is untestable in isolation.
- **Contract:** shared `send / recv / close` semantics including cancellation and failure; per-transport failure modes are documented and each is tested, including one shared-behavior test per implementation.

## 3. Godot weapon variants — data + composition, no god hierarchy

What varies: weapons/abilities share a tick contract but differ in damage profile, cooldowns, projectile behavior, and effects.

- **Chosen:** weapon *data* in a Resource (stats, timings) plus a few behavior scripts composed onto the weapon node; enemy behavior uses an exhaustive `match` over a closed state enum.
- **Rejected:** a `WeaponBase` hierarchy with one subclass per weapon — each new weapon is a new class and shared behavior drifts between subclasses.
- **Contract:** data defines *what* (numbers, timings), scripts define *how*; state transitions are the closed enum; adding a variant means new data or a small script, not a new class.
- **Evaluation:** run the same tick/cooldown assertions for each weapon variant, then cover one variant-specific failure (for example invalid projectile configuration or collision cleanup). A sixth weapon should add data or one focused behavior without changing unrelated owners.

## 4. Rust connection state — exhaustive match, not a trait

What varies: a closed state set (connecting, open, closing, closed) with different allowed transitions per state.

- **Chosen:** an enum plus an exhaustive `match` in the transition function — the compiler forces every transition to be handled.
- **Rejected:** a trait with one implementation per state — dynamic dispatch obscures the closed, auditable state space and allows silent omissions.
- **Contract:** every transition is explicit in one `match`; adding a state is a closed-set change the compiler surfaces at every use site.

## 5. React feature — composition, not imperative conversion (counterexample)

What varies: a list feature whose filtering, sorting, and pagination can each change independently.

- **Chosen:** plain components + hooks (`useFilteredItems(items, filter)`, …) composed in the page component; data ownership explicit (URL for filters, component state for selection, server cache for data).
- **Rejected:** converting the composition into an imperative class hierarchy or a `ListManager` interface — it fights React's model, duplicates state, and adds a layer that owns nothing.
- **Contract:** each concern has one owner; derived data is computed, not synchronized; adding a variation touches one hook or component.

## 6. Second payment provider — SOLID at a real boundary

Suppose checkout calls one vendor directly. A second provider needs different request formatting and timeout handling. Trace the charge flow and its callers before deciding what to extract.

| Principle | Evidence and smallest useful change | When simpler is enough |
|---|---|---|
| **Single responsibility** | Checkout policy and vendor request formatting change for different reasons. Keep checkout policy in checkout and vendor mapping in the integration. | Keep steps that change together in one cohesive function. |
| **Open/closed** | If adding a provider changes repeated branches in the charge flow, move selection to one wiring point and keep the common flow stable. | A single exhaustive switch is fine for a small, closed set; use configuration when only endpoints or limits vary. |
| **Liskov substitution** | A matching signature says little about behavior. Run the same caller-facing checks for both providers: a decline stays a decline, a timeout after a possible charge is indeterminate, and retrying with the same key cannot cause a second charge if the caller relies on that guarantee. | If one provider cannot uphold the shared contract, narrow or change the contract explicitly, or keep that operation separate. |
| **Interface segregation** | Checkout only needs to charge; refunds and reports have other callers. Keep the checkout-facing contract limited to the operations it uses. | Keep operations together when the same callers need them under the same contract. |
| **Dependency inversion** | If checkout policy imports vendor SDK types, let checkout define the operation and outcomes it needs and let integrations translate vendor types at the edge. | Use an ordinary function or direct call where there is no dependency crossing that couples policy to infrastructure. |

**Plan:** First pin the existing checkout outcomes with focused checks. Establish the narrow boundary with the existing provider, then wire in the second and run the same contract checks through each. Keep unrelated refund or reporting cleanup separate.

**Review:** A reachable path that treats an ambiguous timeout as a safe failure and retries with a new key breaks the charge contract. Repeated provider-selection branches are maintainability feedback unless there is evidence they already cause a reachable defect. Cite the caller, explain the impact, and propose the smallest correction.
